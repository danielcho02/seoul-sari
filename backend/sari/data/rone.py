"""R-ONE 서울 규모별 전월세전환율을 통계표별 후보로 적재한다."""

import argparse
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg

from sari.data.snapshot import read_snapshot
from sari.db.env import database_url

TABLES = {
    "rone-a_2024_00160": "A_2024_00160",
    "rone-a_2024_00161": "A_2024_00161",
}

SIZE_BANDS = {
    "500001": "le30",
    "500002": "30to60",
    "500003": "gt60",
}


def load_rates(conn: psycopg.Connection, folder: Path) -> int:
    """운영 전환율은 건드리지 않고 신규 또는 갱신된 후보 건수를 반환한다."""
    manifest, files = read_snapshot(folder)
    source = manifest["source"]

    if source not in TABLES:
        raise ValueError("지원하지 않는 R-ONE 통계표")

    table = TABLES[source]
    collected = date.fromisoformat(manifest["collected"])
    rates = {}
    total = 0
    totals = set()

    for raw in files.values():
        sections = json.loads(raw)["SttsApiTblData"]

        head = next(s["head"] for s in sections if "head" in s)
        rows = next(s["row"] for s in sections if "row" in s)

        meta = {key: value for entry in head for key, value in entry.items()}

        if meta["RESULT"]["CODE"] != "INFO-000":
            raise ValueError("R-ONE API 오류")

        totals.add(int(meta["list_total_count"]))
        total += len(rows)

        for row in rows:
            if row["STATBL_ID"] != table:
                raise ValueError("통계표 ID 불일치")

            if str(row["GRP_ID"]) != "900006":
                continue

            if (
                row["GRP_NM"] != "서울"
                or row["DTACYCLE_CD"] != "MM"
                or str(row["ITM_ID"]) != "100001"
                or row["UI_NM"] != "%"
            ):
                raise ValueError("전환율 응답 형식 불일치")

            band = SIZE_BANDS[str(row["CLS_ID"])]
            period = str(row["WRTTIME_IDTFR_ID"])
            if not re.fullmatch(r"[0-9]{6}", period):
                raise ValueError(f"R-ONE 기준월은 YYYYMM 형식이어야 한다: {period!r}")

            month = date.fromisoformat(f"{period[:4]}-{period[4:6]}-01")

            rate = Decimal(str(row["DTA_VAL"]))

            if not rate.is_finite() or not 0 < rate < 100:
                raise ValueError("유효하지 않은 전환율")

            key = (month, band)

            if key in rates:
                raise ValueError(f"전환율 중복: {key}")

            rates[key] = rate

    if totals != {total} or total != manifest["row_count"]:
        raise ValueError("원본 행 수 불일치")

    months = sorted({month for month, _ in rates})

    if not months:
        raise ValueError("서울 전환율 데이터 없음")

    for month in months:
        if any((month, band) not in rates for band in SIZE_BANDS.values()):
            raise ValueError(f"규모별 전환율 누락: {month}")

    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO rone_conversion_rate
                (source, month, size_band, rate_pct, collected)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (source, month, size_band)
            DO UPDATE SET
                rate_pct = EXCLUDED.rate_pct,
                collected = EXCLUDED.collected
            WHERE EXCLUDED.collected > rone_conversion_rate.collected
            """,
            [
                (source, month, band, rate, collected)
                for (month, band), rate in sorted(rates.items())
            ],
        )
        return cur.rowcount


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()

    with psycopg.connect(database_url()) as conn:
        count = load_rates(conn, args.snapshot)

    print("Staged conversion rates:", count)


if __name__ == "__main__":
    main()
