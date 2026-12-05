"""편의시설(소상공인 상가정보 15083033)·버스정류소(OA-15067) 스냅샷 적재 (S3).

uv run python -m sari.data.amenity load-amenity <스냅샷 폴더>   # amenity 적재(멱등)
uv run python -m sari.data.amenity load-bus <스냅샷 폴더>       # bus_stop 적재(멱등)

원본 파일은 손으로(국내 PC) 받아 sari.data.snapshot.write_snapshot으로 raw/에 둔다.
좌표가 없거나 서울 경계(adm_dong 폴리곤 합) 밖인 점은 버리고 사유별 건수를 돌려준다.

실패는 조용히 넘기지 않는다(종료 코드 1).
- 버린 행 비율이 한도(--max-drop-share, 기본 5%)를 넘으면 아무것도 쓰지 않고 ValueError.
- 행 수 급감으로 보류된 단위가 있으면 나머지 단위를 커밋한 뒤 LoadHeldError.
- amenity 첫 적재에서 들어온 행이 없거나, invalid_code(개편 형식이 아닌 업종코드)가 50%를 넘거나,
  0행 카테고리가 있으면(--allow-empty-category로만 허용) 아무것도 쓰지 않고
  ValueError. 들어온 행이 0인 카테고리는 경고한다.
"""

import argparse
import csv
import hashlib
import io
import logging
import math
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET  # noqa: S405

import psycopg

from sari.data.adm_dong import LoadHeldError
from sari.data.guard import plan_unit_replacements
from sari.data.snapshot import read_snapshot
from sari.db.env import database_url
from sari.db.rows import fetch_one

logger = logging.getLogger(__name__)

SBIZ_SOURCE = "sbiz_store"  # 소상공인시장진흥공단 상가(상권)정보 파일(15083033)
BUS_FILE_SOURCE = "seoul_bus_stop"  # 서울시 버스정류소 위치정보(OA-15067)
HIRA_HOSPITAL_SOURCE = "hira-hospital"
HIRA_PHARMACY_SOURCE = "hira-pharmacy"
HIRA_EXPECTED_DISTRICTS = 25

# 건물/행정동 반경 집계와 건물 발행 입력 지문이 같은 원천 선택 규칙을 쓴다.
PREFERRED_HIRA_UNITS = """
    SELECT source, unit FROM load_unit
    WHERE citywide_verified AND row_count > 0 AND source IN ('hira-hospital', 'hira-pharmacy')
"""

HIRA_CATEGORIES = {
    HIRA_HOSPITAL_SOURCE: "clinic",
    HIRA_PHARMACY_SOURCE: "pharmacy",
}

HIRA_HOSPITAL_TYPES = frozenset({"01", "11", "21", "29", "31", "41", "51", "91", "92", "93"})
# KR Core 종별 코드 중 병·의원 점수에서 제외하는 요양병원, 조산원, 보건기관, 약국과 한약방.
HIRA_EXCLUDED_TYPES = frozenset({"28", "61", "71", "72", "73", "74", "75", "81", "94"})
# 형식·좌표·중복·서울 밖으로 버린 행이 대상 행의 이 비율을 넘으면 원본이 이상하다고 보고 멈춘다.
MAX_DROP_SHARE = 0.05

CATEGORIES = ("convenience_store", "supermarket", "cafe", "restaurant", "clinic", "pharmacy")

# 2023년 개편 상권업종분류(대 10·중 75·소 247, 소분류 6자리 "영문 1 + 숫자 5").
# 개편 전 코드(예: Q01A01)는 무효라 어느 카테고리에도 걸리지 않는다.
# 근거: 소상공인시장진흥공단 상가(상권)정보 업종코드(data.go.kr 15067631)의 제3자 사본.
# 코드 → (카테고리, 원본 파일의 분류명). 적재 때 파일의 분류명과 대조해 다르면 멈춘다.
_BY_SUBCLASS = {  # 상권업종소분류코드 → 상권업종소분류명
    "G20405": ("convenience_store", "편의점"),
    "G20404": ("supermarket", "슈퍼마켓"),
    "I21201": ("cafe", "카페"),
    "G21501": ("pharmacy", "약국"),
    "Q10105": (None, "요양병원"),  # 생활 편의 병·의원이 아니다
}
_BY_MIDCLASS = {  # 소분류코드 앞 4자리(중분류) → 상권업종중분류명. 주점(I211)은 뺀다.
    "I201": ("restaurant", "한식 음식점업"),
    "I202": ("restaurant", "중식 음식점업"),
    "I203": ("restaurant", "일식 음식점업"),
    "I204": ("restaurant", "서양식 음식점업"),
    "I205": ("restaurant", "동남아시아 음식점업"),
    "I206": ("restaurant", "기타 외국식 음식점업"),
    "I207": ("restaurant", "구내식당 및 뷔페"),
    "I210": ("restaurant", "기타 간이 음식점업"),  # 빵·분식·치킨 등
    "Q101": ("clinic", "병원"),
    "Q102": ("clinic", "의원"),  # 치과·한의원 포함
}


def _is_2023_code(code: str) -> bool:
    """개편 소분류 형식 "영문 1 + 숫자 5". 아니면 업종코드 체계가 다른 파일이다."""
    code = code.strip()
    return len(code) == 6 and code[0].isascii() and code[0].isalpha() and code[1:].isdigit()


def _mapping(code: str) -> tuple[str, tuple[str | None, str]] | None:
    """(대조할 분류명 열 'sub'|'mid', (카테고리, 기대 분류명)). 모르는 코드는 None."""
    code = code.strip()
    if not _is_2023_code(code):
        return None
    if code in _BY_SUBCLASS:
        return "sub", _BY_SUBCLASS[code]
    if code[:4] in _BY_MIDCLASS:
        return "mid", _BY_MIDCLASS[code[:4]]
    return None


def category_of(code: str) -> str | None:
    found = _mapping(code)
    return found[1][0] if found else None


@dataclass(frozen=True)
class PointRow:
    source_id: str
    category: str
    name: str
    lon: float
    lat: float


@dataclass(frozen=True)
class PointLoadResult:
    source: str
    loaded: dict[str, int]  # 반영된 단위 → 행 수
    held: list[str]  # 행 수 급감으로 교체하지 않은 단위
    dropped: dict[str, int]  # 사유 → 버린 건수


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp949")  # 공공데이터 CSV는 cp949인 경우가 많다


def _squash(text: str) -> str:
    return text.replace(" ", "")


def _records(
    raw: bytes, columns: Mapping[str, str], *, optional_fields: tuple[str, ...] = ()
) -> Iterator[dict[str, str] | None]:
    """필수 열이 모자란 행은 None, 행 끝에서 생략된 선택 필드는 빈 문자열로 반환한다."""
    reader = csv.reader(io.StringIO(_decode(raw)))
    header = [_squash(h) for h in next(reader, [])]
    index = {}
    for field, name in columns.items():
        if _squash(name) not in header:
            raise ValueError(f"CSV에 '{name}' 열이 없다")
        index[field] = header.index(_squash(name))
    width = max(i for field, i in index.items() if field not in optional_fields) + 1
    for rec in reader:
        if rec:
            yield (
                {field: rec[i] if i < len(rec) else "" for field, i in index.items()}
                if len(rec) >= width
                else None
            )


def _point(rec: dict[str, str], category: str) -> PointRow | None:
    try:
        lon, lat = float(rec["lon"]), float(rec["lat"])
    except ValueError:
        return None
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return None
    return PointRow(rec["id"].strip(), category, rec["name"].strip(), lon, lat)


def _parse(
    raw: bytes,
    columns: Mapping[str, str],
    classify: Callable[[dict[str, str]], str | None],
    *,
    optional_fields: tuple[str, ...] = (),
) -> tuple[list[PointRow], dict[str, int]]:
    """중복 ID는 여기서 거르지 않는다. 적재기가 모든 파일을 합친 뒤 거른다."""
    rows, dropped = [], Counter()
    for rec in _records(raw, columns, optional_fields=optional_fields):
        if rec is None:
            dropped["bad_row"] += 1
        elif (category := classify(rec)) is None:
            dropped["unknown_category"] += 1
        elif (point := _point(rec, category)) is None:
            dropped["bad_coord"] += 1
        else:
            rows.append(point)
    return rows, dict(dropped)


SBIZ_COLUMNS = {
    "id": "상가업소번호",
    "name": "상호명",
    "code": "상권업종소분류코드",
    "sub_name": "상권업종소분류명",
    "mid_name": "상권업종중분류명",
    "lon": "경도",
    "lat": "위도",
}

SBIZ_NAME_ALIASES = {
    "I201": "한식",
    "I202": "중식",
    "I203": "일식",
    "I204": "서양식",
    "I205": "동남아시아",
    "I206": "기타 외국",
    "I207": "구내식당·뷔페",
    "I210": "기타 간이",
}


def parse_sbiz(raw: bytes) -> tuple[list[PointRow], dict[str, int]]:
    """매핑한 코드의 분류명이 파일과 다르면(코드표가 틀렸거나 분류가 또 바뀜) ValueError."""
    mismatches, invalid = set(), Counter()

    def classify(rec: dict[str, str]) -> str | None:
        if not _is_2023_code(rec["code"]):
            invalid["invalid_code"] += 1
            return None
        found = _mapping(rec["code"])
        if found is None or found[1][0] is None:
            return None
        column, (category, expected) = found
        actual = rec["sub_name" if column == "sub" else "mid_name"].strip()

        # 소분류는 6자리, 중분류는 앞 4자리 코드로 확인한다.
        code = rec["code"].strip()
        mapping_code = code if column == "sub" else code[:4]

        # 기존 공식 분류명과 CSV의 축약 분류명을 모두 허용한다.
        accepted_names = {expected}

        alias = SBIZ_NAME_ALIASES.get(mapping_code)
        if alias is not None:
            accepted_names.add(alias)

        if _squash(actual) not in {_squash(name) for name in accepted_names}:
            mismatches.add((mapping_code, expected, actual))

        return category

    rows, dropped = _parse(raw, SBIZ_COLUMNS, classify)
    # _parse는 classify가 None이면 모두 unknown_category로 센다. 형식이 틀린 코드는 따로 뺀다.
    dropped = Counter(dropped)
    dropped.subtract({"unknown_category": invalid["invalid_code"]})
    dropped.update(invalid)
    result = rows, {reason: n for reason, n in dropped.items() if n}
    if mismatches:
        listed = ", ".join(f"{c}: 기대 '{e}', 파일 '{a}'" for c, e, a in sorted(mismatches))
        raise ValueError(f"업종코드 매핑이 파일의 분류명과 다르다 — {listed}")
    return result


def parse_bus_stops(raw: bytes) -> tuple[list[PointRow], dict[str, int]]:
    """이전/현재 버스정류소 CSV 형식을 모두 지원한다."""

    reader = csv.reader(io.StringIO(_decode(raw)))
    header = {_squash(name.strip()) for name in next(reader, [])}

    def find_column(*names: str) -> str | None:
        for name in names:
            if _squash(name) in header:
                return name
        return None

    # 이전 CSV: 노드 ID
    # 현재 CSV: NODE_ID
    id_column = find_column("NODE_ID", "노드 ID")

    if id_column is None:
        raise ValueError("버스정류소 CSV에 NODE_ID 또는 노드 ID 열이 없다")

    type_column = find_column(
        "정류소타입",
        "정류소유형",
        "정류소구분",
    )

    # 현재 CSV에는 정류소타입이 필요하다.
    if id_column == "NODE_ID" and type_column is None:
        raise ValueError("현재 버스정류소 CSV에 정류소타입 열이 없다")

    columns = {
        "id": id_column,
        "name": "정류소명",
        "lon": "X좌표",
        "lat": "Y좌표",
    }

    if type_column is not None:
        columns["stop_type"] = type_column

    allowed_types = {
        "일반차로",
        "마을버스",
        "중앙차로",
        "가로변시간",
        "가로변전일",
        "가로변",  # 기존 테스트 및 이전 CSV 형식
    }

    def classify(rec: dict[str, str]) -> str | None:
        # 유형 열이 없는 구형 CSV는 기존처럼 허용한다.
        if type_column is None:
            return "bus_stop"

        stop_type = rec["stop_type"].strip()

        # 구형 '노드 ID' 형식에서는 유형이 선택 정보다.
        if id_column == "노드 ID" and not stop_type:
            return "bus_stop"

        if stop_type == "한강선착장":
            return None

        # 신형 NODE_ID 형식에서는 빈 유형도 오류다.
        if stop_type not in allowed_types:
            raise ValueError(f"예상하지 못한 정류소타입: {stop_type!r}")

        return "bus_stop"

    optional_fields = ("stop_type",) if id_column == "노드 ID" else ()
    return _parse(raw, columns, classify, optional_fields=optional_fields)


def _dedupe(rows: list[PointRow]) -> tuple[list[PointRow], int]:
    """같은 ID는 첫 행만 남긴다(파일 사이 중복 포함)."""
    seen, kept = set(), []
    for row in rows:
        if row.source_id not in seen:
            seen.add(row.source_id)
            kept.append(row)
    return kept, len(rows) - len(kept)


# 대상 테이블별 SQL. 단위(unit)는 amenity=카테고리, bus_stop=전체('all').
# 지우기: 교체 단위의 기존 행 + 이번 파일에 있는 ID(보류 단위에서 교체 단위로 옮긴 시설이
# 기본키에 걸리지 않게). s3_stage에는 교체 단위의 행만 남아 있다.
_TARGETS = {
    "amenity": {
        "units": CATEGORIES,
        "delete": "DELETE FROM amenity WHERE source = %(source)s AND (category = ANY(%(units)s)"
        " OR source_id IN (SELECT source_id FROM s3_stage))",
        "insert": "INSERT INTO amenity (source, source_id, category, name, geom, base_date)"
        " SELECT %(source)s, source_id, category, name, geom, %(base_date)s FROM s3_stage",
        "checksum": "SELECT category, md5(string_agg(source_id || name || ST_AsText(geom), ','"
        " ORDER BY source_id)) FROM amenity WHERE source = %(source)s GROUP BY category",
    },
    "bus_stop": {
        "units": ("all",),
        "delete": "DELETE FROM bus_stop WHERE 'all' = ANY(%(units)s)"
        " OR id IN (SELECT source_id FROM s3_stage)",
        "insert": "INSERT INTO bus_stop (id, name, geom, base_date)"
        " SELECT source_id, name, geom, %(base_date)s FROM s3_stage",
        "checksum": "SELECT 'all', md5(string_agg(id || name || ST_AsText(geom), ','"
        " ORDER BY id)) FROM bus_stop",
    },
}


# 첫 적재에서 형식이 틀린 업종코드(invalid_code)가 이 비율을 넘으면 코드 체계가 다르다고 본다.
# 형식이 맞는 범위 밖 업종(unknown_category, 실파일의 대부분)은 세지 않는다.
MAX_INVALID_SHARE_FIRST_LOAD = 0.5


def _check_first_amenity_load(
    previous: Mapping[str, int],
    incoming: Mapping[str, int],
    dropped: Counter,
    parsed: int,
    allow_empty_category: bool,
) -> None:
    """첫 적재는 행 수 급감 가드(before=0)가 없다. 코드 체계가 다른 파일을 0행으로 커밋하지 않게
    여기서 멈춘다. 0행 카테고리는 점수에서 inactive로 빠지므로 매번 경고한다. 첫 적재에서 0행으로
    기록되면 그 카테고리는 다음 적재부터 가드가 지키지 못하므로 명시적으로 허용할 때만 쓴다."""
    if empty := [u for u, n in incoming.items() if n == 0]:
        logger.warning("%s: 들어온 행이 0인 카테고리 — %s", SBIZ_SOURCE, ", ".join(empty))
    if previous:
        return
    if not sum(incoming.values()):
        raise ValueError(f"{SBIZ_SOURCE}: 첫 적재인데 들어온 행이 없다 — {dict(dropped)}")
    invalid = dropped.get("invalid_code", 0)
    if invalid / parsed > MAX_INVALID_SHARE_FIRST_LOAD:
        raise ValueError(
            f"{SBIZ_SOURCE}: 첫 적재인데 invalid_code {invalid}/{parsed}"
            f"({invalid / parsed:.0%})가 {MAX_INVALID_SHARE_FIRST_LOAD:.0%}를 넘는다."
            " 업종코드 체계를 확인한다"
        )
    if empty and not allow_empty_category:
        raise ValueError(
            f"{SBIZ_SOURCE}: 첫 적재인데 들어온 행이 0인 카테고리가 있다 — {', '.join(empty)}."
            " 원본을 확인하고, 정말 없으면 --allow-empty-category로 다시 적재한다"
        )


def _load(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    source: str,
    table: str,
    parse: Callable[[bytes], tuple[list[PointRow], dict[str, int]]],
    max_drop_share: float,
    allow_empty_category: bool = False,
    *,
    units: tuple[str, ...] | None = None,
    snapshot_data: tuple[dict[str, Any], dict[str, bytes]] | None = None,
    snapshot_sha256: str | None = None,
) -> PointLoadResult:
    """한 트랜잭션으로 교체 단위를 쓴다. 열린 트랜잭션 없이 부르면(CLI·Lambda) 보류가 있어도
    교체 단위는 커밋된 뒤 LoadHeldError가 난다. 호출자 트랜잭션 안이면 커밋은 호출자 몫이다."""
    if not 0 <= max_drop_share <= 1:
        raise ValueError(f"max_drop_share는 0~1이어야 한다: {max_drop_share}")
    manifest, files = read_snapshot(snapshot_dir) if snapshot_data is None else snapshot_data
    if manifest["source"] != source:
        raise ValueError(f"스냅샷 출처 {manifest['source']!r}가 {source!r}가 아니다")
    base_date = date.fromisoformat(manifest["base_date"])
    rows, dropped = [], Counter()
    for raw in files.values():
        part, part_dropped = parse(raw)
        rows += part
        dropped.update(part_dropped)
    rows, duplicates = _dedupe(rows)
    if duplicates:
        dropped["duplicate_id"] += duplicates
    parsed = len(rows) + sum(dropped.values())

    target = _TARGETS[table]
    unit_of = (lambda c: c) if table == "amenity" else (lambda c: "all")
    snapshot = "/".join(snapshot_dir.resolve().parts[-3:])
    collected = None
    with conn.transaction():
        previous_hira = None
        if source in HIRA_CATEGORIES:
            collected = date.fromisoformat(manifest["collected"])
            snapshot = f"raw/{source}/{collected.isoformat()}"
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (source,))
            previous_snapshot_row = conn.execute(
                "SELECT snapshot, snapshot_collected, snapshot_sha256, row_count,"
                " citywide_verified FROM load_unit"
                " WHERE source = %s AND unit = %s",
                (source, HIRA_CATEGORIES[source]),
            ).fetchone()
            if previous_snapshot_row is not None:
                previous_snapshot, previous_date, previous_sha256, previous_count, citywide = (
                    previous_snapshot_row
                )
                if previous_date is None:
                    previous_date = date.fromisoformat(previous_snapshot.rsplit("/", 1)[-1])
                if collected < previous_date:
                    raise ValueError(f"{source}: 마지막 적재보다 이전 스냅샷이다: {collected}")
                if collected == previous_date:
                    if previous_sha256 is not None and snapshot_sha256 != previous_sha256:
                        raise ValueError(
                            f"{source}: 같은 수집일 {collected}의 원본 내용이 달라졌다"
                        )
                    previous_hira = (previous_sha256, previous_count, citywide)

        has_dongs = conn.execute("SELECT EXISTS (SELECT 1 FROM adm_dong)").fetchone()
        if has_dongs is None:
            raise RuntimeError("adm_dong 존재 확인 쿼리가 행을 돌려주지 않았다")
        if not has_dongs[0]:
            raise ValueError("adm_dong이 비어 있어 서울 경계를 판정할 수 없다")
        conn.execute("DROP TABLE IF EXISTS pg_temp.s3_stage")
        conn.execute(
            "CREATE TEMP TABLE s3_stage (source_id text, category text, unit text, name text,"
            " geom geometry(Point, 4326)) ON COMMIT DROP"
        )
        conn.execute(
            "INSERT INTO s3_stage SELECT i, c, u, n, ST_SetSRID(ST_MakePoint(x, y), 4326)"
            " FROM unnest(%s::text[], %s::text[], %s::text[], %s::text[], %s::float8[],"
            " %s::float8[]) AS r(i, c, u, n, x, y)",
            [
                [r.source_id for r in rows],
                [r.category for r in rows],
                [unit_of(r.category) for r in rows],
                [r.name for r in rows],
                [r.lon for r in rows],
                [r.lat for r in rows],
            ],
        )
        # 서울 경계 = adm_dong 폴리곤의 합. 인덱스를 타도록 합집합 대신 EXISTS로 판정한다.
        outside = conn.execute(
            "DELETE FROM s3_stage s WHERE NOT EXISTS"
            " (SELECT 1 FROM adm_dong d WHERE ST_Intersects(d.geom, s.geom))"
        ).rowcount
        if outside:
            dropped["outside_seoul"] += outside

        # 의도한 범위 제외를 오류율에서 뺀다. 심평원 원천은 전국 응답도 허용한다.
        scope_exclusions = {"unknown_category"}
        if source in HIRA_CATEGORIES:
            scope_exclusions.add("outside_seoul")
        lost = sum(n for reason, n in dropped.items() if reason not in scope_exclusions)
        in_scope = len(rows) - outside + lost
        if in_scope and lost / in_scope > max_drop_share:
            raise ValueError(
                f"{source}: 버린 행 {lost}/{in_scope}({lost / in_scope:.1%})가 한도"
                f" {max_drop_share:.0%}를 넘어 아무것도 쓰지 않았다 — {dict(dropped)}"
            )

        if source in HIRA_CATEGORIES:
            district_count, missing = fetch_one(
                conn,
                """
                WITH districts AS (SELECT DISTINCT sgg_cd5 FROM adm_dong),
                covered AS (
                  SELECT DISTINCT d.sgg_cd5 FROM adm_dong d
                  JOIN s3_stage s ON ST_Intersects(d.geom, s.geom)
                )
                SELECT (SELECT count(*) FROM districts),
                       ARRAY(SELECT sgg_cd5 FROM districts EXCEPT SELECT sgg_cd5 FROM covered
                             ORDER BY 1)
                """,
            )
            if district_count != HIRA_EXPECTED_DISTRICTS:
                raise ValueError(f"{source}: 서울 {HIRA_EXPECTED_DISTRICTS}개 구의 경계가 필요하다")
            if missing:
                raise ValueError(
                    f"{source}: 서울 전체가 포함되지 않았다. 시설이 없는 구: {', '.join(missing)}"
                )

        if previous_hira is not None:
            previous_sha256, previous_count, citywide = previous_hira
            category = HIRA_CATEGORIES[source]
            if previous_sha256 is None:
                # 원본 해시가 없는 기존 적재는 승인된 시설 전체가 같을 때만 해시를 기록한다.
                (unchanged,) = fetch_one(
                    conn,
                    """
                    SELECT NOT EXISTS (
                      SELECT 1 FROM s3_stage s
                      FULL JOIN (SELECT * FROM amenity WHERE source = %s) a USING (source_id)
                      WHERE ROW(s.source_id, s.category, s.name, ST_AsEWKB(s.geom), %s::date)
                        IS DISTINCT FROM
                        ROW(a.source_id, a.category, a.name, ST_AsEWKB(a.geom), a.base_date)
                    )
                    """,
                    (source, base_date),
                )
                if not unchanged:
                    raise ValueError(f"{source}: 같은 수집일 {collected}의 원본 내용이 달라졌다")
            if previous_sha256 is None or not citywide:
                conn.execute(
                    "UPDATE load_unit SET snapshot_collected = %s, snapshot_sha256 = %s,"
                    " citywide_verified = true"
                    " WHERE source = %s AND unit = %s",
                    (collected, snapshot_sha256, source, category),
                )
            return PointLoadResult(source, {category: previous_count}, [], dict(dropped))

        incoming = dict.fromkeys(
            target["units"] if units is None else units,
            0,
        )
        incoming |= dict(conn.execute("SELECT unit, count(*) FROM s3_stage GROUP BY unit"))
        # 직전 값이 아니라 최고 값과 비교한다(1000 → 501 → 251처럼 조금씩 줄어드는 적재를 막는다).
        # greatest는 NULL을 건너뛴다(high-water 열이 생기기 전 행). rent.py와 같다.
        previous = dict(
            conn.execute(
                "SELECT unit, greatest(row_count, max_row_count) FROM load_unit WHERE source = %s",
                (source,),
            ).fetchall()
        )

        if units is not None:
            previous = {unit: count for unit, count in previous.items() if unit in units}

        if source == SBIZ_SOURCE:
            _check_first_amenity_load(previous, incoming, dropped, parsed, allow_empty_category)
        elif source in HIRA_CATEGORIES and not sum(incoming.values()):
            raise ValueError(f"{source}: 유효한 시설이 없다")

        plan = plan_unit_replacements(previous, incoming)
        params = {"source": source, "units": plan.replace, "base_date": base_date}
        # 보류 단위의 행은 쓰지 않는다. 지우기·넣기 모두 남은 s3_stage만 본다.
        conn.execute("DELETE FROM s3_stage WHERE NOT (unit = ANY(%(units)s))", params)
        conn.execute(target["delete"], params)
        conn.execute(target["insert"], params)

        checksums = dict(conn.execute(target["checksum"], params).fetchall())
        for unit in plan.replace:
            conn.execute(
                "INSERT INTO load_unit (source, unit, row_count, max_row_count, checksum, snapshot,"
                " snapshot_collected, snapshot_sha256, citywide_verified)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (source, unit) DO UPDATE SET row_count = EXCLUDED.row_count,"
                " max_row_count = greatest(load_unit.max_row_count, load_unit.row_count,"
                " EXCLUDED.row_count),"
                " checksum = EXCLUDED.checksum, snapshot = EXCLUDED.snapshot,"
                " snapshot_collected = EXCLUDED.snapshot_collected,"
                " snapshot_sha256 = EXCLUDED.snapshot_sha256,"
                " citywide_verified = EXCLUDED.citywide_verified, loaded_at = now()",
                (
                    source,
                    unit,
                    incoming[unit],
                    incoming[unit],
                    checksums.get(unit, ""),
                    snapshot,
                    collected,
                    snapshot_sha256,
                    source in HIRA_CATEGORIES,
                ),
            )

    result = PointLoadResult(
        source=source,
        loaded={u: incoming[u] for u in plan.replace},
        held=plan.held,
        dropped=dict(dropped),
    )
    logger.info("%s loaded: %s", source, result)
    if plan.held:
        # 교체 단위는 위 블록에서 커밋됐다. 보류 단위는 사람이 보도록 호출자까지 실패로 올린다.
        detail = ", ".join(f"{u} {previous.get(u, 0)}→{incoming[u]}" for u in plan.held)
        raise LoadHeldError(f"{source}: 행 수가 급감해 교체하지 않은 단위 — {detail}")
    return result


def load_amenity(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    *,
    max_drop_share: float = MAX_DROP_SHARE,
    allow_empty_category: bool = False,
) -> PointLoadResult:
    return _load(
        conn,
        snapshot_dir,
        SBIZ_SOURCE,
        "amenity",
        parse_sbiz,
        max_drop_share,
        allow_empty_category,
    )


def load_bus_stops(
    conn: psycopg.Connection, snapshot_dir: Path, *, max_drop_share: float = MAX_DROP_SHARE
) -> PointLoadResult:
    return _load(conn, snapshot_dir, BUS_FILE_SOURCE, "bus_stop", parse_bus_stops, max_drop_share)


def _hira_page(raw: bytes) -> tuple[int, int, int, list[ET.Element]]:
    text = raw.decode("utf-8-sig")

    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("허용되지 않은 XML 선언")

    root = ET.fromstring(text)  # noqa: S314

    if root.findtext("header/resultCode") not in {"00", "0"}:
        raise ValueError("심평원 API 오류")

    fields = [
        root.findtext(f"body/{name}", "").strip() for name in ("totalCount", "pageNo", "numOfRows")
    ]
    if any(not value.isascii() or not value.isdecimal() for value in fields):
        raise ValueError("심평원 totalCount, pageNo, numOfRows는 양의 정수여야 한다")
    total, page, page_size = map(int, fields)
    if min(total, page, page_size) <= 0:
        raise ValueError("심평원 totalCount, pageNo, numOfRows는 양의 정수여야 한다")

    items = root.findall("body/items/item")
    expected_rows = min(page_size, total - (page - 1) * page_size)
    if expected_rows <= 0 or len(items) != expected_rows:
        raise ValueError(f"심평원 {page}페이지 원본 행 수 불일치")
    return total, page, page_size, items


def parse_hira(raw: bytes, category: str) -> tuple[list[PointRow], dict[str, int]]:
    _, _, _, items = _hira_page(raw)

    rows = []
    dropped = Counter()

    for item in items:
        if category == "clinic":
            kind = item.findtext("clCd", "").strip()

            if kind in HIRA_EXCLUDED_TYPES:
                dropped["unknown_category"] += 1
                continue

            if kind not in HIRA_HOSPITAL_TYPES:
                raise ValueError(f"알 수 없는 병원 유형: {kind}")

        identifier = item.findtext("ykiho", "").strip()
        name = item.findtext("yadmNm", "").strip()

        if not identifier or not name:
            dropped["bad_row"] += 1
            continue

        point = _point(
            {
                "id": identifier,
                "name": name,
                "lon": item.findtext("XPos", ""),
                "lat": item.findtext("YPos", ""),
            },
            category,
        )

        if point is None:
            dropped["bad_coord"] += 1
            continue

        rows.append(point)

    return rows, dict(dropped)


def load_hira(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    *,
    max_drop_share: float = MAX_DROP_SHARE,
) -> PointLoadResult:
    manifest, files = read_snapshot(snapshot_dir)
    source = manifest["source"]

    if source not in HIRA_CATEGORIES:
        raise ValueError("지원하지 않는 심평원 출처")

    category = HIRA_CATEGORIES[source]

    pages: dict[int, str] = {}
    metadata = set()
    facility_ids: set[str] = set()
    count = 0

    for name, raw in files.items():
        total, page, page_size, items = _hira_page(raw)
        if page in pages:
            raise ValueError(f"심평원 pageNo 중복: {page}")
        pages[page] = name
        metadata.add((total, page_size))
        count += len(items)
        for item in items:
            identifier = (item.findtext("ykiho") or "").strip()
            if not identifier:
                raise ValueError("심평원 스냅샷에 시설 ID가 없는 행이 있다")
            if identifier in facility_ids:
                raise ValueError("심평원 스냅샷에 시설 ID 중복이 있다")
            facility_ids.add(identifier)

    if len(metadata) != 1:
        raise ValueError("심평원 페이지의 totalCount 또는 numOfRows가 일치하지 않는다")
    ((total, page_size),) = metadata
    expected_pages = (total + page_size - 1) // page_size
    if count != total or count != manifest["row_count"] or len(pages) != expected_pages:
        raise ValueError("심평원 원본 행 수 불일치")

    names = [pages[page] for page in sorted(pages)]
    snapshot_sha256 = hashlib.sha256(
        "\n".join([manifest["base_date"], *(manifest["files"][name] for name in names)]).encode()
    ).hexdigest()

    return _load(
        conn,
        snapshot_dir,
        source,
        "amenity",
        lambda raw: parse_hira(raw, category),
        max_drop_share,
        units=(category,),
        snapshot_data=(manifest, {name: files[name] for name in names}),
        snapshot_sha256=snapshot_sha256,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.data.amenity")
    parser.add_argument("cmd", choices=["load-amenity", "load-bus"])
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--max-drop-share", type=float, default=MAX_DROP_SHARE)
    # 첫 amenity 적재에서 0행 카테고리를 허용한다(원본을 확인한 뒤에만).
    parser.add_argument("--allow-empty-category", action="store_true")
    args = parser.parse_args(argv)
    try:
        with psycopg.connect(database_url()) as conn:
            if args.cmd == "load-amenity":
                load_amenity(
                    conn,
                    args.snapshot,
                    max_drop_share=args.max_drop_share,
                    allow_empty_category=args.allow_empty_category,
                )
            else:
                load_bus_stops(conn, args.snapshot, max_drop_share=args.max_drop_share)
    except LoadHeldError as err:
        # 나머지 단위는 커밋됐다. 스케줄 잡이 성공처럼 보이지 않게 실패로 끝낸다(rent.py와 같다).
        logger.error("%s", err)
        raise SystemExit(1) from err


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
