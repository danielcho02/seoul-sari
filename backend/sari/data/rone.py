"""R-ONE 서울 규모별 전월세전환율의 후보 적재와 운영 반영."""

import argparse
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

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


def parse_rates(
    manifest: dict[str, Any],
    files: dict[str, bytes],
) -> dict[tuple[date, str], Decimal]:
    """원본 응답의 형식과 완전성을 검증하고 서울 전환율을 반환한다."""
    source = manifest["source"]

    if source not in TABLES:
        raise ValueError("지원하지 않는 R-ONE 통계표")

    table = TABLES[source]
    rates: dict[tuple[date, str], Decimal] = {}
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

    return rates


def load_rates(conn: psycopg.Connection, folder: Path) -> int:
    """운영 전환율은 건드리지 않고 신규 또는 갱신된 후보 건수를 반환한다."""
    manifest, files = read_snapshot(folder)
    rates = parse_rates(manifest, files)
    source = manifest["source"]
    collected = date.fromisoformat(manifest["collected"])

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


def publish_rates(conn: psycopg.Connection, source: str) -> int:
    """검증된 단일 원천의 후보 전환율을 운영 테이블에 반영한다."""
    if source not in TABLES:
        raise ValueError("지원하지 않는 R-ONE 통계표")

    with conn.transaction(), conn.cursor() as cur:
        cur.execute("LOCK TABLE conversion_rate IN SHARE ROW EXCLUSIVE MODE")

        rows = cur.execute(
            """
            SELECT month, size_band, rate_pct, collected
            FROM rone_conversion_rate
            WHERE source = %s
            ORDER BY month, size_band
            """,
            (source,),
        ).fetchall()

        if not rows:
            raise ValueError("운영에 반영할 전환율 후보가 없다")

        bands_by_month: dict[date, set[str]] = {}
        collected_by_month: dict[date, set[date]] = {}

        for month, band, _, collected in rows:
            bands_by_month.setdefault(month, set()).add(band)
            collected_by_month.setdefault(month, set()).add(collected)

        for month, bands in bands_by_month.items():
            if bands != set(SIZE_BANDS.values()):
                raise ValueError(f"규모별 전환율 누락: {month}")

            if len(collected_by_month[month]) != 1:
                raise ValueError(f"동일 기준월의 수집일 불일치: {month}")

        prefix = f"raw/{source}/"

        current = cur.execute(
            """
            SELECT month, size_band, snapshot
            FROM conversion_rate
            WHERE region = '서울'
            """
        ).fetchall()

        published = {}

        for month, band, snapshot in current:
            if not snapshot.startswith(prefix):
                raise ValueError("다른 원천 또는 출처가 불명확한 운영 전환율이 존재한다")

            published[(month, band)] = date.fromisoformat(snapshot.removeprefix(prefix))

        for month, band, _, collected in rows:
            previous = published.get((month, band))

            if previous is not None and collected < previous:
                raise ValueError(f"이전 수집본으로 운영 전환율 변경 금지: {month}")

        cur.executemany(
            """
            INSERT INTO conversion_rate
                (region, month, size_band, rate_pct, snapshot)
            VALUES ('서울', %s, %s, %s, %s)
            ON CONFLICT (region, month, size_band)
            DO UPDATE SET
                rate_pct = EXCLUDED.rate_pct,
                snapshot = EXCLUDED.snapshot
            WHERE
                (conversion_rate.rate_pct, conversion_rate.snapshot)
                IS DISTINCT FROM
                (EXCLUDED.rate_pct, EXCLUDED.snapshot)
            """,
            [
                (
                    month,
                    band,
                    rate,
                    f"{prefix}{collected.isoformat()}",
                )
                for month, band, rate, collected in rows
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
