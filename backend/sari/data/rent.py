"""월세 시세 적재·통계 (S1b).

uv run python -m sari.data.rent load <스냅샷 폴더>   # rent_contract 적재 + rent_stats 재계산(멱등)

스냅샷: `raw/seoul-rent/<수집일>/` 아래 계약월별 페이지 `<YYYY-MM>_<페이지>.json`과 manifest.json.
페이지는 OA-21276 응답 그대로다. 계약월이 적재 단위(load_unit)이고 행 수 급감 가드를 단위마다 건다.
수집(서울 열린데이터 호출)은 키가 생기면 수집 Lambda로 붙인다.
"""

import argparse
import json
import logging
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import psycopg

from sari.data.guard import plan_unit_replacements
from sari.data.rent_clean import API_KEY, CleanReport, RentRow, clean_rows
from sari.data.snapshot import read_snapshot

logger = logging.getLogger(__name__)

SOURCE = "seoul-rent"
MIN_SAMPLE = 30  # 표본이 이보다 적으면 구 → 서울 값으로 대체
EXCLUDE_RECENT_MONTHS = 2  # 수집월과 그 전달은 신고가 덜 들어와 통계에서 뺀다
WINDOW_MONTHS = 12
BLANK_FLAG_WARN_SHARE = 0.10  # 넘으면 빈 값 포함·제외 중앙값 비교로 규칙을 정한다(plan S1b)
_OK_CODES = {"INFO-000", "INFO-200"}  # 정상, 해당 데이터 없음
_PAGE_FILE = re.compile(r"^(\d{4}-\d{2})_\d+\.json$")
_COLUMNS = (
    "natural_key, contract_month, beop_cd10, housing_type, jibun_main, jibun_sub, floor,"
    " building_name, build_year, area_m2, deposit_man, rent_man, contract_date, new_renewal"
)


@dataclass(frozen=True)
class StatsResult:
    period_start: date
    period_end: date
    levels: dict[str, int]  # 대체 수준별 rent_stats 행 수
    unmapped: int  # 기간 안 월세 계약 중 법정동이 adm_beop_map에 없어 동 값에서 빠진 수


@dataclass(frozen=True)
class LoadResult:
    rows: int  # 이번에 교체한 단위의 정제 행 수
    replaced: list[str]
    held: list[str]
    report: CleanReport
    stats: StatsResult

    @property
    def unmapped(self) -> int:
        return self.stats.unmapped


def _month_start(d: date, offset: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + offset, 12)
    return date(y, m + 1, 1)


def stats_period(as_of: date, exclude_recent_months: int, window_months: int) -> tuple[date, date]:
    """as_of가 속한 달부터 exclude_recent_months개월을 빼고 그 앞 window_months개월(양끝 포함)."""
    end_excl = _month_start(as_of, 1 - exclude_recent_months)
    return _month_start(end_excl, -window_months), end_excl - timedelta(days=1)


def read_pages(files: dict[str, bytes]) -> dict[str, list[dict[str, Any]]]:
    """파일 이름의 계약월별로 원본 행을 모은다. 행이 없는 달도 단위로 남긴다."""
    pages: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for name in sorted(files):
        match = _PAGE_FILE.match(name)
        if not match:
            raise ValueError(f"파일 이름이 <YYYY-MM>_<페이지>.json이 아니다: {name!r}")
        body = json.loads(files[name])
        payload = body.get(API_KEY, body)
        result = payload.get("RESULT") or {}
        if result.get("CODE") not in _OK_CODES:
            raise ValueError(f"{name}: API 오류 응답 {result.get('CODE')} {result.get('MESSAGE')}")
        pages[match.group(1)].extend(payload.get("row") or [])
    return dict(pages)


def _copy_rows(conn: psycopg.Connection, rows: list[RentRow]) -> None:
    with conn.cursor() as cur, cur.copy(f"COPY rent_contract ({_COLUMNS}) FROM STDIN") as copy:  # noqa: S608
        for r in rows:
            copy.write_row(
                (
                    r.natural_key,
                    r.contract_date.strftime("%Y-%m"),
                    r.beop_cd10,
                    r.housing_type,
                    r.jibun_main,
                    r.jibun_sub,
                    r.floor,
                    r.building_name,
                    r.build_year,
                    r.area_m2,
                    r.deposit_man,
                    r.rent_man,
                    r.contract_date,
                    r.new_renewal,
                )
            )


_UNIT_CHECKSUMS = """
SELECT u.m, count(c.natural_key),
       md5(coalesce(string_agg(c.natural_key, ',' ORDER BY c.natural_key), ''))
FROM unnest(%s::text[]) AS u(m)
LEFT JOIN rent_contract c ON c.contract_month = u.m
GROUP BY u.m
"""


def load_rent(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    *,
    as_of: date | None = None,
    min_n: int = MIN_SAMPLE,
    exclude_recent_months: int = EXCLUDE_RECENT_MONTHS,
    window_months: int = WINDOW_MONTHS,
    include_blank_flag: bool = False,
) -> LoadResult:
    """스냅샷을 정제해 계약월 단위로 교체하고 rent_stats를 다시 계산한다(한 트랜잭션)."""
    manifest, files = read_snapshot(snapshot_dir)
    pages = read_pages(files)
    raw_total = sum(len(rows) for rows in pages.values())
    if raw_total != manifest["row_count"]:
        raise ValueError(
            f"원본 행 수 {raw_total}가 manifest 행 수 {manifest['row_count']}와 다르다"
        )

    report = CleanReport()
    cleaned: dict[str, list[RentRow]] = {}
    for month, raws in pages.items():
        start = date.fromisoformat(f"{month}-01")
        end = _month_start(start, 1) - timedelta(days=1)
        rows, month_report = clean_rows(raws, start, end, include_blank_flag=include_blank_flag)
        cleaned[month] = rows
        report += month_report
    if report.invalid:
        logger.warning("형식 오류로 뺀 행 %d개, 예: %s", report.invalid, report.invalid_samples)
    if report.blank_share > BLANK_FLAG_WARN_SHARE:
        logger.warning("신규·갱신 빈 값 비율 %.1f%%가 10%%를 넘는다", report.blank_share * 100)

    snapshot = "/".join(snapshot_dir.resolve().parts[-3:])
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (SOURCE,))
        previous = dict(
            conn.execute(
                "SELECT unit, row_count FROM load_unit WHERE source = %s", (SOURCE,)
            ).fetchall()
        )
        plan = plan_unit_replacements(previous, {m: len(rows) for m, rows in cleaned.items()})
        if plan.held:
            logger.error("행 수가 급감해 교체하지 않은 계약월: %s", plan.held)
        conn.execute("DELETE FROM rent_contract WHERE contract_month = ANY(%s)", (plan.replace,))
        _copy_rows(conn, [r for m in plan.replace for r in cleaned[m]])
        for month, count, checksum in conn.execute(_UNIT_CHECKSUMS, (plan.replace,)).fetchall():
            conn.execute(
                "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
                " VALUES (%s, %s, %s, %s, %s)"
                " ON CONFLICT (source, unit) DO UPDATE SET row_count = EXCLUDED.row_count,"
                " checksum = EXCLUDED.checksum, snapshot = EXCLUDED.snapshot, loaded_at = now()",
                (SOURCE, month, count, checksum, snapshot),
            )
        stats = refresh_rent_stats(
            conn,
            as_of or date.fromisoformat(manifest["collected"]),
            min_n=min_n,
            exclude_recent_months=exclude_recent_months,
            window_months=window_months,
        )
    result = LoadResult(
        rows=sum(len(cleaned[m]) for m in plan.replace),
        replaced=plan.replace,
        held=plan.held,
        report=report,
        stats=stats,
    )
    logger.info("rent loaded: %s", result)
    return result


# 월세 계약(rent_kind = wolse)만 쓴다. 행정동 값은 매핑표로 붙인다.
# 여러 행정동에 걸친 법정동의 거래는 각 동에 모두 들어간다(shared_beop).
# 구 값은 법정동코드 앞 5자리로 직접 집계해 중복이 없다.
# 서울 값은 표본이 모자라도 마지막 대체값이다.
_REFRESH_STATS = """
WITH w AS (
  SELECT beop_cd10, housing_type, area_band, rent_man, deposit_man
  FROM rent_contract
  WHERE rent_kind = 'wolse' AND contract_date BETWEEN %(start)s AND %(end)s
),
t AS (
  SELECT beop_cd10, housing_type AS htype, area_band, rent_man, deposit_man FROM w
  UNION ALL
  SELECT beop_cd10, 'all', area_band, rent_man, deposit_man FROM w
),
bm AS (
  SELECT adm_cd10, beop_cd10, count(*) OVER (PARTITION BY beop_cd10) > 1 AS shared
  FROM adm_beop_map
),
agg AS (
  SELECT 1 AS pri, bm.adm_cd10::text AS key, htype, area_band, bool_or(bm.shared) AS shared,
         count(*) AS n,
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY rent_man) AS rent,
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY deposit_man) AS dep
  FROM t JOIN bm USING (beop_cd10)
  GROUP BY bm.adm_cd10, htype, area_band
  UNION ALL
  SELECT 2, left(beop_cd10, 5), htype, area_band, false, count(*),
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY rent_man),
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY deposit_man)
  FROM t GROUP BY left(beop_cd10, 5), htype, area_band
  UNION ALL
  SELECT 3, '11', htype, area_band, false, count(*),
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY rent_man),
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY deposit_man)
  FROM t GROUP BY htype, area_band
),
cand AS (
  SELECT d.adm_cd10, a.* FROM adm_dong d JOIN agg a ON a.pri = 1 AND a.key = d.adm_cd10
  UNION ALL
  SELECT d.adm_cd10, a.* FROM adm_dong d JOIN agg a ON a.pri = 2 AND a.key = left(d.adm_cd10, 5)
  UNION ALL
  SELECT d.adm_cd10, a.* FROM adm_dong d JOIN agg a ON a.pri = 3
)
INSERT INTO rent_stats (adm_cd10, housing_type, area_band, rent_p25, rent_p50, rent_p75,
                        deposit_p25, deposit_p50, deposit_p75, n, fallback, shared_beop,
                        period_start, period_end)
SELECT DISTINCT ON (adm_cd10, htype, area_band)
       adm_cd10, htype, area_band, rent[1], rent[2], rent[3], dep[1], dep[2], dep[3], n,
       (ARRAY['dong', 'gu', 'seoul'])[pri], shared, %(start)s, %(end)s
FROM cand
WHERE n >= %(min_n)s OR pri = 3
ORDER BY adm_cd10, htype, area_band, pri
"""

_UNMAPPED = """
SELECT count(*) FROM rent_contract c
WHERE c.rent_kind = 'wolse' AND c.contract_date BETWEEN %(start)s AND %(end)s
  AND NOT EXISTS (SELECT 1 FROM adm_beop_map m WHERE m.beop_cd10 = c.beop_cd10)
"""


def refresh_rent_stats(
    conn: psycopg.Connection,
    as_of: date,
    *,
    min_n: int = MIN_SAMPLE,
    exclude_recent_months: int = EXCLUDE_RECENT_MONTHS,
    window_months: int = WINDOW_MONTHS,
) -> StatsResult:
    """rent_stats를 통째로 다시 만든다. 호출하는 쪽 트랜잭션 안에서 부른다."""
    start, end = stats_period(as_of, exclude_recent_months, window_months)
    conn.execute("DELETE FROM rent_stats")
    conn.execute(_REFRESH_STATS, {"start": start, "end": end, "min_n": min_n})
    levels = dict(conn.execute("SELECT fallback, count(*) FROM rent_stats GROUP BY 1").fetchall())
    unmapped = conn.execute(_UNMAPPED, {"start": start, "end": end}).fetchone()[0]
    if unmapped:
        logger.warning("매핑표에 없는 법정동의 월세 계약 %d건이 동 값에서 빠졌다", unmapped)
    result = StatsResult(
        start, end, {k: levels.get(k, 0) for k in ("dong", "gu", "seoul")}, unmapped
    )
    logger.info("rent_stats refreshed: %s", result)
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.data.rent")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_load = sub.add_parser("load")
    p_load.add_argument("snapshot", type=Path)
    p_load.add_argument("--min-n", type=int, default=MIN_SAMPLE)
    p_load.add_argument("--include-blank-flag", action="store_true")
    args = parser.parse_args(argv)
    with psycopg.connect(os.environ.get("DATABASE_URL", "")) as conn:
        result = load_rent(
            conn, args.snapshot, min_n=args.min_n, include_blank_flag=args.include_blank_flag
        )
    if result.held:
        # 나머지 달은 커밋됐다. 막힌 달은 사람이 확인하도록 실패로 끝낸다.
        raise SystemExit(1)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
