"""건물·단지 후보 (S6a, docs/plan.md 6장 D1·D2·D3 결정).

uv run python -m sari.data.buildings load --apt <OA-15818 스냅샷> --rent-raw <data 루트>
    [--graph <commute_graph_v1.json>] [--allow-low-match] [--reset-high-water]
    # 그래프·dong_score를 먼저 확인하고 1·2·3을 차례로 한 뒤 보고(JSON)를 찍는다.
    # 아파트 좌표 매칭률은 보고하며, 보류가 있거나 점수가 빠진 건물이 있으면
    # 0이 아닌 종료 코드로 끝난다.
uv run python -m sari.data.buildings report   # 후보 수·아파트 좌표 매칭률·실패 사유(JSON)

1. load_apartments: OA-15818 단지 목록(아파트 좌표 원천, sari.data.apartments).
2. load_buildings: rent_stats와 같은 기간의 월세 신규 계약을 건물 키(sari.data.jibun)로 묶어
   월세 3건 이상(설정값)이고 면적 구간 하나라도 3건 이상이라 통계 행이 남는 건물만 후보로 둔다.
   유형이 적재 단위이고 후보 수 급감 가드를 단위마다 건다.
   아파트는 같은 지번의 OA-15818 단지 좌표를 붙인다(D1). 행정동은 법정동 매핑이 하나면 그 동,
   여러 동이면 좌표가 든 동, 좌표가 없으면 판정하지 않고 후보 동을 모두 남긴다(shared_beop).
3. compute_building_points: 좌표가 있는 건물만 가까운 역 k개 도보(S2)와 생활편의·교통 점수(S3
   score_points)를 MAX_POINT_CHUNK 이하 묶음마다 한 트랜잭션으로 계산해 저장한다.
   도보 분은 실제 보행 경로가 아니라 직선거리 × 우회계수(1.3) ÷ 보행속도(4.5km/h)로 낸 추정값이다.
   S6b API는 저장된 값만 읽는다.

지번구분(산 여부)은 rent_contract에 열이 없어(S1b) 그 계약월을 적재한 원본 스냅샷
(load_unit.snapshot)을 --rent-raw 아래에서 다시 읽고 S1b의 natural_key로 찾는다.
못 찾으면 실패한다(산을 추측하지 않는다).
shortcut: 원본을 다시 읽는다. S1b가 rent_contract에 LOTNO_SE를 담으면 그 열로 바꾼다.
"""

import argparse
import hashlib
import itertools
import json
import logging
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, LiteralString

import psycopg
from psycopg.pq import TransactionStatus

from sari.commute.build import commute_paths
from sari.commute.calc import dong_station_walk, haversine_km
from sari.commute.graph import Graph, parse_graph
from sari.data.adm_dong import LoadHeldError
from sari.data.amenity import CATEGORIES
from sari.data.apartments import MAX_BAD_SHARE, load_apartments
from sari.data.apartments import SOURCE as APT_SOURCE
from sari.data.building_address import apply_base_coordinates
from sari.data.building_gis import apply_gis_coordinates
from sari.data.building_inputs import (
    CANDIDATE_INPUTS,
    POINT_INPUTS,
    input_fingerprints,
    stage_digest,
)
from sari.data.guard import UnitPlan, plan_unit_replacements
from sari.data.jibun import (
    TYPE_CODES,
    Jibun,
    JibunError,
    building_key,
    display_name,
    normalize_jibun,
    parse_lot_kind,
)
from sari.data.rent import SOURCE as RENT_SOURCE
from sari.data.rent import iter_month_pages
from sari.data.rent_clean import F_LOT_KIND, natural_key
from sari.data.snapshot import read_manifest
from sari.db.env import database_url
from sari.db.rows import fetch_one
from sari.scores import StationPoint, TransitInputs, score_points, walk_minutes

logger = logging.getLogger(__name__)

SOURCE = "building"
TYPES = tuple(TYPE_CODES)  # 아파트·오피스텔·연립다세대(D2-B)
MIN_CONTRACTS = 3  # D2: 12개월 월세 신규 계약 3건 이상만 후보
# 지번을 못 쓰거나 매핑표에 없는 법정동인 계약이 이 비율을 넘으면 형식이 바뀐 것으로 보고 멈춘다.
MAX_DROP_SHARE = 0.05
# 같은 지번 단지 여럿(분양·임대 따로 등록 등)이 이 거리 안이면 가운데 점을 쓴다. 넘으면 모호하다.
MULTI_COMPLEX_MAX_M = 200
MAX_POINT_CHUNK = 5000  # 한 트랜잭션에서 점수를 낼 좌표 수 상한
_RENT_SNAPSHOT = re.compile(
    rf"raw/(?:{RENT_SOURCE}|{RENT_SOURCE}-backfill-\d{{4}}-\d{{2}}-\d{{4}}-\d{{2}})"
    r"/\d{4}-\d{2}-\d{2}"
)


class BuildingLoadError(ValueError):
    """입력이나 결과를 믿을 수 없어 아무것도 바꾸지 않았다(트랜잭션 롤백).

    code: no_rent_stats | rent_raw_missing | lot_kind_missing | jibun_share | empty_type
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code


@dataclass(frozen=True)
class BuildingLoadResult:
    period_start: date
    period_end: date
    contracts: int  # 기간 안 세 유형 월세 신규 계약 수
    excluded: dict[str, int]  # 사유 → 뺀 계약 수(unmapped_beop·no_jibun·bad_jibun·lot_kind)
    candidates: dict[str, int]  # 유형 → 후보 건물 수(교체 여부와 상관없이 이번 계산 값)
    below_threshold: dict[str, int]  # 유형 → 계약이 기준 미만이라 뺀 건물 수
    no_band_stats: dict[str, int]  # 유형 → 계약은 기준 이상이나 기준 이상인 면적 구간이 없어 뺀 수
    replaced: list[str]
    held: list[str]


class BuildingHeldError(LoadHeldError):
    """후보 수가 최고 기록의 절반 밑으로 줄어 교체하지 않은 유형이 있다. 나머지는 커밋됐다."""

    def __init__(self, result: BuildingLoadResult) -> None:
        super().__init__(
            f"{SOURCE} 유형 {', '.join(result.held)}: 후보 수 급감으로 교체하지 않았다"
        )
        self.result = result


@dataclass
class _Group:
    beop_cd10: str
    jibun: Jibun
    housing_type: str
    names: list[str | None] = field(default_factory=list)
    contracts: list[str] = field(default_factory=list)  # natural_key
    bands: Counter[str] = field(default_factory=Counter)  # 면적 구간 → 계약 수


def _require_idle(conn: psycopg.Connection) -> None:
    """열린 트랜잭션 안이면 conn.transaction()이 저장점이 되어 커밋·묶음 경계·ON COMMIT DROP이
    조용히 사라진다. 그러니 열린 트랜잭션이 없는 연결만 받는다."""
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError("열린 트랜잭션이 없는 연결이 필요하다. 먼저 commit 또는 rollback 한다")


# ── 지번구분: 원본 스냅샷 다시 읽기 ───────────────────────────


def load_lot_kinds(
    conn: psycopg.Connection,
    rent_raw: Path,
    months: set[str],
) -> dict[str, str]:
    """계약월 원본에서 natural_key → 지번구분(LOTNO_SE)을 조회한다."""
    units = conn.execute(
        "SELECT unit, snapshot FROM load_unit WHERE source = %s AND unit = ANY(%s)",
        (RENT_SOURCE, sorted(months)),
    ).fetchall()

    by_snapshot: dict[str, set[str]] = defaultdict(set)

    for unit, snapshot in units:
        by_snapshot[snapshot].add(unit)

    kinds: dict[str, str] = {}

    for snapshot, wanted in sorted(by_snapshot.items()):
        if not _RENT_SNAPSHOT.fullmatch(snapshot):
            raise BuildingLoadError(
                "rent_raw_missing",
                f"원본 스냅샷 경로가 이상하다: {snapshot!r}",
            )

        folder = rent_raw / snapshot

        try:
            manifest = read_manifest(folder)
        except FileNotFoundError as error:
            raise BuildingLoadError(
                "rent_raw_missing",
                f"월세 원본 스냅샷이 없다: {folder}. --rent-raw에 raw/가 있는 폴더를 넘긴다.",
            ) from error

        # 경로에 기록된 출처와 manifest의 출처가 같은지 확인
        source = Path(snapshot).parts[1]

        if manifest.get("source") != source:
            raise BuildingLoadError(
                "rent_raw_missing",
                f"원본 출처 불일치: 경로={source}, manifest={manifest.get('source')}",
            )

        if source == RENT_SOURCE:
            # 기존 월별 스냅샷: 필요한 계약월의 파일만 읽는다.
            files = {
                name: digest for name, digest in manifest["files"].items() if name[:7] in wanted
            }

            selected_manifest = {
                **manifest,
                "files": files,
            }
        else:
            # 새 백필 스냅샷: page_*.json 전체를 검증해야
            # 계약월 경계와 원본 완전성을 판단할 수 있다.
            selected_manifest = manifest

        observed: set[str] = set()

        for month, raws in iter_month_pages(
            folder,
            selected_manifest,
        ):
            if month not in wanted:
                continue

            observed.add(month)

            for raw in raws:
                kinds[natural_key(raw)] = str(raw.get(F_LOT_KIND) or "")

        missing = wanted - observed

        if missing:
            raise BuildingLoadError(
                "rent_raw_missing",
                f"원본 스냅샷에서 적재월을 찾지 못했다: {sorted(missing)}",
            )

    return kinds


# ── 계약 → 건물 ─────────────────────────────────────────────

_CONTRACTS = """
SELECT natural_key, contract_month, beop_cd10, housing_type, jibun_main, jibun_sub, building_name,
       area_band
FROM rent_contract
WHERE rent_kind = 'wolse' AND contract_date BETWEEN %(start)s AND %(end)s
  AND housing_type = ANY(%(types)s)
ORDER BY natural_key
"""


def _group_contracts(
    conn: psycopg.Connection, rent_raw: Path, start: date, end: date
) -> tuple[int, dict[str, _Group], Counter[str], dict[str, str]]:
    """기간 안 월세 계약을 건물 키로 묶는다. (계약 수, 건물, 뺀 사유, 법정동 이름)."""
    rows = conn.execute(_CONTRACTS, {"start": start, "end": end, "types": list(TYPES)}).fetchall()
    beop_names = dict(
        conn.execute("SELECT beop_cd10, min(beop_name) FROM adm_beop_map GROUP BY 1").fetchall()
    )
    mapped = [r for r in rows if r[2] in beop_names]
    excluded: Counter[str] = Counter(unmapped_beop=len(rows) - len(mapped))
    kinds = load_lot_kinds(conn, rent_raw, {r[1] for r in mapped})
    missing = [r[0] for r in mapped if r[0] not in kinds]
    if missing:
        raise BuildingLoadError(
            "lot_kind_missing",
            f"원본 스냅샷에서 지번구분을 찾지 못한 계약 {len(missing)}건(예: {missing[:3]})."
            " rent_contract와 원본이 어긋났다. 월세(S1b)를 다시 적재한다.",
        )
    groups: dict[str, _Group] = {}
    for key, _, beop, htype, main, sub, name, band in mapped:
        try:
            jibun = normalize_jibun(main, sub, san=parse_lot_kind(kinds[key]))
        except JibunError as e:
            excluded[e.reason] += 1
            continue
        group = groups.setdefault(building_key(beop, jibun, htype), _Group(beop, jibun, htype))
        group.names.append(name)
        group.contracts.append(key)
        group.bands[band] += 1
    return len(rows), groups, +excluded, beop_names


# ── 쓰기 ────────────────────────────────────────────────────

_STAGE_BUILDINGS = """
INSERT INTO s6a_building
SELECT * FROM unnest(%s::text[], %s::text[], %s::bool[], %s::int[], %s::int[], %s::text[],
                     %s::text[])
"""
_STAGE_CONTRACTS = (
    "INSERT INTO s6a_contract SELECT * FROM unnest(%s::text[], %s::text[])"  # (natural_key, 건물)
)
# 아파트 좌표: 같은 지번의 ok 단지. 여럿이면 서로 MULTI_COMPLEX_MAX_M 안일 때만 가운데 점을 쓴다.
# 그 점이 이 법정동의 행정동 폴리곤 안에 있어야 좌표를 붙인다(틀린 좌표·지번을 막는다).
_INSERT_BUILDINGS = """
WITH m AS (
  SELECT b.building_key, count(*) AS complexes, ST_Centroid(ST_Collect(a.geom)) AS pt,
         ST_MaxDistance(ST_Transform(ST_Collect(a.geom), 5186),
                        ST_Transform(ST_Collect(a.geom), 5186)) AS spread_m
  FROM s6a_building b
  JOIN apt_complex a ON a.status = 'ok' AND a.beop_cd10 = b.beop_cd10 AND a.san = b.san
   AND a.main_no = b.main_no AND a.sub_no = b.sub_no
  WHERE b.housing_type = '아파트'
  GROUP BY b.building_key
), j AS (
  SELECT b.*, d.dongs, m.complexes,
         CASE WHEN m.complexes = 1 OR m.spread_m <= %(multi_m)s THEN m.pt END AS pt
  FROM s6a_building b
  CROSS JOIN LATERAL (SELECT array_agg(bm.adm_cd10::text ORDER BY bm.adm_cd10) AS dongs
                      FROM adm_beop_map bm WHERE bm.beop_cd10 = b.beop_cd10) d
  LEFT JOIN m USING (building_key)
), k AS (
  -- 경계선 위 점은 두 행정동 폴리곤과 모두 만난다(ST_Intersects는 경계를 포함한다). 그때는
  -- 작은 행정동 코드(min)로 정한다. 결정적이지만 임의의 규칙이다(test_point_on_a_dong_border_…).
  SELECT j.*, (SELECT min(bm.adm_cd10)::text FROM adm_beop_map bm JOIN adm_dong ad USING (adm_cd10)
               WHERE bm.beop_cd10 = j.beop_cd10 AND ST_Intersects(ad.geom, j.pt)) AS pt_dong
  FROM j
)
INSERT INTO building (building_key, beop_cd10, san, main_no, sub_no, housing_type, display_name,
                      adm_cd10, adm_source, geom, match_method, match_confidence, match_miss)
SELECT building_key, beop_cd10, san, main_no, sub_no, housing_type, display_name,
  CASE WHEN cardinality(dongs) = 1 THEN dongs[1] ELSE pt_dong END,
  CASE WHEN cardinality(dongs) = 1 THEN 'beop_map_unique'
       WHEN pt_dong IS NOT NULL THEN 'point_in_polygon' ELSE 'shared_beop' END,
  CASE WHEN pt_dong IS NOT NULL THEN pt END,
  CASE WHEN pt_dong IS NULL THEN NULL
       WHEN complexes = 1 THEN 'oa15818_jibun' ELSE 'oa15818_jibun_multi' END,
  CASE WHEN pt_dong IS NULL THEN NULL WHEN complexes = 1 THEN 'high' ELSE 'medium' END,
  CASE WHEN housing_type <> '아파트' OR pt_dong IS NOT NULL THEN NULL
       WHEN complexes IS NULL THEN 'no_complex'
       WHEN pt IS NULL THEN 'ambiguous_jibun' ELSE 'point_outside_beop' END
FROM k
"""
_INSERT_DONGS = """
INSERT INTO building_dong (building_key, adm_cd10)
SELECT building_key, adm_cd10 FROM building
WHERE adm_cd10 IS NOT NULL AND housing_type = ANY(%(types)s)
UNION ALL
SELECT b.building_key, m.adm_cd10 FROM building b JOIN adm_beop_map m USING (beop_cd10)
WHERE b.adm_cd10 IS NULL AND b.housing_type = ANY(%(types)s)
"""
# rent_stats와 같은 분위수(percentile_cont). 건축연도는 가장 많이 적힌 값(같으면 이른 해).
# 전용면적 중앙값은 S6b 응답의 area_m2다.
_INSERT_STATS = """
INSERT INTO building_stats (building_key, area_band, rent_p25, rent_p50, rent_p75, deposit_p25,
                            deposit_p50, deposit_p75, n, latest_contract, build_year,
                            period_start, period_end, area_m2_p50)
SELECT building_key, area_band, r[1], r[2], r[3], d[1], d[2], d[3], n, latest, build_year,
       %(start)s, %(end)s, area
FROM (
  SELECT s.building_key, c.area_band, count(*) AS n, max(c.contract_date) AS latest,
         mode() WITHIN GROUP (ORDER BY c.build_year) AS build_year,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY c.area_m2) AS area,
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY c.rent_man) AS r,
         percentile_cont(ARRAY[0.25, 0.5, 0.75]) WITHIN GROUP (ORDER BY c.deposit_man) AS d
  FROM s6a_contract s JOIN rent_contract c USING (natural_key)
  GROUP BY s.building_key, c.area_band
  HAVING count(*) >= %(min_n)s  -- 1건의 "중앙값"은 보이지 않는다
) agg
"""
# 유형별 체크섬: 건물 열과 그 건물의 통계 행·후보 동. 열마다 quote_nullable(= coalesce(
# quote_literal(x), 'NULL'))이라 concat_ws처럼 NULL을 건너뛰어 다른 행이 같은 문자열이 되지 않는다.
# 날짜는 to_char로 써서 세션 DateStyle과 무관하다.
_CHECKSUMS = """
SELECT b.housing_type, count(*),
       md5(string_agg(concat_ws('|', quote_nullable(b.building_key), quote_nullable(b.display_name),
                                quote_nullable(b.adm_cd10), quote_nullable(b.adm_source),
                                quote_nullable(ST_AsText(b.geom)), quote_nullable(b.match_method),
                                quote_nullable(b.match_confidence), quote_nullable(b.match_miss),
                                quote_nullable(st.stats), quote_nullable(bd.dongs)),
                      ',' ORDER BY b.building_key))
FROM building b
LEFT JOIN LATERAL (
  SELECT string_agg(concat_ws('|', quote_nullable(s.area_band), quote_nullable(s.rent_p25),
                              quote_nullable(s.rent_p50), quote_nullable(s.rent_p75),
                              quote_nullable(s.deposit_p25), quote_nullable(s.deposit_p50),
                              quote_nullable(s.deposit_p75), quote_nullable(s.n),
                              quote_nullable(to_char(s.latest_contract, 'YYYY-MM-DD')),
                              quote_nullable(s.build_year),
                              quote_nullable(to_char(s.period_start, 'YYYY-MM-DD')),
                              quote_nullable(to_char(s.period_end, 'YYYY-MM-DD')),
                              quote_nullable(s.area_m2_p50)),
                    ';' ORDER BY s.area_band) AS stats
  FROM building_stats s WHERE s.building_key = b.building_key
) st ON true
LEFT JOIN LATERAL (
  SELECT string_agg(d.adm_cd10, ';' ORDER BY d.adm_cd10) AS dongs
  FROM building_dong d WHERE d.building_key = b.building_key
) bd ON true
WHERE b.housing_type = ANY(%s) GROUP BY b.housing_type
"""
_HIGH_WATER = "SELECT unit, greatest(row_count, max_row_count) FROM load_unit WHERE source = %s"
_APT_CHECKSUM = "SELECT checksum FROM load_unit WHERE source = 'seoul-apt' AND unit = 'all'"
# 아파트 건물 단위의 snapshot에 적힌 단지 체크섬(md5)이 지금 단지 목록과 다르면 건물 좌표가
# 낡았다. 체크섬 접미사가 없는 단위(이 기능 전에 적재했거나 단지 목록이 없었다)는 알 수 없음(NULL).
# 아파트 건물 단위가 없으면 행이 없다(낡을 건물이 없다).
_APARTMENTS_STALE = """
SELECT CASE WHEN b.snapshot ~ '; seoul-apt [0-9a-f]{32}$'
            THEN right(b.snapshot, 32) IS DISTINCT FROM a.checksum END
FROM load_unit b
LEFT JOIN load_unit a ON a.source = 'seoul-apt' AND a.unit = 'all'
WHERE b.source = 'building' AND b.unit = '아파트'
"""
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


def _stage(conn: psycopg.Connection, picked: dict[str, _Group], beop_names: dict[str, str]) -> None:
    conn.execute("DROP TABLE IF EXISTS pg_temp.s6a_building, pg_temp.s6a_contract")
    conn.execute(
        "CREATE TEMP TABLE s6a_building (building_key text, beop_cd10 char(10), san boolean,"
        " main_no integer, sub_no integer, housing_type text, display_name text) ON COMMIT DROP"
    )
    conn.execute(
        "CREATE TEMP TABLE s6a_contract (natural_key char(64), building_key text) ON COMMIT DROP"
    )
    keys = sorted(picked)
    groups = [picked[k] for k in keys]
    conn.execute(
        _STAGE_BUILDINGS,
        [
            keys,
            [g.beop_cd10 for g in groups],
            [g.jibun.san for g in groups],
            [g.jibun.main for g in groups],
            [g.jibun.sub for g in groups],
            [g.housing_type for g in groups],
            [
                display_name(g.names, beop_names[g.beop_cd10], g.jibun, g.housing_type)
                for g in groups
            ],
        ],
    )
    pairs = [(nk, k) for k in keys for nk in picked[k].contracts]
    conn.execute(_STAGE_CONTRACTS, [[p[0] for p in pairs], [p[1] for p in pairs]])
    # 임시 표는 autovacuum이 보지 않는다. 행 수를 모른 채 조인(단지·계약) 계획을 세우지 않게 한다.
    conn.execute("ANALYZE s6a_building, s6a_contract")


def _replace_types(
    conn: psycopg.Connection,
    picked: dict[str, _Group],
    beop_names: dict[str, str],
    candidates: dict[str, int],
    period: tuple[date, date],
    min_contracts: int,
    reset_high_water: bool,
    gis_archive: Path | None = None,
    apt_snapshot: Path | None = None,
    c_base_path: Path | None = None,
) -> UnitPlan:
    """유형마다 최고 후보 수와 비교해 교체한다. 트랜잭션 안에서 부른다.

    reset_high_water면 건물 유형의 적재 기록(load_unit)을 먼저 지워 이번 후보 수가 새 최고 기록이
    된다. 같은 트랜잭션이라 뒤에서 실패하면 기록도 되돌아간다.
    """
    if reset_high_water:
        logger.warning("%s: 유형별 최고 후보 수를 지우고 이번 값으로 다시 시작한다", SOURCE)
        conn.execute("DELETE FROM load_unit WHERE source = %s", (SOURCE,))
    plan = plan_unit_replacements(dict(conn.execute(_HIGH_WATER, (SOURCE,)).fetchall()), candidates)
    if plan.held:
        logger.error("후보 수가 최고 기록의 절반 밑이라 교체하지 않은 유형: %s", plan.held)
    replace = set(plan.replace)
    _stage(conn, {k: g for k, g in picked.items() if g.housing_type in replace}, beop_names)
    # 지우면 통계·후보 동·역 도보·점수도 함께 지워진다(ON DELETE CASCADE).
    conn.execute("DELETE FROM building WHERE housing_type = ANY(%s)", (plan.replace,))
    conn.execute(_INSERT_BUILDINGS, {"multi_m": MULTI_COMPLEX_MAX_M})

    gis_sha256 = None
    c_base_sha256 = None

    if gis_archive is not None and "아파트" in replace:
        gis_sha256 = apply_gis_coordinates(conn, gis_archive)

    if c_base_path is not None and "아파트" in replace:
        if apt_snapshot is None:
            raise ValueError("C 기본지번 매칭에는 OA 원본이 필요하다")

        c_base_sha256 = apply_base_coordinates(
            conn,
            apt_snapshot,
            c_base_path,
        )

    conn.execute(_INSERT_DONGS, {"types": plan.replace})
    conn.execute(_INSERT_STATS, {"start": period[0], "end": period[1], "min_n": min_contracts})
    # 아파트 좌표를 붙인 단지 목록(apartments 체크섬)을 남긴다. 단지만 바뀌고 건물 적재가
    # 실패·보류되면 보고서가 apartments_stale로 알린다.
    apt = conn.execute(_APT_CHECKSUM).fetchone()
    candidate_inputs = stage_digest(input_fingerprints(conn, CANDIDATE_INPUTS), CANDIDATE_INPUTS)
    for htype, count, checksum in conn.execute(_CHECKSUMS, (plan.replace,)).fetchall():
        snapshot = f"rent_stats {period[0]}~{period[1]}; candidate_inputs={candidate_inputs}"

        if htype == "아파트" and gis_sha256 is not None:
            snapshot += f"; gis-residential {gis_sha256}"

        if htype == "아파트" and c_base_sha256 is not None:
            snapshot += f"; c-base {c_base_sha256}"

        snapshot += f"; {APT_SOURCE} {apt[0] if apt else '-'}"

        conn.execute(
            _UPSERT_UNIT,
            (SOURCE, htype, count, count, checksum, snapshot),
        )

    return plan


def load_buildings(
    conn: psycopg.Connection,
    rent_raw: Path,
    *,
    min_contracts: int = MIN_CONTRACTS,
    max_drop_share: float = MAX_DROP_SHARE,
    reset_high_water: bool = False,
    gis_archive: Path | None = None,
    apt_snapshot: Path | None = None,
    c_base_path: Path | None = None,
) -> BuildingLoadResult:
    """rent_contract로 건물 후보·통계를 다시 만들고 아파트 좌표·행정동을 붙인다(한 트랜잭션).

    입력이 의심스러우면 롤백하고 BuildingLoadError를 낸다. 후보 수가 급감한 유형이 있으면
    나머지 유형을 커밋한 뒤 BuildingHeldError(LoadHeldError)를 낸다. 큰 실행(예: --min-contracts 1)
    뒤처럼 최고 기록을 의도적으로 낮출 때는 reset_high_water=True로 가드 없이 모든 유형을 교체한다.
    """
    if min_contracts < 1:
        raise ValueError(f"min_contracts는 1 이상이어야 한다: {min_contracts}")
    if not 0 <= max_drop_share <= 1:
        raise ValueError(f"max_drop_share는 0~1이어야 한다: {max_drop_share}")
    _require_idle(conn)
    with conn.transaction():
        # 월세 적재(S1b)가 rent_contract를 바꾸는 동안 읽지 않는다(같은 키로 기다린다). 그다음
        # 건물 잠금: 다른 건물 적재·점수 계산과 겹치지 않는다. 순서는 늘 월세 → 건물이다.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (RENT_SOURCE,))
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (SOURCE,))
        # 후보 SELECT와 지문 COPY 사이에 주소·계약·통계 원천이 교체되지 않게 한다.
        conn.execute(
            "LOCK TABLE adm_dong, adm_beop_map, rent_contract, rent_stats, apt_complex "
            "IN SHARE MODE"
        )
        start, end = fetch_one(conn, "SELECT min(period_start), max(period_end) FROM rent_stats")
        if start is None:
            raise BuildingLoadError(
                "no_rent_stats", "rent_stats가 비어 통계 기간을 모른다. 월세(S1b)를 먼저 적재한다"
            )
        total, groups, excluded, beop_names = _group_contracts(conn, rent_raw, start, end)
        dropped = sum(excluded.values())
        if total and dropped / total > max_drop_share:
            raise BuildingLoadError(
                "jibun_share",
                f"건물 키를 만들지 못한 계약 {dropped}/{total}이 한도 {max_drop_share:.0%}를"
                f" 넘는다 — {dict(excluded)}",
            )
        enough = {k: g for k, g in groups.items() if len(g.contracts) >= min_contracts}
        # building_stats는 면적 구간마다 min_contracts건 이상만 둔다. 통계 행이 하나도 남지 않는
        # 건물(예: 1·1·1건)은 가격을 낼 수 없으니 후보로 두지 않고 따로 센다.
        picked = {k: g for k, g in enough.items() if max(g.bands.values()) >= min_contracts}
        candidates = {t: sum(g.housing_type == t for g in picked.values()) for t in TYPES}
        empty = [t for t, n in candidates.items() if n == 0]
        if empty:  # 서울 전체에 후보가 없는 유형은 없다. 빈 단위를 성공처럼 쓰지 않는다
            raise BuildingLoadError("empty_type", f"후보가 0개인 유형: {', '.join(empty)}")
        plan = _replace_types(
            conn,
            picked,
            beop_names,
            candidates,
            (start, end),
            min_contracts,
            reset_high_water,
            gis_archive=gis_archive,
            apt_snapshot=apt_snapshot,
            c_base_path=c_base_path,
        )
    result = BuildingLoadResult(
        period_start=start,
        period_end=end,
        contracts=total,
        excluded=dict(excluded),
        candidates=candidates,
        below_threshold={
            t: sum(g.housing_type == t for k, g in groups.items() if k not in enough) for t in TYPES
        },
        no_band_stats={
            t: sum(g.housing_type == t for k, g in enough.items() if k not in picked) for t in TYPES
        },
        replaced=plan.replace,
        held=plan.held,
    )
    logger.info("buildings loaded: %s", result)
    if plan.held:
        raise BuildingHeldError(result)
    return result


# ── 역 도보·점수(좌표가 있는 건물만) ──────────────────────────


@dataclass(frozen=True)
class PointsResult:
    buildings: int
    chunks: int


def station_points(graph: Graph) -> list[StationPoint]:
    """S2 그래프 역 → S3 점수 입력(역-노선 한 행씩)."""
    return [
        StationPoint(s.id, line, s.lng, s.lat) for s in graph.stations.values() for line in s.lines
    ]


def _transit_json(t: TransitInputs) -> dict[str, Any]:
    """walk_min은 직선거리 × 우회계수로 낸 추정 도보 분이다(실제 보행 경로가 아니다)."""
    walk = None if t.nearest_station_m is None else walk_minutes(t.nearest_station_m)
    return {
        "nearest_station_m": t.nearest_station_m,
        "walk_min": walk,
        "stations_800": t.stations_800,
        "lines_800": t.lines_800,
        "bus_300": t.bus_300,
    }


def _store_points(
    conn: psycopg.Connection,
    reader: psycopg.Connection,
    chunk: Sequence[tuple[str, float, float]],
    graph: Graph,
    graph_sha256: str,
    active: set[str],
    version: str,
) -> None:
    walks = dong_station_walk({k: (lat, lon) for k, lon, lat in chunk}, graph.stations.values())
    scores = score_points(reader, chunk, station_points(graph))
    keys = [k for k, _, _ in chunk]
    # 묶음 단위로 바꾼다. 실패한 묶음 뒤의 건물은 예전 값(graph_sha256·inputs_version)을 유지한다.
    # 역 도보와 점수를 같은 트랜잭션에서 쓰므로 그래프 버전은 building_score.graph_sha256 하나다.
    conn.execute("DELETE FROM building_station_walk WHERE building_key = ANY(%s)", (keys,))
    conn.execute("DELETE FROM building_score WHERE building_key = ANY(%s)", (keys,))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO building_station_walk (building_key, rank, station_id, walk_min,"
            " straight_km) VALUES (%s, %s, %s, %s, %s)",
            [
                (key, rank, sid, minutes,
                 haversine_km(w.lat, w.lng, graph.stations[sid].lat, graph.stations[sid].lng))
                for key, w in walks.items()
                for rank, (sid, minutes) in enumerate(w.stations, 1)
            ],
        )  # fmt: skip
        cur.executemany(
            "INSERT INTO building_score (building_key, amenity_score, transit_score,"
            " amenity_counts, transit_inputs, inputs_version, graph_sha256)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    key,
                    s.amenity_score,
                    s.transit_score,
                    json.dumps(
                        {c: s.counts.get(c, 0) if c in active else None for c in CATEGORIES}
                    ),
                    json.dumps(_transit_json(s.transit)),
                    version,
                    graph_sha256,
                )
                for key, s in scores.items()
            ],
        )


def _check_chunk_size(chunk_size: int) -> None:
    if not 1 <= chunk_size <= MAX_POINT_CHUNK:
        raise ValueError(f"chunk_size는 1~{MAX_POINT_CHUNK}이어야 한다: {chunk_size}")


def compute_building_points(
    conn: psycopg.Connection,
    graph: Graph,
    graph_sha256: str,
    *,
    chunk_size: int = MAX_POINT_CHUNK,
) -> PointsResult:
    """좌표가 있는 건물의 역 도보·점수를 모두 다시 계산한다. 묶음마다 한 트랜잭션이다.

    building_station_walk.walk_min은 S2 dong_station_walk와 같은 추정값이다: 직선거리 ×
    우회계수(commute.params.DETOUR_FACTOR) ÷ 보행속도(WALK_SPEED_KMH). 실제 보행 경로가 아니다.

    건물 잠금(세션)을 쥐고 돌아 건물 적재·다른 점수 계산과 겹치지 않는다. 쥐지 못하면 RuntimeError.
    입력(그래프 역, dong_score)이 없으면 아무것도 바꾸기 전에 ValueError다. 묶음마다 그 건물의
    값만 지우고 넣으므로 실행 중에도 S6b가 빈 점수를 보지 않고, 중간에 실패하면 남은 건물은
    예전 값(inputs_version으로 구분)을 유지한다.
    """
    _check_chunk_size(chunk_size)
    if not graph.stations:
        raise ValueError("그래프에 역이 없다")
    _require_idle(conn)
    with conn.transaction():
        (locked,) = fetch_one(conn, "SELECT pg_try_advisory_lock(hashtext(%s))", (SOURCE,))
    if not locked:
        raise RuntimeError("다른 건물 적재나 점수 계산이 돌고 있다. 끝난 뒤 다시 실행한다")
    try:
        # 원래 연결은 세션 잠금과 묶음별 쓰기 커밋을 유지한다. 읽기 연결 하나가
        # 모든 묶음의 원천·건물 좌표와 지문에 같은 MVCC 스냅샷을 제공한다.
        with psycopg.connect(conn.info.dsn, password=conn.info.password) as reader:
            reader.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            result = _compute_points(conn, reader, graph, graph_sha256, chunk_size)
    finally:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (SOURCE,))
    logger.info("building points: %s", result)
    return result


def _compute_points(
    conn: psycopg.Connection,
    reader: psycopg.Connection,
    graph: Graph,
    graph_sha256: str,
    chunk_size: int,
) -> PointsResult:
    stored = reader.execute("SELECT amenity_counts, inputs_version FROM dong_score").fetchall()
    if not stored:
        raise ValueError("dong_score가 비어 있다. compute_dong_scores를 먼저 실행한다")
    points = reader.execute(
        "SELECT building_key, ST_X(geom), ST_Y(geom) FROM building WHERE geom IS NOT NULL"
        " ORDER BY building_key"
    ).fetchall()
    point_inputs = stage_digest(input_fingerprints(reader, POINT_INPUTS), POINT_INPUTS)
    # dong_score처럼 서울 전체에 자료가 없는 카테고리는 개수를 null로 둔다(0은 "주변에 없음").
    active = {c for c in CATEGORIES if any(row[0].get(c) is not None for row in stored)}
    dong_version = ",".join(sorted({row[1] for row in stored}))
    version = f"graph={graph_sha256};dong_score={dong_version};point_inputs_v2={point_inputs}"
    chunks = 0
    for chunk in itertools.batched(points, chunk_size):
        with conn.transaction():
            _store_points(conn, reader, chunk, graph, graph_sha256, active, version)
        chunks += 1
    with conn.transaction():  # 좌표를 잃은 건물의 값(건물을 지우면 CASCADE로 이미 지워진다)
        for table in ("building_station_walk", "building_score"):
            conn.execute(
                f"DELETE FROM {table} t USING building b"  # noqa: S608 - 고정 테이블 이름
                " WHERE b.building_key = t.building_key AND b.geom IS NULL"
            )
    return PointsResult(len(points), chunks)


# ── 보고 ────────────────────────────────────────────────────


@dataclass(frozen=True)
class BuildingReport:
    period: tuple[date, date] | None
    candidates: dict[str, int]  # 유형 → 후보 수(plan S6a 수락 기준 4)
    with_geom: dict[str, int]
    apartment_match_rate: float | None  # 좌표를 붙인 아파트 / 전체 아파트 후보
    apartment_match_methods: dict[str, int]  # 좌표 매칭 방법 → 수
    apartment_misses: dict[str, int]  # 사유 → 수
    apartment_miss_list: list[tuple[str, str, str]]  # (건물 키, 표시 이름, 사유)
    adm_source: dict[str, int]
    complex_status: dict[str, int]  # OA-15818 단지 상태 → 수(no_jibun은 건너뛴 단지)
    points_missing: int  # 좌표가 있는데 역 도보나 점수가 없는 건물
    # 단지 목록이 아파트 건물 적재 뒤에 바뀌었다(건물 적재가 실패·보류). 다시 load를 돌린다.
    # None: 아파트 건물 단위에 단지 체크섬이 없어(이 기능 전 적재) 알 수 없다
    apartments_stale: bool | None


def _counts(conn: psycopg.Connection, query: LiteralString) -> dict[str, int]:
    return dict(conn.execute(query).fetchall())


def _apartments_stale(conn: psycopg.Connection) -> bool | None:
    row = conn.execute(_APARTMENTS_STALE).fetchone()
    return False if row is None else row[0]


def building_report(conn: psycopg.Connection) -> BuildingReport:
    start, end = fetch_one(conn, "SELECT min(period_start), max(period_end) FROM building_stats")
    by_type = _counts(conn, "SELECT housing_type, count(*) FROM building GROUP BY 1")
    geo = _counts(
        conn, "SELECT housing_type, count(*) FROM building WHERE geom IS NOT NULL GROUP BY 1"
    )
    apartments = by_type.get("아파트", 0)
    (missing,) = fetch_one(
        conn,
        "SELECT count(*) FROM building b WHERE b.geom IS NOT NULL AND (NOT EXISTS"
        " (SELECT 1 FROM building_score s WHERE s.building_key = b.building_key) OR NOT EXISTS"
        " (SELECT 1 FROM building_station_walk w WHERE w.building_key = b.building_key))",
    )
    misses = conn.execute(
        "SELECT building_key, display_name, match_miss FROM building WHERE match_miss IS NOT NULL"
        " ORDER BY building_key"
    ).fetchall()
    return BuildingReport(
        period=None if start is None else (start, end),
        candidates={t: by_type.get(t, 0) for t in TYPES},
        with_geom={t: geo.get(t, 0) for t in TYPES},
        apartment_match_rate=geo.get("아파트", 0) / apartments if apartments else None,
        apartment_match_methods=_counts(
            conn,
            "SELECT match_method, count(*) FROM building"
            " WHERE housing_type = '아파트' AND geom IS NOT NULL"
            " GROUP BY match_method",
        ),
        apartment_misses=dict(Counter(m[2] for m in misses)),
        apartment_miss_list=[(m[0], m[1], m[2]) for m in misses],
        adm_source=_counts(conn, "SELECT adm_source, count(*) FROM building GROUP BY 1"),
        complex_status=_counts(conn, "SELECT status, count(*) FROM apt_complex GROUP BY 1"),
        points_missing=missing,
        apartments_stale=_apartments_stale(conn),
    )


# ── CLI ─────────────────────────────────────────────────────


def run_load(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    """그래프·dong_score 확인 → 단지 → 건물 → 역 도보·점수 → 보고 출력(JSON).

    건물을 다시 쓰면 CASCADE로 역 도보·점수가 지워지므로, 점수 단계가 못 돌 입력(묶음 크기,
    그래프 파일, adm_dong 모든 동의 dong_score)은 아무것도 쓰기 전에 확인한다.
    보류(LoadHeldError)가 있어도 다음 단계를 마저 하고(다시 쓴 아파트의 점수가 비지 않게) 끝에
    실패로 올린다. 다른 오류는 바로 멈춘다. 아파트 좌표 매칭률은 보고만 하며,
    단지 목록이 낡았거나 점수가 빠진 건물이 있으면 SystemExit(종료 코드 1)다.
    """
    _check_chunk_size(args.chunk_size)
    graph_bytes = args.graph.read_bytes()
    graph = parse_graph(json.loads(graph_bytes.decode("utf-8")))
    graph_sha256 = hashlib.sha256(graph_bytes).hexdigest()
    if not graph.stations:
        raise ValueError(f"그래프에 역이 없다: {args.graph}")
    _require_idle(conn)
    with conn.transaction():
        # 빈 점 목록으로 S3 score_points의 입력 검사만 돌린다(dong_score가 adm_dong 모든 동과
        # 맞는지). 규칙을 한 곳에 두려고 같은 함수를 부른다.
        score_points(conn, [], station_points(graph))
    held: list[LoadHeldError] = []
    # 단지를 바꾼 뒤 건물 적재가 실패하면 건물 좌표가 낡는다. 다음 load가 고칠 때까지 report의
    # apartments_stale이 True이고, load는 그 상태로 끝나면 실패한다.
    try:
        load_apartments(conn, args.apt, max_bad_share=args.max_bad_share, buildings_follow=True)
    except LoadHeldError as e:  # 직전 단지 목록으로 계속한다
        if args.c_base_path is not None:
            raise
        held.append(e)
    try:
        result = load_buildings(
            conn,
            args.rent_raw,
            min_contracts=args.min_contracts,
            max_drop_share=args.max_drop_share,
            reset_high_water=args.reset_high_water,
            gis_archive=args.gis_archive,
            apt_snapshot=args.apt,
            c_base_path=args.c_base_path,
        )
    except BuildingHeldError as e:  # 보류 유형은 직전 그대로, 나머지는 커밋됐다
        held.append(e)
        result = e.result
    compute_building_points(conn, graph, graph_sha256, chunk_size=args.chunk_size)
    with conn.transaction():
        report = building_report(conn)
    out = {"load": asdict(result), "report": asdict(report)}
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    if held:
        raise LoadHeldError("; ".join(str(e) for e in held))
    problems = []
    if report.apartments_stale:
        problems.append("단지 목록이 아파트 건물보다 새롭다(apartments_stale). load를 다시 돌린다")
    if report.points_missing:
        problems.append(f"좌표는 있는데 점수가 빠진 건물 points_missing={report.points_missing}")
    if problems:
        raise SystemExit("; ".join(problems))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.data.buildings")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_load = sub.add_parser("load")
    p_load.add_argument("--apt", type=Path, required=True, help="OA-15818 스냅샷 폴더")
    p_load.add_argument(
        "--gis-archive",
        type=Path,
        help="GIS건물통합정보 ZIP(공동주택 추가 좌표 원천)",
    )
    p_load.add_argument(
        "--c-base-path",
        type=Path,
        help="행정안전부 건물DB 기본지번(build_seoul.txt)",
    )
    p_load.add_argument("--rent-raw", type=Path, required=True, help="raw/seoul-rent/가 있는 폴더")
    p_load.add_argument("--graph", type=Path)
    p_load.add_argument("--min-contracts", type=int, default=MIN_CONTRACTS)
    p_load.add_argument("--max-drop-share", type=float, default=MAX_DROP_SHARE)
    p_load.add_argument("--max-bad-share", type=float, default=MAX_BAD_SHARE)
    p_load.add_argument("--chunk-size", type=int, default=MAX_POINT_CHUNK)
    p_load.add_argument(
        "--allow-low-match",
        action="store_true",
        help="이전 실행 명령과의 호환성을 위한 옵션(현재는 매칭률 하한 없음)",
    )
    p_load.add_argument(
        "--reset-high-water",
        action="store_true",
        help="건물 유형별 최고 후보 수를 지우고 이번 값으로 다시 시작한다"
        "(큰 실행 뒤 보류가 이어질 때)",
    )
    sub.add_parser("report")
    args = parser.parse_args(argv)
    if args.cmd == "load" and args.graph is None:
        args.graph, _ = commute_paths()
    # 보류·오류는 잡지 않아 `python -m`이 종료 코드 1로 끝난다(rent.py와 같다).
    with psycopg.connect(database_url()) as conn:
        if args.cmd == "report":
            report = asdict(building_report(conn))
            print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        else:
            run_load(conn, args)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
