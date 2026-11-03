"""서울시 공동주택 아파트 정보(OA-15818, 서비스 OpenAptInfo) 해석·적재 (S6a, D1-E).

공공누리 1유형이라 좌표를 저장해도 된다(D1 결정). 아파트 건물 후보에 좌표를 붙이는 데만 쓴다.
세대수(TNOHSH)는 D3 결정(MVP에서 생략)에 따라 저장하지 않는다.

필드 이름은 2026-10-19 샘플 API(/sample/json/OpenAptInfo/1/5/, list_total_count 2894)로
확인했다. 샘플 5행 모두 APT_STDG_ADDR(법정동 주소)가 비었고, 지번은 DADDR에 857·20-2·
"서울시 노원구 월계2동 940번지" 꼴로 있거나 단지 이름만 있었다(→ no_jibun).
"""

import json
import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from sari.data.adm_dong import LoadHeldError
from sari.data.guard import plan_unit_replacements
from sari.data.jibun import Jibun, find_jibun
from sari.data.snapshot import read_snapshot
from sari.db.rows import fetch_one

logger = logging.getLogger(__name__)

API_KEY = "OpenAptInfo"
SOURCE = "seoul-apt"
UNIT = "all"  # 목록 전체가 한 적재 단위다
# 좌표를 못 읽었거나 서울 밖(bad_coord), 법정동 이름을 못 찾은(unknown_dong) 단지가 이 비율을
# 넘으면 응답 형식이나 매핑표가 바뀐 것으로 보고 쓰지 않는다. no_jibun·inactive는 자료의 한계라
# 세기만 한다(지번을 지어내지 않는다).
MAX_BAD_SHARE = 0.05
F_CODE, F_NAME = "APT_CD", "APT_NM"
F_STDG_ADDR = "APT_STDG_ADDR"  # 법정동 주소(샘플에서는 비어 있었다)
F_SGG, F_EMD = "SGG_ADDR", "EMD_ADDR"  # 자치구 이름, 법정동 이름
F_DETAIL = "DADDR"  # 상세주소: 지번 또는 단지 이름
F_LON, F_LAT = "XCRD", "YCRD"  # WGS84 경도·위도(문자열)
F_IN_USE = "USE_YN"
# 읽는 필드는 모두 키로 있어야 한다. 키가 없으면 빈 값이 아니라 필드 이름이 바뀐 것이다.
REQUIRED_FIELDS = (F_CODE, F_NAME, F_STDG_ADDR, F_SGG, F_EMD, F_DETAIL, F_LON, F_LAT, F_IN_USE)


@dataclass(frozen=True)
class Complex:
    apt_cd: str
    name: str
    sgg: str
    emd: str
    address: str  # 지번을 찾은 원문(APT_STDG_ADDR, 거기 없으면 DADDR)
    jibun: Jibun | None
    lon: float | None
    lat: float | None
    # ok | inactive | bad_coord | no_jibun. 법정동 이름(unknown_dong)과 서울 경계는 적재 때 본다.
    status: str


def _text(raw: Mapping[str, object], key: str) -> str:
    value = raw.get(key)
    return "" if value is None else str(value).strip()


def _coord(raw: Mapping[str, object], key: str) -> float | None:
    try:
        value = float(_text(raw, key))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse_complex(raw: Mapping[str, object]) -> Complex:
    """원본 한 행 → Complex. 읽는 필드의 키가 없으면 ValueError."""
    missing = [k for k in REQUIRED_FIELDS if k not in raw]
    if missing:
        raise ValueError(f"응답에 필드가 없다: {missing}")
    address = _text(raw, F_STDG_ADDR)
    jibun = find_jibun(address)
    if jibun is None:
        address = _text(raw, F_DETAIL)
        jibun = find_jibun(address)
    lon, lat = _coord(raw, F_LON), _coord(raw, F_LAT)
    if lon is None or lat is None:
        lon = lat = None
    if _text(raw, F_IN_USE) != "Y":
        status = "inactive"
    elif lon is None:
        status = "bad_coord"
    elif jibun is None:
        status = "no_jibun"
    else:
        status = "ok"
    return Complex(
        apt_cd=_text(raw, F_CODE),
        name=_text(raw, F_NAME),
        sgg=_text(raw, F_SGG),
        emd=_text(raw, F_EMD),
        address=address,
        jibun=jibun,
        lon=lon,
        lat=lat,
        status=status,
    )


class AptLoadError(ValueError):
    """스냅샷이나 해석 결과를 믿을 수 없어 아무것도 쓰지 않았다.

    code: total_mismatch | bad_share | empty | stale_buildings
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code


@dataclass(frozen=True)
class AptLoadResult:
    rows: int
    statuses: dict[str, int]  # 상태 → 단지 수(no_jibun = 지번이 적혀 있지 않아 건너뜀)
    duplicates: int  # 같은 APT_CD가 다시 나와 버린 행
    checksum: str


def read_apt_pages(files: Mapping[str, bytes]) -> list[dict[str, Any]]:
    """페이지마다 정상 응답인지, 행 수의 합이 list_total_count와 같은지 확인한다."""
    rows: list[dict[str, Any]] = []
    totals: set[int] = set()
    for name in sorted(files):
        body = json.loads(files[name])
        payload = body.get(API_KEY, body)
        code = (payload.get("RESULT") or {}).get("CODE")
        if code != "INFO-000":
            raise ValueError(f"{name}: API 오류 응답 {code}")
        if "list_total_count" not in payload:
            raise AptLoadError("total_mismatch", f"{name}: list_total_count가 없다")
        totals.add(int(payload["list_total_count"]))
        rows.extend(payload.get("row") or [])
    if totals != {len(rows)}:
        raise AptLoadError(
            "total_mismatch",
            f"받은 행 {len(rows)}건이 list_total_count {sorted(totals)}와 다르다."
            " 빠진 페이지가 있거나 수집 중 자료가 바뀌었으니 다시 수집한다.",
        )
    return rows


_STAGE = """
INSERT INTO s6a_apt (apt_cd, name, sgg_name, emd_name, address, san, main_no, sub_no, geom, status)
SELECT c, n, g, e, a, s, m, b,
       CASE WHEN x IS NOT NULL THEN ST_SetSRID(ST_MakePoint(x, y), 4326) END, st
FROM unnest(%s::text[], %s::text[], %s::text[], %s::text[], %s::text[], %s::bool[],
            %s::int[], %s::int[], %s::float8[], %s::float8[], %s::text[])
     AS r(c, n, g, e, a, s, m, b, x, y, st)
"""
# (구 이름, 법정동 이름) → 법정동코드. 한 이름에 코드가 둘 이상이면 고르지 않는다(unknown_dong).
_BEOP_BY_NAME = """
UPDATE s6a_apt a SET beop_cd10 = n.beop_cd10
FROM (SELECT d.gu_name, m.beop_name, min(m.beop_cd10) AS beop_cd10
      FROM adm_beop_map m JOIN adm_dong d USING (adm_cd10)
      GROUP BY d.gu_name, m.beop_name HAVING count(DISTINCT m.beop_cd10) = 1) n
WHERE n.gu_name = a.sgg_name AND n.beop_name = a.emd_name
"""
# 서울 경계 = 행정동 폴리곤의 합(amenity와 같다). 밖이면 좌표를 버린다.
_OUTSIDE = """
UPDATE s6a_apt a SET status = 'bad_coord', geom = NULL
WHERE a.status IN ('ok', 'no_jibun') AND a.geom IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM adm_dong d WHERE ST_Intersects(d.geom, a.geom))
"""
_HIGH_WATER = (
    "SELECT greatest(row_count, max_row_count) FROM load_unit WHERE source = %s AND unit = %s"
)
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
# 열마다 quote_nullable(= coalesce(quote_literal(x), 'NULL')): concat_ws처럼 NULL을 건너뛰지 않아
# (본번 5, 부번 NULL)과 (NULL, 5)가 다르고, 값 안의 구분자도 따옴표 안에 갇힌다. 모든 열을 넣는다.
_CHECKSUM = """
SELECT md5(string_agg(concat_ws('|', quote_nullable(apt_cd), quote_nullable(name),
                                 quote_nullable(sgg_name), quote_nullable(emd_name),
                                 quote_nullable(address), quote_nullable(beop_cd10),
                                 quote_nullable(san), quote_nullable(main_no),
                                 quote_nullable(sub_no), quote_nullable(ST_AsText(geom)),
                                 quote_nullable(status)), ',' ORDER BY apt_cd))
FROM apt_complex
"""
# 아파트 건물 후보가 좌표를 받은 뒤 단지만 바꾸면 building.geom이 예전 단지 기준으로 남는다.
_HAS_APT_BUILDINGS = "SELECT EXISTS (SELECT 1 FROM building WHERE housing_type = '아파트')"


def _stage(conn: psycopg.Connection, complexes: list[Complex]) -> None:
    conn.execute("DROP TABLE IF EXISTS pg_temp.s6a_apt")
    conn.execute("CREATE TEMP TABLE s6a_apt (LIKE apt_complex) ON COMMIT DROP")
    lots = [c.jibun for c in complexes]
    conn.execute(
        _STAGE,
        [
            [c.apt_cd for c in complexes],
            [c.name for c in complexes],
            [c.sgg for c in complexes],
            [c.emd for c in complexes],
            [c.address for c in complexes],
            [j.san if j else None for j in lots],
            [j.main if j else None for j in lots],
            [j.sub if j else None for j in lots],
            [c.lon for c in complexes],
            [c.lat for c in complexes],
            [c.status for c in complexes],
        ],
    )
    conn.execute(_BEOP_BY_NAME)
    conn.execute(_OUTSIDE)
    conn.execute(
        "UPDATE s6a_apt SET status = 'unknown_dong' WHERE status = 'ok' AND beop_cd10 IS NULL"
    )
    # 임시 표는 autovacuum이 보지 않는다. 행 수를 모르는 채로 조인 계획을 세우지 않게 한다.
    conn.execute("ANALYZE s6a_apt")


def load_apartments(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    *,
    max_bad_share: float = MAX_BAD_SHARE,
    buildings_follow: bool = False,
) -> AptLoadResult:
    """OA-15818 스냅샷으로 apt_complex를 통째로 바꾼다(한 트랜잭션, 멱등).

    좌표·법정동을 못 찾은 단지가 한도를 넘으면 AptLoadError(bad_share), 단지 수가 최고 기록의
    절반 밑이면 LoadHeldError를 내고 아무것도 바꾸지 않는다.

    building에 아파트 후보가 이미 있으면 단지만 바꿀 때 building.geom이 예전 단지 기준으로 남는다.
    그래서 buildings_follow=True(건물 재적재가 바로 뒤따른다, `buildings load`가 그렇게 부른다)가
    아니면 AptLoadError(stale_buildings)로 아무것도 바꾸지 않는다.
    """
    if not 0 <= max_bad_share <= 1:
        raise ValueError(f"max_bad_share는 0~1이어야 한다: {max_bad_share}")
    manifest, files = read_snapshot(snapshot_dir)
    if manifest["source"] != SOURCE:
        raise ValueError(f"스냅샷 출처 {manifest['source']!r}가 {SOURCE!r}가 아니다")
    raws = read_apt_pages(files)
    if len(raws) != manifest["row_count"]:
        raise ValueError(
            f"원본 행 수 {len(raws)}가 manifest 행 수 {manifest['row_count']}와 다르다"
        )
    if not raws:
        raise AptLoadError("empty", "단지가 하나도 없다")
    complexes: dict[str, Complex] = {}
    for raw in raws:
        c = parse_complex(raw)
        complexes.setdefault(c.apt_cd, c)  # 같은 단지 코드가 다시 나오면 첫 행만 쓴다
    duplicates = len(raws) - len(complexes)

    snapshot = "/".join(snapshot_dir.resolve().parts[-3:])
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (SOURCE,))
        # 건물 적재(sari.data.buildings, 같은 키 'building')와 겹치지 않게 검사 전에 기다린다.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('building'))")
        if not buildings_follow and fetch_one(conn, _HAS_APT_BUILDINGS)[0]:
            raise AptLoadError(
                "stale_buildings",
                "아파트 건물 후보가 있어 단지만 바꾸면 건물 좌표가 낡는다."
                " `python -m sari.data.buildings load`(단지 → 건물 → 점수)로 적재한다",
            )
        _stage(conn, list(complexes.values()))
        statuses = dict(conn.execute("SELECT status, count(*) FROM s6a_apt GROUP BY 1").fetchall())
        bad = statuses.get("bad_coord", 0) + statuses.get("unknown_dong", 0)
        if bad / len(complexes) > max_bad_share:
            raise AptLoadError(
                "bad_share",
                f"좌표·법정동을 못 찾은 단지 {bad}/{len(complexes)}가 한도"
                f" {max_bad_share:.0%}를 넘어 아무것도 쓰지 않았다 — {statuses}",
            )
        high = conn.execute(_HIGH_WATER, (SOURCE, UNIT)).fetchone()
        before = (high[0] or 0) if high else 0
        if plan_unit_replacements({UNIT: before}, {UNIT: len(complexes)}).held:
            raise LoadHeldError(f"{SOURCE}: 단지 수 {before} → {len(complexes)}, 교체하지 않았다")
        conn.execute("DELETE FROM apt_complex")
        conn.execute("INSERT INTO apt_complex SELECT * FROM s6a_apt")
        (checksum,) = fetch_one(conn, _CHECKSUM)
        conn.execute(
            _UPSERT_UNIT, (SOURCE, UNIT, len(complexes), len(complexes), checksum, snapshot)
        )
    result = AptLoadResult(len(complexes), statuses, duplicates, checksum)
    logger.info("apt_complex loaded: %s", result)
    return result
