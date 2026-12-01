"""S10a CCTV·안전비상벨 원본 검증 및 적재."""

import csv
import hashlib
import io
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import median
from typing import Any

import psycopg

from sari.data.adm_dong import LoadHeldError
from sari.data.guard import plan_unit_replacements
from sari.data.snapshot import read_snapshot
from sari.safety_scores import (
    compute_dong_safety_scores,
    insufficient_districts,
)

CCTV_SOURCE = "safety-cctv"
BELL_SOURCE = "safety-bell"
RELEASE_SOURCE = "safety-release"

REFERENCE_FILES = {
    CCTV_SOURCE: "cctv.csv",
    BELL_SOURCE: "bell.csv",
}

_REFERENCE_COMMON = {
    "개방자치단체코드": "OPN_ATMY_GRP_CD",
    "관리번호": "MNG_NO",
    "관리기관명": "MNG_INST_NM",
    "소재지도로명주소": "LCTN_ROAD_NM_ADDR",
    "소재지지번주소": "LCTN_LOTNO_ADDR",
    "관리기관전화번호": "MNG_INST_TELNO",
    "WGS84위도": "WGS84_LAT",
    "WGS84경도": "WGS84_LOT",
    "데이터기준일자": "DAT_CRTR_YMD",
    "데이터갱신구분": "DAT_UPDT_SE",
    "데이터갱신시점": "DAT_UPDT_PNT",
    "최종수정시점": "LAST_MDFCN_PNT",
}

REFERENCE_FIELDS = {
    CCTV_SOURCE: {
        **_REFERENCE_COMMON,
        "설치목적구분": "INSTL_PRPS_SE_NM",
        "카메라대수": "CAM_CNTOM",
        "카메라화소수": "CAM_PIXEL_CNT",
        "촬영방면정보": "SHT_ANGLE_INFO",
        "보관일수": "KPNG_DAY_CNT",
        "설치연월": "INSTL_YM",
    },
    BELL_SOURCE: {
        **_REFERENCE_COMMON,
        "안전비상벨관리번호": "SFTY_EMRGNCBLL_MNG_NO",
        "설치목적": "INSTL_PRPS",
        "설치장소유형": "INSTL_PLC_TYPE",
        "설치위치": "INSTL_PSTN",
        "연계방식": "LINK_MTH",
        "경찰연계유무": "POLC_LINK_EN",
        "경비업체연계유무": "SECCO_LINK_EN",
        "관리사무소연계유무": "MNGOFC_LINK_EN",
        "부가기능": "EXTRA_FWK",
        "안전비상벨설치연도": "SFTY_EMRGNCBLL_INSTL_YR",
        "최종점검일자": "LAST_CHCK_YMD",
        "최종점검결과구분": "LAST_CHCK_RSLT_SE",
    },
}

_REFERENCE_NUMERIC = frozenset(
    {
        "WGS84_LAT",
        "WGS84_LOT",
        "CAM_CNTOM",
        "CAM_PIXEL_CNT",
        "KPNG_DAY_CNT",
    }
)

SOURCES = (CCTV_SOURCE, BELL_SOURCE)

DISTRICT_CODES = frozenset(str(n * 10000) for n in range(300, 325))

PAGE_SIZE = 100

_PAGE_NAME = re.compile(r"(\d{7})_(\d+)\.json")

RawRow = dict[str, Any]

GANGDONG_SOURCE_CODE = "3240000"
GANGDONG_GU_CODE = "11740"

GANGDONG_LOCALITIES = frozenset(
    {
        "강일동",
        "상일동",
        "상일1동",
        "상일2동",
        "명일동",
        "명일1동",
        "명일2동",
        "고덕동",
        "고덕1동",
        "고덕2동",
        "암사동",
        "암사1동",
        "암사2동",
        "암사3동",
        "천호동",
        "천호1동",
        "천호2동",
        "천호3동",
        "성내동",
        "성내1동",
        "성내2동",
        "성내3동",
        "길동",
        "둔촌동",
        "둔촌1동",
        "둔촌2동",
    }
)


def parse_page(
    raw: bytes,
    code: str,
    page: int,
) -> tuple[int, list[RawRow]]:
    """원본 응답의 성공 여부·페이지·행 수·수집 범위를 검증한다."""

    response = json.loads(raw)["response"]
    result = str(response["header"]["resultCode"])

    if result not in ("0", "00"):
        raise ValueError(f"API resultCode={result}")

    body = response["body"]
    total = int(body["totalCount"])

    if total < 0 or page < 1:
        raise ValueError("잘못된 페이지 또는 전체 행 수")

    if int(body["pageNo"]) != page:
        raise ValueError(f"페이지 불일치: {code}/{page}")

    items = body.get("items") or {}
    rows = items.get("item") or []

    if isinstance(rows, dict):
        rows = [rows]

    expected = max(0, min(PAGE_SIZE, total - (page - 1) * PAGE_SIZE))

    if len(rows) != expected:
        raise ValueError(f"페이지 행 수 불일치: {code}/{page}")

    if any(str(row.get("OPN_ATMY_GRP_CD")) != code for row in rows):
        raise ValueError(f"수집 범위 불일치: {code}/{page}")

    return total, rows


def validate_pages(
    files: dict[str, bytes],
    *,
    expected_codes: frozenset[str] = DISTRICT_CODES,
    require_complete: bool = True,
) -> tuple[list[RawRow], dict]:
    """수집 범위와 페이지의 구조적 완전성을 검증한다."""

    pages: dict[str, set[int]] = defaultdict(set)
    totals: dict[str, int] = {}
    district_rows: Counter[str] = Counter()
    rows: list[RawRow] = []

    for name, raw in sorted(files.items()):
        match = _PAGE_NAME.fullmatch(name)

        if match is None:
            raise ValueError(f"잘못된 파일명: {name}")

        code, page = match.group(1), int(match.group(2))

        if code not in expected_codes:
            raise ValueError(f"수집 대상이 아닌 코드: {code}")

        if page in pages[code]:
            raise ValueError(f"중복 페이지: {code}/{page}")

        total, part = parse_page(raw, code, page)

        if code in totals and totals[code] != total:
            raise ValueError(f"전체 행 수 변경: {code}")

        totals[code] = total
        pages[code].add(page)
        district_rows[code] += len(part)

        rows.extend(part)

    missing_districts = sorted(expected_codes - set(pages))

    missing_pages = {}

    for code, actual in pages.items():
        page_count = max(1, (totals[code] + PAGE_SIZE - 1) // PAGE_SIZE)

        expected = set(range(1, page_count + 1))

        if actual - expected:
            raise ValueError(f"범위 밖 페이지: {code}")

        if missing := sorted(expected - actual):
            missing_pages[code] = missing

        elif district_rows[code] != totals[code]:
            raise ValueError(f"자치구 전체 행 수 불일치: {code}")

    complete = not missing_districts and not missing_pages

    if require_complete and not complete:
        raise ValueError(f"미완성 스냅샷: districts={missing_districts}, pages={missing_pages}")

    report = {
        "rows": len(rows),
        "pages": len(files),
        "district_counts": dict(sorted(district_rows.items())),
        "missing_districts": missing_districts,
        "missing_pages": missing_pages,
        "structural_complete": complete,
    }

    return rows, report


def read_safety_snapshot(
    folder: Path,
    source: str,
) -> tuple[list[RawRow], dict]:
    """manifest 및 원본 페이지를 검증한다."""

    if source not in SOURCES:
        raise ValueError(f"지원하지 않는 출처: {source}")

    manifest, files = read_snapshot(folder)

    if manifest["source"] != source:
        raise ValueError("스냅샷 출처 불일치")

    rows, report = validate_pages(files)

    if len(rows) != manifest["row_count"]:
        raise ValueError("manifest 전체 행 수 불일치")

    return rows, report


def profile_rows(
    rows: list[RawRow],
    source: str,
) -> dict:
    """목적·상태 후보·관리번호 등 원천 정제에 필요한 정보를 집계한다."""

    if source not in SOURCES:
        raise ValueError(f"지원하지 않는 출처: {source}")

    purpose_field = "INSTL_PRPS_SE_NM" if source == CCTV_SOURCE else "INSTL_PRPS"

    management_keys = [
        (
            str(r.get("OPN_ATMY_GRP_CD") or "").strip(),
            str(r.get("MNG_INST_NM") or "").strip(),
            str(r.get("MNG_NO") or "").strip(),
        )
        for r in rows
        if str(r.get("MNG_NO") or "").strip()
    ]

    return {
        "fields": sorted({field for row in rows for field in row}),
        "purposes": dict(Counter(str(r.get(purpose_field)) for r in rows)),
        "update_types": dict(Counter(str(r.get("DAT_UPDT_SE")) for r in rows)),
        "missing_management_no": (len(rows) - len(management_keys)),
        "repeated_management_keys": (len(management_keys) - len(set(management_keys))),
        "missing_bell_no": (
            sum(not str(r.get("SFTY_EMRGNCBLL_MNG_NO") or "").strip() for r in rows)
            if source == BELL_SOURCE
            else None
        ),
        "base_dates": sorted({str(r["DAT_CRTR_YMD"]) for r in rows if r.get("DAT_CRTR_YMD")}),
    }


# ── 방범시설 정제 ──────────────────────────────────

CCTV_PURPOSES = frozenset(
    {
        "생활방범",
        "차량방범",
    }
)

BELL_PURPOSES = frozenset(
    {
        "방범용",
    }
)


@dataclass(frozen=True)
class SafetyFacility:
    source: str
    source_id: str
    kind: str
    district_code: str
    organization: str
    facility_no: str
    address: str
    purpose: str
    camera_count: int | None
    lon: float
    lat: float
    base_date: date


def normalize_text(value: Any) -> str:
    """유니코드 및 공백을 정규화한다."""

    text = unicodedata.normalize("NFKC", str(value or ""))

    return " ".join(text.split())


def normalize_key(value: Any) -> str:
    """관리기관과 주소의 중복 비교에 사용하는 키."""

    return re.sub(r"\s+", "", normalize_text(value)).casefold()


def parse_facility(
    raw: RawRow,
    source: str,
    allowed_purposes: frozenset[str] | None,
) -> tuple[SafetyFacility | None, str | None]:
    """시설 원본 1행을 공통 형식으로 변환한다."""

    if source not in SOURCES:
        raise ValueError(f"지원하지 않는 출처: {source}")

    district_code = normalize_text(raw.get("OPN_ATMY_GRP_CD"))

    if district_code not in DISTRICT_CODES:
        return None, "invalid_district"

    organization = normalize_key(raw.get("MNG_INST_NM"))

    management_no = normalize_text(raw.get("MNG_NO"))

    if not organization or not management_no:
        return None, "invalid_id"

    source_id = json.dumps(
        [district_code, organization, management_no],
        ensure_ascii=False,
        separators=(",", ":"),
    )

    if source == CCTV_SOURCE:
        kind = "cctv"
        purpose = normalize_text(raw.get("INSTL_PRPS_SE_NM"))
        facility_no = management_no

    else:
        kind = "bell"
        purpose = normalize_text(raw.get("INSTL_PRPS"))
        facility_no = normalize_text(raw.get("SFTY_EMRGNCBLL_MNG_NO")) or management_no

    if not purpose:
        return None, "missing_purpose"

    address = normalize_key(raw.get("LCTN_ROAD_NM_ADDR") or raw.get("LCTN_LOTNO_ADDR"))

    try:
        lon = float(raw["WGS84_LOT"])
        lat = float(raw["WGS84_LAT"])

        if (
            not math.isfinite(lon)
            or not math.isfinite(lat)
            or not -180 <= lon <= 180
            or not -90 <= lat <= 90
        ):
            raise ValueError

    except (KeyError, TypeError, ValueError):
        return None, "invalid_coordinate"

    try:
        base_date = date.fromisoformat(str(raw["DAT_CRTR_YMD"]))

    except (KeyError, TypeError, ValueError):
        return None, "invalid_date"

    if allowed_purposes is not None and purpose not in allowed_purposes:
        return None, "excluded_purpose"

    camera_count = None

    if kind == "cctv":
        value = normalize_text(raw.get("CAM_CNTOM"))

        if value:
            try:
                camera_count = int(value)

                if camera_count < 0:
                    raise ValueError

            except ValueError:
                return None, "invalid_camera_count"

    return SafetyFacility(
        source=source,
        source_id=source_id,
        kind=kind,
        district_code=district_code,
        organization=organization,
        facility_no=facility_no,
        address=address,
        purpose=purpose,
        camera_count=camera_count,
        lon=lon,
        lat=lat,
        base_date=base_date,
    ), None


def clean_facilities(
    rows: list[RawRow],
    source: str,
    allowed_purposes: frozenset[str],
) -> tuple[list[SafetyFacility], dict[str, int]]:
    """시설을 정제하고 제외·오류 사유별 건수를 집계한다."""

    facilities: list[SafetyFacility] = []
    dropped: Counter[str] = Counter()
    seen: set[str] = set()

    for raw in rows:
        facility, reason = parse_facility(
            raw,
            source,
            allowed_purposes,
        )

        if facility is None:
            if reason is None:
                raise RuntimeError("제외 사유가 없다")

            dropped[reason] += 1
            continue

        if facility.source_id in seen:
            raise ValueError(f"원천 ID 중복: {facility.source_id}")

        seen.add(facility.source_id)
        facilities.append(facility)

    return facilities, dict(dropped)

    # ── 원천 ID 및 서울 경계 검증 ───────────────────────


MAX_ERROR_SHARE = 0.05

LocatedFacility = tuple[SafetyFacility, str]


def validate_source_ids(rows: list[RawRow]) -> None:
    """목적 필터링 전 전체 원천 ID의 유일성을 검증한다."""

    seen: set[tuple[str, str, str]] = set()

    for raw in rows:
        key = (
            normalize_text(raw.get("OPN_ATMY_GRP_CD")),
            normalize_key(raw.get("MNG_INST_NM")),
            normalize_text(raw.get("MNG_NO")),
        )

        if not all(key):
            raise ValueError("빈 원천 ID")

        if key in seen:
            raise ValueError(f"중복 원천 ID: {key}")

        seen.add(key)


_LOCATE_FACILITIES = """
WITH points AS (
    SELECT source_id,
           ST_SetSRID(ST_MakePoint(lon, lat), 4326) AS geom
    FROM unnest(
        %s::text[],
        %s::float8[],
        %s::float8[]
    ) AS p(source_id, lon, lat)
)
SELECT p.source_id,
       array_agg(DISTINCT d.sgg_cd5::text)
           FILTER (WHERE d.sgg_cd5 IS NOT NULL)
FROM points p
LEFT JOIN adm_dong d
    ON ST_Intersects(d.geom, p.geom)
GROUP BY p.source_id
"""


def locate_facilities(
    conn: psycopg.Connection,
    facilities: list[SafetyFacility],
) -> dict[str, list[str]]:
    """실제 행정동 경계로 시설의 자치구를 판정한다."""

    if not facilities:
        return {}

    rows = conn.execute(
        _LOCATE_FACILITIES,
        (
            [f.source_id for f in facilities],
            [f.lon for f in facilities],
            [f.lat for f in facilities],
        ),
    ).fetchall()

    return {source_id: gu_codes or [] for source_id, gu_codes in rows}


def address_scope(raw: RawRow) -> str:
    """소재지 주소에서 서울 여부를 판정한다."""

    addresses = [
        normalize_text(raw.get(field))
        for field in (
            "LCTN_ROAD_NM_ADDR",
            "LCTN_LOTNO_ADDR",
        )
    ]

    scopes: set[str] = set()

    for address in addresses:
        if not address:
            continue

        region = address.split()[0]

        if region in ("서울", "서울시", "서울특별시"):
            scopes.add("seoul")

        elif region in (
            "경기",
            "경기도",
            "인천",
            "인천시",
            "인천광역시",
            "부산",
            "부산광역시",
            "대구",
            "대구광역시",
            "대전",
            "대전광역시",
            "광주",
            "광주광역시",
            "울산",
            "울산광역시",
            "세종",
            "세종특별자치시",
            "강원",
            "강원도",
            "강원특별자치도",
            "충북",
            "충청북도",
            "충남",
            "충청남도",
            "전북",
            "전라북도",
            "전북특별자치도",
            "전남",
            "전라남도",
            "경북",
            "경상북도",
            "경남",
            "경상남도",
            "제주",
            "제주도",
            "제주특별자치도",
        ):
            scopes.add("outside")

    if len(scopes) > 1:
        return "conflict"

    if scopes:
        return next(iter(scopes))

    # 강동구 원천은 시·구 명칭 없이 동 이름부터 시작하는
    # 소재지 주소를 제공하는 경우가 있다.
    if normalize_text(raw.get("OPN_ATMY_GRP_CD")) == GANGDONG_SOURCE_CODE:
        prefixes = {address.split()[0] for address in addresses if address}

        if prefixes & GANGDONG_LOCALITIES:
            return "gangdong"

    return "unknown"


def clean_spatial_facilities(
    conn: psycopg.Connection,
    rows: list[RawRow],
    source: str,
    allowed_purposes: frozenset[str],
) -> tuple[list[LocatedFacility], dict[str, int]]:
    """원천 ID·좌표·소재지·목적을 순서대로 검증한다."""

    validate_source_ids(rows)

    parsed: list[SafetyFacility] = []
    addresses: dict[str, str] = {}
    dropped: Counter[str] = Counter()

    for raw in rows:
        facility, reason = parse_facility(raw, source, None)

        if facility is None:
            if reason is None:
                raise RuntimeError("제외 사유가 없다")

            dropped[reason] += 1
            continue

        parsed.append(facility)
        addresses[facility.source_id] = address_scope(raw)

    locations = locate_facilities(conn, parsed)
    accepted: list[LocatedFacility] = []

    for facility in parsed:
        gu_codes = locations[facility.source_id]
        scope = addresses[facility.source_id]

        if not gu_codes:
            dropped["outside_seoul"] += 1
            continue

        if scope == "outside" or scope == "conflict":
            dropped["address_coordinate_conflict"] += 1
            continue

        if scope == "unknown":
            dropped["unknown_address_scope"] += 1
            continue

        if len(gu_codes) != 1:
            dropped["ambiguous_district"] += 1
            continue

        if scope == "gangdong" and gu_codes[0] != GANGDONG_GU_CODE:
            dropped["address_coordinate_conflict"] += 1
            continue

        if facility.purpose not in allowed_purposes:
            dropped["excluded_purpose"] += 1
            continue

        accepted.append((facility, gu_codes[0]))

    return accepted, dict(dropped)


def error_share(
    total_rows: int,
    dropped: Mapping[str, int],
) -> float | None:
    """서울 전용 수집의 시설 병합 전 오류율."""

    excluded = dropped.get("excluded_purpose", 0)
    errors = sum(dropped.values()) - excluded
    denominator = total_rows - excluded

    if denominator <= 0:
        return None

    return errors / denominator


# ── 같은 종류의 설치 개소 중복 제거 ────────────────

DEDUP_RADIUS_M = 10.0

_DUPLICATE_PAIRS = """
WITH facilities AS MATERIALIZED (
    SELECT source_id, kind, organization, facility_no,
           address,
           ST_SetSRID(ST_MakePoint(lon, lat), 4326) AS geom
    FROM unnest(
        %s::text[],
        %s::text[],
        %s::text[],
        %s::text[],
        %s::text[],
        %s::float8[],
        %s::float8[]
    ) AS f(
        source_id, kind, organization,
        facility_no, address, lon, lat
    )
)
SELECT a.source_id, b.source_id
FROM facilities a
JOIN facilities b
    ON a.kind = b.kind
   AND a.organization = b.organization
   AND a.facility_no = b.facility_no
   AND a.source_id < b.source_id
WHERE a.facility_no <> ''

UNION

SELECT a.source_id, b.source_id
FROM facilities a
JOIN facilities b
    ON a.kind = b.kind
   AND a.organization = b.organization
   AND a.address = b.address
   AND a.source_id < b.source_id
WHERE a.address <> ''
  AND ST_DWithin(
      a.geom::geography,
      b.geom::geography,
      %s
  )
ORDER BY 1, 2
"""


def deduplicate_same_kind(
    conn: psycopg.Connection,
    located: list[LocatedFacility],
) -> tuple[list[LocatedFacility], dict[str, list[str]]]:
    """동일 시설에 해당하는 행들을 한 설치 개소로 합친다."""

    if not located:
        return [], {}

    facilities = [f for f, _ in located]

    if len({f.source_id for f in facilities}) != len(facilities):
        raise ValueError("중복된 원천 ID가 있다")

    pairs = conn.execute(
        _DUPLICATE_PAIRS,
        (
            [f.source_id for f in facilities],
            [f.kind for f in facilities],
            [f.organization for f in facilities],
            [f.facility_no for f in facilities],
            [f.address for f in facilities],
            [f.lon for f in facilities],
            [f.lat for f in facilities],
            DEDUP_RADIUS_M,
        ),
    ).fetchall()

    parents = {f.source_id: f.source_id for f in facilities}

    def find(key: str) -> str:
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]

        return key

    for left, right in pairs:
        a, b = find(left), find(right)

        if a != b:
            parents[max(a, b)] = min(a, b)

    groups: dict[str, list[LocatedFacility]] = defaultdict(list)

    for item in located:
        groups[find(item[0].source_id)].append(item)

    kept: list[LocatedFacility] = []
    merged: dict[str, list[str]] = {}

    for group in groups.values():
        group.sort(
            key=lambda item: (
                -item[0].base_date.toordinal(),
                item[0].source_id,
            )
        )

        representative = group[0]
        kept.append(representative)

        if len(group) > 1:
            merged[representative[0].source_id] = [f.source_id for f, _ in group[1:]]

    kept.sort(key=lambda item: item[0].source_id)

    return kept, merged


# ── 안전시설 DB 적재 ────────────────────────────

_INSERT_FACILITY = """
INSERT INTO safety_facility (
    source,
    source_id,
    kind,
    purpose,
    camera_count,
    geom,
    base_date
)
VALUES (
    %s, %s, %s, %s, %s,
    ST_SetSRID(ST_MakePoint(%s, %s), 4326),
    %s
)
"""

_FACILITY_CHECKSUM = """
SELECT count(*),
       md5(coalesce(string_agg(
           jsonb_build_array(
               source_id,
               kind,
               purpose,
               camera_count,
               encode(ST_AsEWKB(geom), 'hex'),
               to_char(base_date, 'YYYY-MM-DD')
           )::text,
           ',' ORDER BY source_id
       ), ''))
FROM safety_facility
WHERE source = %s AND kind = %s
"""

_UPSERT_LOAD_UNIT = """
INSERT INTO load_unit (
    source, unit, row_count, max_row_count,
    checksum, snapshot
)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (source, unit) DO UPDATE SET
    row_count = EXCLUDED.row_count,
    max_row_count = greatest(
        load_unit.max_row_count,
        load_unit.row_count,
        EXCLUDED.row_count
    ),
    checksum = EXCLUDED.checksum,
    snapshot = EXCLUDED.snapshot,
    loaded_at = now()
"""


def _replace_safety_kind(
    conn: psycopg.Connection,
    source: str,
    located: list[LocatedFacility],
    snapshot: str,
) -> tuple[int, str]:
    """승인된 한 종류의 시설을 교체한다.

    원천·좌표계·분포 검증은 호출자가 먼저 완료해야 한다.
    두 종류의 교체와 점수 갱신은 호출자의 같은 트랜잭션에서
    수행한다. 이 함수 자체에서는 커밋하지 않는다.
    """

    if source not in SOURCES:
        raise ValueError(f"지원하지 않는 출처: {source}")

    if not snapshot:
        raise ValueError("스냅샷 식별자가 비어 있다")

    kind = "cctv" if source == CCTV_SOURCE else "bell"

    facilities = [facility for facility, _ in located]

    if any(f.source != source or f.kind != kind for f in facilities):
        raise ValueError("시설 출처 또는 종류 불일치")

    if len({f.source_id for f in facilities}) != len(facilities):
        raise ValueError("중복 시설 ID")

    conn.execute(
        """
        DELETE FROM safety_facility
        WHERE source = %s AND kind = %s
        """,
        (source, kind),
    )

    with conn.cursor() as cur:
        cur.executemany(
            _INSERT_FACILITY,
            [
                (
                    f.source,
                    f.source_id,
                    f.kind,
                    f.purpose,
                    f.camera_count,
                    f.lon,
                    f.lat,
                    f.base_date,
                )
                for f in facilities
            ],
        )

    result = conn.execute(
        _FACILITY_CHECKSUM,
        (source, kind),
    ).fetchone()

    if result is None:
        raise RuntimeError("안전시설 체크섬 조회 실패")

    count, checksum = result

    if count != len(facilities):
        raise ValueError("적재 후 시설 수 불일치")

    conn.execute(
        _UPSERT_LOAD_UNIT,
        (
            source,
            kind,
            count,
            count,
            checksum,
            snapshot,
        ),
    )

    return count, checksum


# ── 자치구별 시설 분포 ───────────────────────────

CAMERA_MEDIAN_MULTIPLIER = 3.0


def district_distribution(
    conn: psycopg.Connection,
    located: list[LocatedFacility],
) -> dict[str, dict[str, Any]]:
    """자치구별 시설 분포와 등록 방식 차이를 점검한다."""

    areas = dict(
        conn.execute(
            """
        SELECT sgg_cd5,
               sum(ST_Area(geom::geography)) / 1000000.0
        FROM adm_dong
        GROUP BY sgg_cd5
        ORDER BY sgg_cd5
        """
        ).fetchall()
    )

    if len(areas) != 25:
        raise ValueError("서울 25개 구의 경계가 필요하다")

    grouped: dict[str, list[SafetyFacility]] = defaultdict(list)

    for facility, gu in located:
        if gu not in areas:
            raise ValueError(f"알 수 없는 자치구: {gu}")

        grouped[gu].append(facility)

    all_cameras = [
        f.camera_count for f, _ in located if f.kind == "cctv" and f.camera_count is not None
    ]

    city_median = median(all_cameras) if all_cameras else None

    result = {}

    for gu, area in areas.items():
        facilities = grouped[gu]

        counts = Counter(f.kind for f in facilities)

        cameras = [
            f.camera_count for f in facilities if f.kind == "cctv" and f.camera_count is not None
        ]

        camera_median = median(cameras) if cameras else None

        flagged = (
            city_median is not None
            and city_median > 0
            and camera_median is not None
            and camera_median > city_median * CAMERA_MEDIAN_MULTIPLIER
        )

        result[gu] = {
            "area_km2": float(area),
            "cctv": counts["cctv"],
            "bell": counts["bell"],
            "cctv_per_km2": counts["cctv"] / float(area),
            "bell_per_km2": counts["bell"] / float(area),
            "camera_total": sum(cameras),
            "camera_median": camera_median,
            "city_camera_median": city_median,
            "flagged": flagged,
        }

    return result


# ── 두 원천 간 일체형 설비 처리 ─────────────────────


@dataclass(frozen=True)
class IntegratedFacilityEvidence:
    cctv_id: str
    bell_id: str
    evidence: str


def merge_integrated_facilities(
    conn: psycopg.Connection,
    cctv: list[LocatedFacility],
    bells: list[LocatedFacility],
    confirmed: list[IntegratedFacilityEvidence],
) -> tuple[list[LocatedFacility], dict[str, str]]:
    """동일 개소임이 확인된 CCTV만 비상벨에 병합한다."""

    cctv_by_id = {f.source_id: f for f, _ in cctv}

    bell_by_id = {f.source_id: f for f, _ in bells}

    merged: dict[str, str] = {}

    for item in confirmed:
        if not item.evidence.strip():
            raise ValueError("일체형 설비 확인 근거가 없다")

        first = cctv_by_id.get(item.cctv_id)
        second = bell_by_id.get(item.bell_id)

        if first is None or second is None:
            raise ValueError("확인된 시설 ID가 존재하지 않는다")

        if first.kind != "cctv" or second.kind != "bell":
            raise ValueError("시설 종류가 일치하지 않는다")

        if (
            not first.organization
            or first.organization != second.organization
            or not first.address
            or first.address != second.address
        ):
            raise ValueError("관리기관 또는 주소 불일치")

        result = conn.execute(
            """
            SELECT ST_DWithin(
                ST_SetSRID(
                    ST_MakePoint(%s, %s), 4326
                )::geography,
                ST_SetSRID(
                    ST_MakePoint(%s, %s), 4326
                )::geography,
                %s
            )
            """,
            (
                first.lon,
                first.lat,
                second.lon,
                second.lat,
                DEDUP_RADIUS_M,
            ),
        ).fetchone()

        if result is None or not result[0]:
            raise ValueError("일체형 설비 거리 기준 초과")

        if item.cctv_id in merged:
            raise ValueError("동일 CCTV의 중복 병합")

        merged[item.cctv_id] = item.bell_id

    kept = [item for item in cctv if item[0].source_id not in merged]

    return kept, merged


# ── 최종 적재 전 원천 준비 ─────────────────────────


@dataclass(frozen=True)
class PreparedSafety:
    source: str
    snapshot: str
    facilities: list[LocatedFacility]
    raw_count: int
    dropped: dict[str, int]
    merged: dict[str, list[str]]


def prepare_safety_source(
    conn: psycopg.Connection,
    folder: Path,
    source: str,
    allowed_purposes: frozenset[str],
) -> PreparedSafety:
    """완성된 원천을 검증·정제하고 적재 후보를 만든다.

    실제 테이블에는 쓰지 않는다.
    동일 시점 및 원천 좌표계 승인과는 별개다.
    """

    if not allowed_purposes:
        raise ValueError("허용 설치목적이 비어 있다")

    rows, report = read_safety_snapshot(
        folder,
        source,
    )

    if not report["structural_complete"]:
        raise ValueError("완성되지 않은 스냅샷")

    located, dropped = clean_spatial_facilities(
        conn,
        rows,
        source,
        allowed_purposes,
    )

    if len(rows) != len(located) + sum(dropped.values()):
        raise ValueError("정제 전후 행 수 불일치")

    share = error_share(len(rows), dropped)

    if share is not None and share > MAX_ERROR_SHARE:
        raise ValueError(f"{source}: 오류율 {share:.2%}가 허용 기준 {MAX_ERROR_SHARE:.2%} 초과")

    unique, merged = deduplicate_same_kind(
        conn,
        located,
    )

    if len(located) != len(unique) + sum(len(members) for members in merged.values()):
        raise ValueError("중복 제거 전후 행 수 불일치")

    if not unique:
        raise ValueError(f"{source}: 유효한 시설이 없다")

    snapshot = "/".join(folder.resolve().parts[-3:])

    return PreparedSafety(
        source=source,
        snapshot=snapshot,
        facilities=unique,
        raw_count=len(rows),
        dropped=dropped,
        merged=merged,
    )


# ── 검증 승인 후 통합 적재 ─────────────────────────


@dataclass(frozen=True)
class SafetyRelease:
    collected: date
    manifest_key: str
    manifest_sha256: str


def lock_publication(conn: psycopg.Connection) -> None:
    """안심 점수 발행과 행정동 대표점 갱신에 같은 잠금을 사용한다."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("safety",))


def _publish_safety_pair(
    conn: psycopg.Connection,
    cctv: PreparedSafety,
    bells: PreparedSafety,
    *,
    release: SafetyRelease,
    confirmed: list[IntegratedFacilityEvidence],
    reviewed_districts: Mapping[str, tuple[str, str]],
) -> dict[str, Any]:
    """검증 승인된 두 원천과 동별 점수를 함께 교체한다.

    호출 전에 동일 시점, 원천 ID 완전성, 좌표계 검증을
    완료해야 한다. 이 내부 함수는 원천 승인을 대신하지 않는다.
    """

    if cctv.source != CCTV_SOURCE or bells.source != BELL_SOURCE:
        raise ValueError("시설 출처 불일치")

    with conn.transaction():
        coverage = district_distribution(conn, cctv.facilities + bells.facilities)
        kept_cctv, integrated = merge_integrated_facilities(
            conn,
            cctv.facilities,
            bells.facilities,
            confirmed,
        )

        distribution = district_distribution(
            conn,
            kept_cctv + bells.facilities,
        )

        flagged = {gu for gu, values in coverage.items() if values["flagged"]}

        if flagged - set(reviewed_districts):
            raise ValueError(
                f"검토하지 않은 구가 있다: {sorted(flagged - set(reviewed_districts))}"
            )

        review_missing: dict[str, set[str]] = {
            "cctv": set(),
            "bell": set(),
        }

        for gu, (decision, reason) in reviewed_districts.items():
            if gu not in coverage:
                raise ValueError(f"알 수 없는 자치구: {gu}")

            if decision not in ("keep", "unknown"):
                raise ValueError("잘못된 분포 검토 결정")

            if not reason.strip():
                raise ValueError("분포 검토 근거가 없다")

            if decision == "unknown":
                review_missing["cctv"].add(gu)

        district_counts = {
            gu: {
                "cctv": values["cctv"],
                "bell": values["bell"],
            }
            for gu, values in coverage.items()
        }

        missing = insufficient_districts(district_counts)

        for kind, districts in review_missing.items():
            missing[kind].update(districts)

        cctv_count, cctv_checksum = _replace_safety_kind(
            conn,
            CCTV_SOURCE,
            kept_cctv,
            cctv.snapshot,
        )

        bell_count, bell_checksum = _replace_safety_kind(
            conn,
            BELL_SOURCE,
            bells.facilities,
            bells.snapshot,
        )

        inputs_version = (
            f"release={release.manifest_key}:{release.manifest_sha256};"
            f"cctv={cctv.snapshot}:{cctv_checksum};bell={bells.snapshot}:{bell_checksum}"
        )

        scores = compute_dong_safety_scores(
            conn,
            district_counts,
            inputs_version,
            review_missing=review_missing,
        )

        return {
            "cctv_count": cctv_count,
            "cctv_checksum": cctv_checksum,
            "bell_count": bell_count,
            "bell_checksum": bell_checksum,
            "dong_count": len(scores),
            "null_dongs": sorted(code for code, score in scores.items() if score is None),
            "missing_districts": {kind: sorted(districts) for kind, districts in missing.items()},
            "integrated_facilities": integrated,
            "district_distribution": distribution,
            "district_distribution_before_merge": coverage,
            "inputs_version": inputs_version,
        }


# ── 승인된 원천 검증 ──────────────────────────────


def canonical_reference_value(
    field: str,
    value: Any,
) -> str | Decimal | datetime:
    value = "" if value is None else str(value).strip()

    if not value:
        return ""

    if field == "INSTL_YM":
        match = re.fullmatch(
            r"([0-9]{4})-?(0[1-9]|1[0-2])",
            value,
        )

        if match:
            return "".join(match.groups())

    if field in _REFERENCE_NUMERIC:
        try:
            number = Decimal(value)
            if number.is_finite():
                return number
        except InvalidOperation:
            pass

    if field in ("DAT_UPDT_PNT", "LAST_MDFCN_PNT"):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass

    return value


def _reference_index(
    rows: list[RawRow],
) -> dict[tuple[str, str, str], RawRow]:
    index = {}

    for row in rows:
        key = (
            normalize_text(row.get("OPN_ATMY_GRP_CD")),
            normalize_key(row.get("MNG_INST_NM")),
            normalize_text(row.get("MNG_NO")),
        )

        if not all(key):
            raise ValueError("원천 ID 누락")

        if key in index:
            raise ValueError("원천 ID 중복")

        index[key] = row

    return index


def compare_safety_reference(
    source: str,
    rows: list[RawRow],
    reference_raw: bytes,
    expected_sha256: str,
) -> int:
    """공식 CSV와 원천 ID 및 전체 필드 내용을 비교한다."""

    if source not in REFERENCE_FIELDS:
        raise ValueError("지원하지 않는 참조 원천")

    actual_sha256 = hashlib.sha256(reference_raw).hexdigest()

    if actual_sha256 != expected_sha256:
        raise ValueError("공식 CSV 체크섬 불일치")

    mapping = REFERENCE_FIELDS[source]

    reader = csv.DictReader(
        io.StringIO(
            reference_raw.decode("cp949"),
            newline="",
        )
    )

    headers = reader.fieldnames or []

    if len(headers) != len(mapping) or set(headers) != set(mapping):
        raise ValueError("공식 CSV 열 구성 불일치")

    official_rows = []

    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("잘못된 CSV 행")

        official_rows.append(
            {api_field: row[csv_field] for csv_field, api_field in mapping.items()}
        )

    api = _reference_index(rows)
    official = _reference_index(official_rows)

    if set(api) != set(official):
        raise ValueError(
            "공식 CSV와 원천 ID 집합 불일치: "
            f"API에만 {len(set(api) - set(official))}건, "
            f"CSV에만 {len(set(official) - set(api))}건"
        )

    fields = set(mapping.values())
    differences: Counter[str] = Counter()

    for key, row in api.items():
        if set(row) != fields:
            raise ValueError("API 필드 구성 불일치")

        reference = official[key]

        for field in fields:
            first = canonical_reference_value(field, row[field])
            second = canonical_reference_value(field, reference[field])

            if first != second:
                differences[field] += 1

    if differences:
        raise ValueError(f"공식 CSV 내용 불일치: {dict(differences)}")

    return len(api)


def verify_safety_reference(
    folder: Path,
    source: str,
    approval: Mapping[str, Any],
    reference_raw: bytes,
) -> None:
    """승인된 공식 CSV와 수집 스냅샷을 대조한다."""

    if source not in SOURCES:
        raise ValueError("지원하지 않는 원천")

    for field in (
        "source_version",
        "reference_evidence",
        "coordinate_evidence",
        "reference_sha256",
    ):
        value = approval.get(field)

        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"검증 근거 누락: {field}")

    manifest, files = read_snapshot(folder)

    if manifest["source"] != source:
        raise ValueError("승인 원천 불일치")

    if manifest["collected"] != approval.get("collected"):
        raise ValueError("승인 수집일 불일치")

    rows, _ = validate_pages(files)

    if len(rows) != manifest["row_count"]:
        raise ValueError("manifest 전체 행 수 불일치")

    compare_safety_reference(
        source,
        rows,
        reference_raw,
        approval["reference_sha256"],
    )


def load_approved_pair(
    conn: psycopg.Connection,
    cctv_folder: Path,
    bell_folder: Path,
    approval: Mapping[str, Any],
    *,
    release: SafetyRelease,
    reference_files: Mapping[str, bytes],
) -> dict[str, Any]:
    """승인 자료를 대조한 뒤 두 원천과 점수를 함께 적재한다."""

    sources = approval["sources"]

    if set(sources) != set(SOURCES):
        raise ValueError("승인 원천 목록 불일치")

    cctv_approval = sources[CCTV_SOURCE]
    bell_approval = sources[BELL_SOURCE]

    verify_safety_reference(
        cctv_folder,
        CCTV_SOURCE,
        cctv_approval,
        reference_files[REFERENCE_FILES[CCTV_SOURCE]],
    )

    verify_safety_reference(
        bell_folder,
        BELL_SOURCE,
        bell_approval,
        reference_files[REFERENCE_FILES[BELL_SOURCE]],
    )

    cctv_purposes = frozenset(cctv_approval["allowed_purposes"])

    bell_purposes = frozenset(bell_approval["allowed_purposes"])

    if (
        not cctv_purposes
        or not bell_purposes
        or not (cctv_purposes <= CCTV_PURPOSES and bell_purposes <= BELL_PURPOSES)
    ):
        raise ValueError("안심 발행에는 정해진 방범 목적만 허용한다")

    confirmed = [IntegratedFacilityEvidence(**item) for item in approval["integrated_facilities"]]

    reviewed_districts = {
        gu: (decision[0], decision[1]) for gu, decision in approval["reviewed_districts"].items()
    }

    with conn.transaction():
        lock_publication(conn)
        previous_release = conn.execute("""
            SELECT collected, manifest_key, manifest_sha256,
                   cctv_count_before_merge, bell_count_before_merge
            FROM safety_release
            ORDER BY collected DESC LIMIT 1
        """).fetchone()
        previous_counts: dict[str, int] = {}
        if previous_release is not None:
            previous_day, previous_key, previous_hash, previous_cctv, previous_bell = (
                previous_release
            )
            if release.collected < previous_day:
                raise ValueError("이전 안심 승인본으로 되돌릴 수 없다")
            if release.collected == previous_day and (
                release.manifest_key != previous_key or release.manifest_sha256 != previous_hash
            ):
                raise ValueError("같은 수집일의 안심 승인본 내용이 달라졌다")
            previous_counts = {"cctv": previous_cctv, "bell": previous_bell}

        cctv = prepare_safety_source(
            conn,
            cctv_folder,
            CCTV_SOURCE,
            cctv_purposes,
        )

        bells = prepare_safety_source(
            conn,
            bell_folder,
            BELL_SOURCE,
            bell_purposes,
        )

        for prepared in (cctv, bells):
            previous = conn.execute(
                """
                SELECT snapshot
                FROM load_unit
                WHERE source = %s
                """,
                (prepared.source,),
            ).fetchone()

            if previous is not None:
                old_date = date.fromisoformat(previous[0].rsplit("/", 1)[-1])

                new_date = date.fromisoformat(prepared.snapshot.rsplit("/", 1)[-1])

                if new_date < old_date:
                    raise ValueError("이전 원천으로 되돌릴 수 없다")
                if previous_release is None and new_date != old_date:
                    raise ValueError("기존 안심 승인본을 재적재해 병합 전 개소 수를 먼저 기록한다")

        incoming = {"cctv": len(cctv.facilities), "bell": len(bells.facilities)}
        held = plan_unit_replacements(previous_counts, incoming).held
        if held:
            detail = ", ".join(
                f"{kind} {previous_counts[kind]} → {incoming[kind]}" for kind in held
            )
            raise LoadHeldError(f"안전시설 수 급감(교차 원천 병합 전): {detail}")

        result = _publish_safety_pair(
            conn,
            cctv,
            bells,
            release=release,
            confirmed=confirmed,
            reviewed_districts=reviewed_districts,
        )
        conn.execute(
            """
            INSERT INTO safety_release
                (collected, manifest_key, manifest_sha256,
                 cctv_count_before_merge, bell_count_before_merge)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (collected) DO NOTHING
            """,
            (
                release.collected,
                release.manifest_key,
                release.manifest_sha256,
                incoming["cctv"],
                incoming["bell"],
            ),
        )
        return result
