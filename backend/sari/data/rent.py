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

from sari.data.adm_dong import EXPECTED_DONGS, LoadHeldError
from sari.data.guard import UnitPlan, plan_unit_replacements
from sari.data.rent_clean import API_KEY, CleanReport, RentRow, clean_rows
from sari.data.snapshot import read_snapshot

logger = logging.getLogger(__name__)

SOURCE = "seoul-rent"
MIN_SAMPLE = 30  # 표본이 이보다 적으면 구 → 서울 값으로 대체
EXCLUDE_RECENT_MONTHS = 2  # 수집월과 그 전달은 신고가 덜 들어와 통계에서 뺀다
WINDOW_MONTHS = 12
BLANK_FLAG_WARN_SHARE = 0.10  # 넘으면 빈 값 포함·제외 중앙값 비교로 규칙을 정한다(plan S1b)
# 형식 오류 행이 이보다 많으면 응답 필드가 바뀐 것으로 보고 적재하지 않는다.
MAX_INVALID_SHARE = 0.01
MAX_UNMAPPED_SHARE = 0.01  # 매핑표에 없는 법정동 계약이 이보다 많으면 매핑표를 의심한다
AREA_BANDS = ("le33", "33to60", "gt60")
_OK_CODES = {"INFO-000", "INFO-200"}  # 정상, 해당 데이터 없음
_PAGE_FILE = re.compile(r"^(\d{4}-\d{2})_\d+\.json$")
_COLUMNS = (
    "natural_key, contract_month, beop_cd10, housing_type, jibun_main, jibun_sub, floor,"
    " building_name, build_year, area_m2, deposit_man, rent_man, contract_date, new_renewal"
)


class RentLoadError(ValueError):
    """스냅샷이나 적재 결과를 믿을 수 없어 아무것도 바꾸지 않았다(트랜잭션 롤백).

    code: total_mismatch | invalid_share | empty_month | unmapped_share | stats_coverage
    """

    def __init__(self, code: str, message: str, report: CleanReport | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.report = report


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


class RentHeldError(LoadHeldError):
    """행 수가 최고 기록의 절반 밑으로 줄어 교체하지 않은 계약월이 있다. 나머지 달은 커밋됐다."""

    def __init__(self, result: LoadResult) -> None:
        super().__init__(
            f"{SOURCE} 계약월 {', '.join(result.held)}: 행 수 급감으로 교체하지 않았다"
        )
        self.result = result


def _month_start(d: date, offset: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + offset, 12)
    return date(y, m + 1, 1)


def stats_period(as_of: date, exclude_recent_months: int, window_months: int) -> tuple[date, date]:
    """as_of가 속한 달부터 exclude_recent_months개월을 빼고 그 앞 window_months개월(양끝 포함)."""
    end_excl = _month_start(as_of, 1 - exclude_recent_months)
    return _month_start(end_excl, -window_months), end_excl - timedelta(days=1)


def read_pages(files: dict[str, bytes]) -> dict[str, list[dict[str, Any]]]:
    """파일 이름의 계약월별로 원본 행을 모으고, 달마다 API가 알려 준 총건수와 맞춰 본다.

    빠진 페이지나 수집 도중 바뀐 총건수는 RentLoadError(total_mismatch)다. 행이 없는 달도 남긴다.
    """
    pages: dict[str, list[dict[str, Any]]] = defaultdict(list)
    totals: dict[str, set[int]] = defaultdict(set)
    for name in sorted(files):
        match = _PAGE_FILE.match(name)
        if not match:
            raise ValueError(f"파일 이름이 <YYYY-MM>_<페이지>.json이 아니다: {name!r}")
        month = match.group(1)
        body = json.loads(files[name])
        payload = body.get(API_KEY, body)
        result = payload.get("RESULT") or {}
        code = result.get("CODE")
        if code not in _OK_CODES:
            raise ValueError(f"{name}: API 오류 응답 {code} {result.get('MESSAGE')}")
        if code == "INFO-200":  # 해당 데이터 없음은 총건수를 주지 않는다
            totals[month].add(0)
        elif "list_total_count" not in payload:
            raise RentLoadError(
                "total_mismatch", f"{name}: list_total_count가 없어 빠진 페이지를 알 수 없다"
            )
        else:
            totals[month].add(int(payload["list_total_count"]))
        pages[month].extend(payload.get("row") or [])
    for month, rows in pages.items():
        if totals[month] != {len(rows)}:
            raise RentLoadError(
                "total_mismatch",
                f"{month}: 받은 행 {len(rows)}건이 list_total_count {sorted(totals[month])}와"
                " 다르다. 빠진 페이지가 있거나 수집 중 자료가 바뀌었으니 다시 수집한다.",
            )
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


def _clean_snapshot(
    pages: dict[str, list[dict[str, Any]]], *, include_blank_flag: bool, max_invalid_share: float
) -> tuple[dict[str, list[RentRow]], CleanReport]:
    """계약월마다 정제한다. 형식 오류가 많거나 0행인 달이 있으면 쓰기 전에 실패한다."""
    report = CleanReport()
    cleaned: dict[str, list[RentRow]] = {}
    for month, raws in pages.items():
        start = date.fromisoformat(f"{month}-01")
        end = _month_start(start, 1) - timedelta(days=1)
        rows, month_report = clean_rows(raws, start, end, include_blank_flag=include_blank_flag)
        cleaned[month] = rows
        report += month_report
    if report.invalid_share > max_invalid_share:
        raise RentLoadError(
            "invalid_share",
            f"형식 오류 비율 {report.invalid_share:.1%}({report.invalid}/{report.total})가"
            f" 상한 {max_invalid_share:.1%}를 넘는다. 응답 필드가 바뀌었는지 확인한다."
            f" 예: {report.invalid_samples}",
            report,
        )
    if report.invalid:
        logger.warning("형식 오류로 뺀 행 %d개, 예: %s", report.invalid, report.invalid_samples)
    # 서울 전체 한 달 계약이 0건일 수는 없다. 갱신만 있거나 빈 페이지면 수집·정제를 의심한다.
    empty = sorted(m for m, rows in cleaned.items() if not rows)
    if empty:
        raise RentLoadError("empty_month", f"정제 후 0행인 계약월: {', '.join(empty)}", report)
    if report.blank_share > BLANK_FLAG_WARN_SHARE:
        logger.warning("신규·갱신 빈 값 비율 %.1f%%가 10%%를 넘는다", report.blank_share * 100)
    return cleaned, report


_UNIT_CHECKSUMS = """
SELECT u.m, count(c.natural_key),
       md5(coalesce(string_agg(c.natural_key, ',' ORDER BY c.natural_key), ''))
FROM unnest(%s::text[]) AS u(m)
LEFT JOIN rent_contract c ON c.contract_month = u.m
GROUP BY u.m
"""
# greatest는 NULL을 건너뛴다(high-water 열이 생기기 전 행).
_HIGH_WATER = "SELECT unit, greatest(row_count, max_row_count) FROM load_unit WHERE source = %s"
_UPSERT_UNIT = """
INSERT INTO load_unit (source, unit, row_count, max_row_count, checksum, snapshot)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (source, unit) DO UPDATE SET
  row_count = EXCLUDED.row_count,
  max_row_count = greatest(load_unit.max_row_count, load_unit.row_count, EXCLUDED.row_count),
  checksum = EXCLUDED.checksum,
  snapshot = EXCLUDED.snapshot,
  loaded_at = now()
"""


def _replace_units(
    conn: psycopg.Connection, cleaned: dict[str, list[RentRow]], snapshot: str
) -> UnitPlan:
    """계약월을 최고 행 수와 비교해 교체하고 load_unit을 갱신한다. 트랜잭션 안에서 부른다."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (SOURCE,))
    # 직전 값이 아니라 최고 값과 비교해 조금씩 줄어드는 적재가 기준을 끌어내리지 못하게 한다.
    high_water = dict(conn.execute(_HIGH_WATER, (SOURCE,)).fetchall())
    plan = plan_unit_replacements(high_water, {m: len(rows) for m, rows in cleaned.items()})
    if plan.held:
        logger.error("행 수가 최고 기록의 절반 밑이라 교체하지 않은 계약월: %s", plan.held)
    conn.execute("DELETE FROM rent_contract WHERE contract_month = ANY(%s)", (plan.replace,))
    _copy_rows(conn, [r for m in plan.replace for r in cleaned[m]])
    for month, count, checksum in conn.execute(_UNIT_CHECKSUMS, (plan.replace,)).fetchall():
        conn.execute(_UPSERT_UNIT, (SOURCE, month, count, count, checksum, snapshot))
    return plan


def load_rent(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    *,
    as_of: date | None = None,
    min_n: int = MIN_SAMPLE,
    exclude_recent_months: int = EXCLUDE_RECENT_MONTHS,
    window_months: int = WINDOW_MONTHS,
    include_blank_flag: bool = False,
    max_invalid_share: float = MAX_INVALID_SHARE,
    max_unmapped_share: float = MAX_UNMAPPED_SHARE,
    expected_dongs: int = EXPECTED_DONGS,
) -> LoadResult:
    """스냅샷을 정제해 계약월 단위로 교체하고 rent_stats를 다시 계산한다(한 트랜잭션).

    스냅샷이 의심스러우면(총건수 불일치·형식 오류·0행인 달) 쓰기 전에, 결과가 의심스러우면
    (매핑 누락·동 × 구간 'all' 값 누락) 롤백하고 RentLoadError를 낸다.
    급감 가드에 막힌 달이 있으면 나머지를 커밋한 뒤 RentHeldError(LoadHeldError)를 낸다.
    """
    manifest, files = read_snapshot(snapshot_dir)
    pages = read_pages(files)
    raw_total = sum(len(rows) for rows in pages.values())
    if raw_total != manifest["row_count"]:
        raise ValueError(
            f"원본 행 수 {raw_total}가 manifest 행 수 {manifest['row_count']}와 다르다"
        )
    cleaned, report = _clean_snapshot(
        pages, include_blank_flag=include_blank_flag, max_invalid_share=max_invalid_share
    )

    snapshot = "/".join(snapshot_dir.resolve().parts[-3:])
    with conn.transaction():
        plan = _replace_units(conn, cleaned, snapshot)
        stats = refresh_rent_stats(
            conn,
            as_of or date.fromisoformat(manifest["collected"]),
            min_n=min_n,
            exclude_recent_months=exclude_recent_months,
            window_months=window_months,
            max_unmapped_share=max_unmapped_share,
            expected_dongs=expected_dongs,
        )
    result = LoadResult(
        rows=sum(len(cleaned[m]) for m in plan.replace),
        replaced=plan.replace,
        held=plan.held,
        report=report,
        stats=stats,
    )
    logger.info("rent loaded: %s", result)
    if plan.held:
        # 나머지 달은 커밋됐다. CLI·적재 Lambda 등 모든 호출자가 실패로 끝나 사람이 확인하게 한다.
        raise RentHeldError(result)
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

# 집계 후 검사: 행정동 수, 'all' 값이 없는 동 × 구간 수, 기간 안 월세 중 매핑 누락 수와 전체 수.
_CHECKS = """
SELECT
  (SELECT count(*) FROM adm_dong),
  (SELECT count(*) FROM adm_dong d CROSS JOIN unnest(%(bands)s::text[]) AS b(band)
   WHERE NOT EXISTS (SELECT 1 FROM rent_stats s WHERE s.adm_cd10 = d.adm_cd10
                     AND s.housing_type = 'all' AND s.area_band = b.band)),
  count(*) FILTER (WHERE NOT EXISTS (
    SELECT 1 FROM adm_beop_map m WHERE m.beop_cd10 = c.beop_cd10)),
  count(*)
FROM rent_contract c
WHERE c.rent_kind = 'wolse' AND c.contract_date BETWEEN %(start)s AND %(end)s
"""


def refresh_rent_stats(
    conn: psycopg.Connection,
    as_of: date,
    *,
    min_n: int = MIN_SAMPLE,
    exclude_recent_months: int = EXCLUDE_RECENT_MONTHS,
    window_months: int = WINDOW_MONTHS,
    max_unmapped_share: float = MAX_UNMAPPED_SHARE,
    expected_dongs: int = EXPECTED_DONGS,
) -> StatsResult:
    """rent_stats를 통째로 다시 만든다. 호출하는 쪽 트랜잭션 안에서 부른다.

    매핑 누락이 상한을 넘거나 행정동 × 구간 'all' 값이 하나라도 없으면 RentLoadError를 내서
    호출하는 쪽 트랜잭션이 롤백되게 한다.
    """
    start, end = stats_period(as_of, exclude_recent_months, window_months)
    conn.execute("DELETE FROM rent_stats")
    conn.execute(_REFRESH_STATS, {"start": start, "end": end, "min_n": min_n})
    levels = dict(conn.execute("SELECT fallback, count(*) FROM rent_stats GROUP BY 1").fetchall())
    row = conn.execute(_CHECKS, {"bands": list(AREA_BANDS), "start": start, "end": end}).fetchone()
    if row is None:
        raise RuntimeError("rent_stats 검사 쿼리가 행을 돌려주지 않았다")
    dongs, missing, unmapped, window_total = row
    if window_total and unmapped / window_total > max_unmapped_share:
        raise RentLoadError(
            "unmapped_share",
            f"매핑표에 없는 법정동의 월세 계약 {unmapped}/{window_total}건이"
            f" 상한 {max_unmapped_share:.1%}를 넘는다. adm_beop_map을 확인한다.",
        )
    if unmapped:
        logger.warning("매핑표에 없는 법정동의 월세 계약 %d건이 동 값에서 빠졌다", unmapped)
    if dongs != expected_dongs or missing:
        raise RentLoadError(
            "stats_coverage",
            f"rent_stats 'all' 값이 모자란다: 행정동 {dongs}개(기대 {expected_dongs})"
            f" × 구간 {len(AREA_BANDS)}개 중 {missing}칸이 비었다.",
        )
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
    p_load.add_argument("--expected-dongs", type=int, default=EXPECTED_DONGS)
    args = parser.parse_args(argv)
    # 막힌 달(LoadHeldError)·의심스러운 스냅샷(RentLoadError)은 잡지 않아 종료 코드 1로 끝난다.
    with psycopg.connect(os.environ.get("DATABASE_URL", "")) as conn:
        load_rent(
            conn,
            args.snapshot,
            min_n=args.min_n,
            include_blank_flag=args.include_blank_flag,
            expected_dongs=args.expected_dongs,
        )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
