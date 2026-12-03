"""월세 시세 적재·통계 (S1b).

uv run python -m sari.data.rent load <스냅샷 폴더>   # rent_contract 적재 + rent_stats 재계산(멱등)

스냅샷: `raw/seoul-rent/<수집일>/` 아래 계약월별 페이지 `<YYYY-MM>_<페이지>.json`과 manifest.json.
페이지는 OA-21276 응답 그대로다. 계약월이 적재 단위(load_unit)이고, 계약월씩 읽고 정제·가드·교체해
메모리에는 한 달 치만 둔다. rent_stats는 행정동 × 주거유형 부분집합(비트마스크) × 면적 구간이다.
수집(서울 열린데이터 호출)은 키가 생기면 수집 Lambda로 붙인다.
"""

import argparse
import hashlib
import json
import logging
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import psycopg

from sari.data.adm_dong import EXPECTED_DONGS, LoadHeldError
from sari.data.guard import plan_unit_replacements
from sari.data.rent_clean import API_KEY, CleanReport, RentRow, clean_rows
from sari.data.rent_source import (
    RAW_BACKFILL_RE,
    MissingContractMonthsError,
    iter_requested_months,
    parse_api_total,
)
from sari.data.snapshot import read_file, read_manifest
from sari.db.env import database_url
from sari.db.rows import fetch_one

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
# 주거유형 비트. rent_stats.type_mask는 유형 부분집합(1~15)이고 15가 전체('all')다.
# _REFRESH_STATS의 CASE와 같은 값이어야 한다.
TYPE_BITS = {"아파트": 1, "오피스텔": 2, "연립다세대": 4, "단독다가구": 8}
ALL_TYPES = 15
_OK_CODES = {"INFO-000", "INFO-200"}  # 정상, 해당 데이터 없음
_PAGE_FILE = re.compile(r"^(\d{4}-\d{2})_\d+\.json$")
_COLUMNS = (
    "natural_key, contract_month, beop_cd10, housing_type, jibun_main, jibun_sub, floor,"
    " building_name, build_year, area_m2, deposit_man, rent_man, contract_date, new_renewal"
)


class RentLoadError(ValueError):
    """스냅샷이나 적재 결과를 믿을 수 없어 아무것도 바꾸지 않았다(트랜잭션 롤백).

    code: total_mismatch | invalid_share | empty_month | missing_months | unmapped_share
          | stats_coverage | stale_stats_period | snapshot_conflict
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


def type_mask(types: Iterable[str]) -> int:
    """주거유형 목록 → rent_stats.type_mask. 비었거나 모르는 유형이면 ValueError(S4 요청 검증)."""
    mask = 0
    for name in types:
        if name not in TYPE_BITS:
            raise ValueError(f"주거유형을 모른다: {name!r}")
        mask |= TYPE_BITS[name]
    if not mask:
        raise ValueError("주거유형을 하나 이상 고른다")
    return mask


def _month_start(d: date, offset: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + offset, 12)
    return date(y, m + 1, 1)


def stats_period(as_of: date, exclude_recent_months: int, window_months: int) -> tuple[date, date]:
    """as_of가 속한 달부터 exclude_recent_months개월을 빼고 그 앞 window_months개월(양끝 포함)."""
    end_excl = _month_start(as_of, 1 - exclude_recent_months)
    return _month_start(end_excl, -window_months), end_excl - timedelta(days=1)


def _page_rows(name: str, data: bytes) -> tuple[int, list[dict[str, Any]]]:
    """페이지 하나의 (API 총건수, 원본 행). 오류 응답이면 ValueError."""
    body = json.loads(data)
    payload = body.get(API_KEY, body)
    result = payload.get("RESULT") or {}
    code = result.get("CODE")
    if code not in _OK_CODES:
        raise ValueError(f"{name}: API 오류 응답 {code} {result.get('MESSAGE')}")
    if code == "INFO-200":  # 해당 데이터 없음은 총건수를 주지 않는다
        return 0, []
    if "list_total_count" not in payload:
        raise RentLoadError(
            "total_mismatch", f"{name}: list_total_count가 없어 빠진 페이지를 알 수 없다"
        )
    try:
        total = parse_api_total(payload["list_total_count"])
    except ValueError as error:
        raise RentLoadError("total_mismatch", f"{name}: list_total_count 형식 오류") from error
    return total, payload.get("row") or []


def iter_month_pages(
    folder: Path, manifest: Mapping[str, Any]
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """계약월 순서로 그 달 페이지만 읽어 (월, 원본 행)을 낸다. 메모리에는 한 달 치만 둔다.

    파일 이름은 처음에 모두 검사한다. 달마다 받은 행 수를 API 총건수(list_total_count)와 맞춰 보고,
    빠진 페이지나 수집 도중 바뀐 총건수는 RentLoadError(total_mismatch)다.
    """

    # 새 백필 수집기의 원본 스냅샷 처리
    source = str(manifest.get("source", ""))
    match = RAW_BACKFILL_RE.fullmatch(source)

    if match:
        start_month, end_month = match.groups()

        try:
            # 원본은 모두 검증하고 요청 범위의 월만 적재한다.
            yield from iter_requested_months(
                folder,
                manifest,
                start_month,
                end_month,
            )
        except MissingContractMonthsError as error:
            raise RentLoadError(
                "missing_months",
                str(error),
            ) from error

        return

    if manifest.get("collection_mode") == "monthly_refresh":
        raise ValueError("월간 갱신 스냅샷의 출처가 올바르지 않다")

    # 이 아래부터 기존 월별 파일 처리 코드를 유지한다.

    names: dict[str, list[str]] = defaultdict(list)
    for name in sorted(manifest["files"]):
        match = _PAGE_FILE.match(name)
        if not match:
            raise ValueError(f"파일 이름이 <YYYY-MM>_<페이지>.json이 아니다: {name!r}")
        names[match.group(1)].append(name)
    for month in sorted(names):
        rows: list[dict[str, Any]] = []
        totals: set[int] = set()
        for name in names[month]:
            total, page = _page_rows(name, read_file(folder, manifest, name))
            totals.add(total)
            rows.extend(page)
        if totals != {len(rows)}:
            raise RentLoadError(
                "total_mismatch",
                f"{month}: 받은 행 {len(rows)}건이 list_total_count {sorted(totals)}와 다르다."
                " 빠진 페이지가 있거나 수집 중 자료가 바뀌었으니 다시 수집한다.",
            )
        yield month, rows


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


_MONTH_CHECKSUM = """
SELECT count(*), md5(coalesce(string_agg(natural_key, ',' ORDER BY natural_key), ''))
FROM rent_contract WHERE contract_month = %s
"""
# greatest는 NULL을 건너뛴다(high-water 열이 생기기 전 행).
_LOADED_UNITS = """
SELECT unit, greatest(row_count, max_row_count), snapshot, snapshot_collected, snapshot_sha256
FROM load_unit WHERE source = %s
"""
_UPSERT_UNIT = """
INSERT INTO load_unit
  (source, unit, row_count, max_row_count, checksum, snapshot, snapshot_collected, snapshot_sha256)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (source, unit) DO UPDATE SET
  row_count = EXCLUDED.row_count,
  max_row_count = greatest(load_unit.max_row_count, load_unit.row_count, EXCLUDED.row_count),
  checksum = EXCLUDED.checksum,
  snapshot = EXCLUDED.snapshot,
  snapshot_collected = EXCLUDED.snapshot_collected,
  snapshot_sha256 = EXCLUDED.snapshot_sha256,
  loaded_at = now()
"""


def _replace_month(
    conn: psycopg.Connection,
    month: str,
    rows: list[RentRow],
    snapshot: str,
    *,
    collected: date | None = None,
    snapshot_sha256: str | None = None,
) -> None:
    conn.execute("DELETE FROM rent_contract WHERE contract_month = %s", (month,))
    _copy_rows(conn, rows)
    count, checksum = fetch_one(conn, _MONTH_CHECKSUM, (month,))
    conn.execute(
        _UPSERT_UNIT, (SOURCE, month, count, count, checksum, snapshot, collected, snapshot_sha256)
    )


def _snapshot_date(snapshot: str) -> date | None:
    """원본 버전을 기록하기 전에 적재한 단위는 스냅샷 경로에서 수집일을 읽는다."""
    try:
        return date.fromisoformat(snapshot.rsplit("/", 1)[-1])
    except ValueError:
        return None


def _loaded_version(
    snapshot: str, collected: date | None, digest: str | None
) -> tuple[date | None, str | None]:
    path_date = _snapshot_date(snapshot)
    if path_date is not None and path_date != collected:
        # 롤백 중 구 적재기가 경로만 갱신한 행은 실제 경로의 날짜를 사용하고 옛 지문을 버린다.
        return path_date, None
    return collected, digest


def _month_sha256(rows: list[dict[str, Any]]) -> str:
    """원본 파일 분할에 영향받지 않는 계약월 해시. 중복 정제에 쓰는 행 순서를 보존한다."""
    digest = hashlib.sha256()
    for row in rows:
        digest.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode())
        digest.update(b"\n")
    return digest.hexdigest()


@dataclass(frozen=True)
class _MonthsLoaded:
    report: CleanReport
    raw_total: int
    rows: int
    replaced: list[str]
    held: list[str]
    empty: list[str]


def _load_months(
    conn: psycopg.Connection, folder: Path, manifest: Mapping[str, Any], include_blank_flag: bool
) -> _MonthsLoaded:
    """계약월마다 읽고 → 정제 → 최고 행 수 가드 → 교체한다. 호출하는 쪽 트랜잭션 안에서 부른다."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (SOURCE,))
    # 직전 값이 아니라 최고 값과 비교해 조금씩 줄어드는 적재가 기준을 끌어내리지 못하게 한다.
    units = conn.execute(_LOADED_UNITS, (SOURCE,)).fetchall()
    high_water = {unit: count for unit, count, *_ in units}
    versions = {
        unit: _loaded_version(snapshot, collected, digest)
        for unit, _, snapshot, collected, digest in units
    }
    collected = date.fromisoformat(manifest["collected"])
    snapshot = f"raw/{manifest['source']}/{collected.isoformat()}"
    report, raw_total, loaded = CleanReport(), 0, 0
    replaced: list[str] = []
    held: list[str] = []
    empty: list[str] = []
    for month, raws in iter_month_pages(folder, manifest):
        raw_total += len(raws)
        previous_date, previous_sha256 = versions.get(month, (None, None))
        if previous_date is not None and collected < previous_date:
            logger.info("%s: 이전 수집본 %s 건너뜀 (현재 %s)", month, collected, previous_date)
            del raws
            continue

        if collected == previous_date and previous_sha256 is None:
            # 원본 해시 도입 전에 확정된 월은 같은 날 자료로 교체하지 않는다.
            logger.info("%s: 같은 날의 기존 수집본 %s 유지", month, collected)
            del raws
            continue

        snapshot_sha256 = _month_sha256(raws)
        if collected == previous_date and snapshot_sha256 != previous_sha256:
            raise RentLoadError(
                "snapshot_conflict", f"{month}: 같은 수집일 {collected}의 원본 내용이 달라졌다"
            )

        start = date.fromisoformat(f"{month}-01")
        end = _month_start(start, 1) - timedelta(days=1)
        rows, month_report = clean_rows(raws, start, end, include_blank_flag=include_blank_flag)
        del raws  # 다음 달을 읽는 동안 이 달 원본을 붙잡지 않는다
        report += month_report
        if not rows:
            empty.append(month)
        elif plan_unit_replacements(high_water, {month: len(rows)}).held:
            held.append(month)
        else:
            _replace_month(
                conn, month, rows, snapshot, collected=collected, snapshot_sha256=snapshot_sha256
            )
            replaced.append(month)
            loaded += len(rows)
    return _MonthsLoaded(report, raw_total, loaded, replaced, held, empty)


def _check_snapshot(
    manifest: Mapping[str, Any], months: _MonthsLoaded, max_invalid_share: float
) -> None:
    """스냅샷 전체 검사. 실패하면 예외를 내서 호출하는 쪽 트랜잭션이 롤백되게 한다."""
    is_raw_backfill = bool(RAW_BACKFILL_RE.fullmatch(str(manifest.get("source", ""))))

    if not is_raw_backfill and months.raw_total != manifest["row_count"]:
        raise ValueError(
            f"원본 행 수 {months.raw_total}가 manifest 행 수 {manifest['row_count']}와 다르다"
        )
    report = months.report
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
    if months.empty:
        raise RentLoadError(
            "empty_month", f"정제 후 0행인 계약월: {', '.join(months.empty)}", report
        )
    if report.blank_share > BLANK_FLAG_WARN_SHARE:
        logger.warning("신규·갱신 빈 값 비율 %.1f%%가 10%%를 넘는다", report.blank_share * 100)
    if months.held:
        logger.error("행 수가 최고 기록의 절반 밑이라 교체하지 않은 계약월: %s", months.held)


@dataclass(frozen=True)
class ContractStageResult:
    """통계 재계산 없이 계약 데이터만 적재한 결과."""

    rows: int
    replaced: list[str]
    report: CleanReport
    source_consistency: str | None = None  # 기존 스냅샷은 원본 일관성 검증 방식을 기록하지 않았다.


def _check_snapshot_path(folder: Path, source: str, manifest: Mapping[str, Any]) -> None:
    # load_unit에 기록할 경로를 건물 적재기가 같은 원본으로 해석할 수 있어야 한다.
    collected = manifest.get("collected", "")
    try:
        canonical_date = date.fromisoformat(collected).isoformat()
    except (TypeError, ValueError) as error:
        raise RentLoadError(
            "snapshot_path", f"manifest 수집일이 잘못됐다: {collected!r}"
        ) from error
    expected = ("raw", source, canonical_date)
    if collected != canonical_date or folder.resolve().parts[-3:] != expected:
        raise RentLoadError(
            "snapshot_path", f"스냅샷 경로는 raw/{source}/{canonical_date}여야 한다"
        )


def stage_rent_contracts(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    *,
    include_blank_flag: bool = False,
    max_invalid_share: float = MAX_INVALID_SHARE,
) -> ContractStageResult:
    """월별 원본을 검증하고 rent_contract/load_unit만 갱신한다.

    12개월 시세 통계가 아직 준비되지 않은 초기 백필 단계용.
    기존 load_rent()의 통계 재계산 동작은 변경하지 않는다.
    """
    snapshot_dir = snapshot_dir.resolve()
    manifest = read_manifest(snapshot_dir)
    source = str(manifest.get("source", ""))

    if source != SOURCE and not RAW_BACKFILL_RE.fullmatch(source):
        raise RentLoadError(
            "unexpected_source",
            f"전월세 수집 스냅샷이 아니다: {source}",
        )

    _check_snapshot_path(snapshot_dir, source, manifest)
    if not manifest["files"]:
        raise RentLoadError("missing_months", "계약월 원본 파일이 없는 스냅샷이다")
    with conn.transaction():
        months = _load_months(
            conn,
            snapshot_dir,
            manifest,
            include_blank_flag,
        )
        _check_snapshot(
            manifest,
            months,
            max_invalid_share,
        )

        # 일부 월만 갱신된 상태를 허용하지 않는다.
        if months.held:
            raise RentLoadError(
                "held_months",
                f"교체가 보류된 계약월: {months.held}",
                months.report,
            )

    consistency = manifest.get("source_consistency")
    return ContractStageResult(
        rows=months.rows,
        replaced=months.replaced,
        report=months.report,
        source_consistency=consistency if isinstance(consistency, str) else None,
    )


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
    """스냅샷을 계약월씩 읽어 정제·교체하고 rent_stats를 다시 계산한다(한 트랜잭션).

    스냅샷이 의심스럽거나(총건수 불일치·형식 오류·0행인 달) 결과가 의심스러우면(매핑 누락·동 × 구간
    'all' 값 누락) 롤백하고 RentLoadError를 낸다. 급감 가드에 막힌 달이 있으면 나머지를 커밋한 뒤
    RentHeldError(LoadHeldError)를 낸다.
    """
    manifest = read_manifest(snapshot_dir)
    source = str(manifest.get("source", ""))
    if RAW_BACKFILL_RE.fullmatch(source):
        _check_snapshot_path(snapshot_dir, source, manifest)
    with conn.transaction():
        months = _load_months(conn, snapshot_dir, manifest, include_blank_flag)
        _check_snapshot(manifest, months, max_invalid_share)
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
        rows=months.rows,
        replaced=months.replaced,
        held=months.held,
        report=months.report,
        stats=stats,
    )
    logger.info("rent loaded: %s", result)
    if result.held:
        # 나머지 달은 커밋됐다. CLI·적재 Lambda 등 모든 호출자가 실패로 끝나 사람이 확인하게 한다.
        raise RentHeldError(result)
    return result


# 월세 계약(rent_kind = wolse)만 쓴다. 계약마다 그 유형 비트를 포함하는 부분집합 8개로 펼쳐
# (type_mask 1~15) 부분집합마다 분위수를 낸다. 행정동 값은 매핑표로 붙인다(공유 법정동은 각 동에
# 모두 들어감, shared_beop). 구 값은 법정동코드 앞 5자리로 직접 집계해 중복이 없다.
# 서울 값은 표본이 모자라도 마지막 대체값이다. 묶음 키 문자열은 COLLATE "C"로 비교해 정렬을 줄인다.
_REFRESH_STATS = """
WITH w AS (
  SELECT beop_cd10, area_band COLLATE "C" AS band, rent_man, deposit_man,
         CASE housing_type WHEN '아파트' THEN 1 WHEN '오피스텔' THEN 2
                           WHEN '연립다세대' THEN 4 WHEN '단독다가구' THEN 8 END AS bit
  FROM rent_contract
  WHERE rent_kind = 'wolse' AND contract_date BETWEEN %(start)s AND %(end)s
),
subsets AS (
  SELECT b.bit, m.mask
  FROM unnest(ARRAY[1, 2, 4, 8]) AS b(bit) JOIN generate_series(1, 15) AS m(mask)
    ON (m.mask & b.bit) <> 0
),
t AS (
  SELECT w.beop_cd10, s.mask, w.band, w.rent_man, w.deposit_man
  FROM w JOIN subsets s USING (bit)
),
bm AS (
  SELECT adm_cd10::text COLLATE "C" AS key, beop_cd10,
         count(*) OVER (PARTITION BY beop_cd10) > 1 AS shared
  FROM adm_beop_map
),
agg AS (
  SELECT 1 AS pri, bm.key, t.mask, t.band, bool_or(bm.shared) AS shared, count(*) AS n,
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY t.rent_man) AS rent,
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY t.deposit_man) AS dep
  FROM t JOIN bm USING (beop_cd10)
  GROUP BY bm.key, t.mask, t.band
  UNION ALL
  SELECT 2, left(beop_cd10, 5) COLLATE "C", mask, band, false, count(*),
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY rent_man),
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY deposit_man)
  FROM t GROUP BY 2, 3, 4
  UNION ALL
  SELECT 3, '11' COLLATE "C", mask, band, false, count(*),
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY rent_man),
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY deposit_man)
  FROM t GROUP BY 3, 4
),
cand AS (
  SELECT d.adm_cd10, a.* FROM adm_dong d
  JOIN agg a ON a.pri = 1 AND a.key = d.adm_cd10::text COLLATE "C"
  UNION ALL
  SELECT d.adm_cd10, a.* FROM adm_dong d
  JOIN agg a ON a.pri = 2 AND a.key = left(d.adm_cd10, 5) COLLATE "C"
  UNION ALL
  SELECT d.adm_cd10, a.* FROM adm_dong d JOIN agg a ON a.pri = 3
)
INSERT INTO rent_stats (adm_cd10, type_mask, area_band, rent_p25, rent_p50, rent_p75,
                        deposit_p25, deposit_p50, deposit_p75, n, fallback, shared_beop,
                        period_start, period_end)
SELECT DISTINCT ON (adm_cd10, mask, band)
       adm_cd10, mask, band, rent[1], rent[2], rent[3], dep[1], dep[2], dep[3], n,
       (ARRAY['dong', 'gu', 'seoul'])[pri], shared, %(start)s, %(end)s
FROM cand
WHERE n >= %(min_n)s OR pri = 3
ORDER BY adm_cd10, mask, band, pri
"""

_LOADED_MONTHS = "SELECT unit FROM load_unit WHERE source = %s AND unit = ANY(%s) AND row_count > 0"

# 집계 후 검사: 행정동 수, 'all' 값이 없는 동 × 구간 수, 기간 안 월세 중 매핑 누락 수와 전체 수.
_CHECKS = """
SELECT
  (SELECT count(*) FROM adm_dong),
  (SELECT count(*) FROM adm_dong d CROSS JOIN unnest(%(bands)s::text[]) AS b(band)
   WHERE NOT EXISTS (SELECT 1 FROM rent_stats s WHERE s.adm_cd10 = d.adm_cd10
                     AND s.type_mask = %(all)s AND s.area_band = b.band)),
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
    preserve_current_period: bool = False,
) -> StatsResult:
    """rent_stats를 통째로 다시 만든다. 호출하는 쪽 트랜잭션 안에서 부른다.

    월간 재처리는 현재 운영 종료일을 하한으로 삼을 수 있다. 그 외에 운영 기간 종료일이
    뒤로 가거나, 기간 안에 적재하지 않은 달이 있거나, 매핑 누락 또는 커버리지 검사를
    통과하지 못하면 RentLoadError를 내서 호출하는 쪽 트랜잭션을 롤백한다.
    """
    start, end = stats_period(as_of, exclude_recent_months, window_months)
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (SOURCE,))
    (current_end,) = fetch_one(conn, "SELECT max(period_end) FROM rent_stats")
    if current_end is not None and end < current_end:
        if not preserve_current_period:
            raise RentLoadError(
                "stale_stats_period",
                "운영 통계 기간을 과거로 변경할 수 없다: "
                f"현재 종료일 {current_end}, 요청 종료일 {end}",
            )
        end = current_end
        start = _month_start(end, 1 - window_months)

    # 서울 대체값이 빈칸을 채우므로 커버리지 검사만으로는 몇 달만 적재된 것을 못 잡는다.
    months = [_month_start(start, i).strftime("%Y-%m") for i in range(window_months)]
    loaded = {unit for (unit,) in conn.execute(_LOADED_MONTHS, (SOURCE, months))}
    if missing_months := [m for m in months if m not in loaded]:
        raise RentLoadError(
            "missing_months",
            f"통계 기간 {start} ~ {end} 중 적재하지 않은 계약월: {', '.join(missing_months)}."
            f" {window_months}개월을 모두 적재한 뒤 다시 계산한다.",
        )
    conn.execute("DELETE FROM rent_stats")
    conn.execute(_REFRESH_STATS, {"start": start, "end": end, "min_n": min_n})
    levels = dict(conn.execute("SELECT fallback, count(*) FROM rent_stats GROUP BY 1").fetchall())
    params = {"bands": list(AREA_BANDS), "all": ALL_TYPES, "start": start, "end": end}
    dongs, missing, unmapped, window_total = fetch_one(conn, _CHECKS, params)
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
    p_stage = sub.add_parser(
        "stage-contracts",
        help="통계 계산 없이 월별 계약 데이터만 DB에 적재",
    )
    p_stage.add_argument("snapshot", type=Path)
    args = parser.parse_args(argv)
    # 막힌 달(LoadHeldError)·의심스러운 스냅샷(RentLoadError)은 잡지 않아 종료 코드 1로 끝난다.
    with psycopg.connect(database_url()) as conn:
        if args.cmd == "stage-contracts":
            result = stage_rent_contracts(
                conn,
                args.snapshot,
            )
            print("계약 데이터 적재 완료")
            print("원본 일관성 (source_consistency):", result.source_consistency or "미기록")
            print("정제·적재 행 수:", result.rows)
            print("적재 계약월:", result.replaced)
            print("중복 제거:", result.report.duplicate)
            print("형식 오류:", result.report.invalid)
            print("통계 계산: 미실행")
        else:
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
