"""편의시설(소상공인 상가정보 15083033)·버스정류소(OA-15067) 스냅샷 적재 (S3).

uv run python -m sari.data.amenity load-amenity <스냅샷 폴더>   # amenity 적재(멱등)
uv run python -m sari.data.amenity load-bus <스냅샷 폴더>       # bus_stop 적재(멱등)

원본 파일은 손으로(국내 PC) 받아 sari.data.snapshot.write_snapshot으로 raw/에 둔다.
좌표가 없거나 서울 경계(adm_dong 폴리곤 합) 밖인 점은 버리고 사유별 건수를 돌려준다.
"""

import argparse
import csv
import io
import logging
import math
import os
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import psycopg

from sari.data.guard import plan_unit_replacements
from sari.data.snapshot import read_snapshot

logger = logging.getLogger(__name__)

SBIZ_SOURCE = "sbiz_store"  # 소상공인시장진흥공단 상가(상권)정보 파일(15083033)
BUS_FILE_SOURCE = "seoul_bus_stop"  # 서울시 버스정류소 위치정보(OA-15067)

CATEGORIES = ("convenience_store", "supermarket", "cafe", "restaurant", "clinic", "pharmacy")

# 2023년 개편 상권업종분류(대 10·중 75·소 247, 소분류 6자리 "영문 1 + 숫자 5").
# 개편 전 코드(예: Q01A01)는 무효라 어느 카테고리에도 걸리지 않는다.
# 근거: 소상공인시장진흥공단 상가(상권)정보 업종코드(data.go.kr 15067631).
_BY_SUBCLASS = {
    "G20405": "convenience_store",  # 편의점
    "G20404": "supermarket",  # 슈퍼마켓
    "I21201": "cafe",  # 카페
    "G21501": "pharmacy",  # 약국
    "Q10105": None,  # 요양병원: 생활 편의 병·의원이 아니다
}
_BY_MIDCLASS = {
    # 한식·중식·일식·서양식·동남아·기타 외국식·구내식당/뷔페·간이(빵·분식·치킨 등).
    # 주점(I211)은 뺀다.
    **dict.fromkeys(("I201", "I202", "I203", "I204", "I205", "I206", "I207", "I210"), "restaurant"),
    "Q101": "clinic",  # 병원
    "Q102": "clinic",  # 의원(치과·한의원 포함)
}


def category_of(code: str) -> str | None:
    code = code.strip()
    if len(code) != 6 or not (code[0].isascii() and code[0].isalpha() and code[1:].isdigit()):
        return None
    if code in _BY_SUBCLASS:
        return _BY_SUBCLASS[code]
    return _BY_MIDCLASS.get(code[:4])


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
    loaded: dict[str, int]  # 교체한 단위 → 행 수
    held: list[str]  # 행 수 급감으로 교체하지 않은 단위
    dropped: dict[str, int]  # 사유 → 버린 건수


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp949")  # 공공데이터 CSV는 cp949인 경우가 많다


def _parse_csv(
    raw: bytes, columns: Mapping[str, str], category: str | None = None
) -> tuple[list[PointRow], dict[str, int]]:
    """columns: 필드 → CSV 머리글(공백 무시). category가 없으면 'code' 열로 분류한다."""
    reader = csv.reader(io.StringIO(_decode(raw)))
    header = [h.replace(" ", "") for h in next(reader, [])]
    index = {}
    for field, name in columns.items():
        if name.replace(" ", "") not in header:
            raise ValueError(f"CSV에 '{name}' 열이 없다")
        index[field] = header.index(name.replace(" ", ""))

    rows, dropped, seen = [], Counter(), set()
    for rec in reader:
        if not rec:
            continue
        cat = category or category_of(rec[index["code"]])
        if cat is None:
            dropped["unknown_category"] += 1
            continue
        try:
            lon, lat = float(rec[index["lon"]]), float(rec[index["lat"]])
        except ValueError:
            dropped["bad_coord"] += 1
            continue
        if not (math.isfinite(lon) and math.isfinite(lat)):
            dropped["bad_coord"] += 1
            continue
        source_id = rec[index["id"]].strip()
        if source_id in seen:
            dropped["duplicate_id"] += 1
            continue
        seen.add(source_id)
        rows.append(PointRow(source_id, cat, rec[index["name"]].strip(), lon, lat))
    return rows, dict(dropped)


def parse_sbiz(raw: bytes) -> tuple[list[PointRow], dict[str, int]]:
    columns = {"id": "상가업소번호", "name": "상호명", "code": "상권업종소분류코드"}
    return _parse_csv(raw, columns | {"lon": "경도", "lat": "위도"})


def parse_bus_stops(raw: bytes) -> tuple[list[PointRow], dict[str, int]]:
    # shortcut: 머리글은 열린데이터광장 미리보기 기준(노드 ID·정류소명·X좌표·Y좌표).
    # 첫 실파일에서 확인한다.
    columns = {"id": "노드 ID", "name": "정류소명", "lon": "X좌표", "lat": "Y좌표"}
    return _parse_csv(raw, columns, category="bus_stop")


# 대상 테이블별 SQL. 단위(unit)는 amenity=카테고리, bus_stop=전체('all').
_TARGETS = {
    "amenity": {
        "units": CATEGORIES,
        "delete": "DELETE FROM amenity WHERE source = %(source)s AND category = ANY(%(units)s)",
        "insert": "INSERT INTO amenity (source, source_id, category, name, geom, base_date)"
        " SELECT %(source)s, source_id, category, name, geom, %(base_date)s FROM s3_stage"
        " WHERE category = ANY(%(units)s)",
        "checksum": "SELECT category, md5(string_agg(source_id || name || ST_AsText(geom), ','"
        " ORDER BY source_id)) FROM amenity WHERE source = %(source)s GROUP BY category",
    },
    "bus_stop": {
        "units": ("all",),
        "delete": "DELETE FROM bus_stop WHERE 'all' = ANY(%(units)s)",
        "insert": "INSERT INTO bus_stop (id, name, geom, base_date)"
        " SELECT source_id, name, geom, %(base_date)s FROM s3_stage WHERE 'all' = ANY(%(units)s)",
        "checksum": "SELECT 'all', md5(string_agg(id || name || ST_AsText(geom), ','"
        " ORDER BY id)) FROM bus_stop",
    },
}


def _load(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    source: str,
    table: str,
    parse: Callable[[bytes], tuple[list[PointRow], dict[str, int]]],
) -> PointLoadResult:
    manifest, files = read_snapshot(snapshot_dir)
    if manifest["source"] != source:
        raise ValueError(f"스냅샷 출처 {manifest['source']!r}가 {source!r}가 아니다")
    rows, dropped = [], Counter()
    for raw in files.values():
        part, part_dropped = parse(raw)
        rows += part
        dropped.update(part_dropped)

    target = _TARGETS[table]
    snapshot = "/".join(snapshot_dir.resolve().parts[-3:])
    with conn.transaction():
        if not conn.execute("SELECT EXISTS (SELECT 1 FROM adm_dong)").fetchone()[0]:
            raise ValueError("adm_dong이 비어 있어 서울 경계를 판정할 수 없다")
        conn.execute("DROP TABLE IF EXISTS pg_temp.s3_stage")
        conn.execute(
            "CREATE TEMP TABLE s3_stage (source_id text, category text, name text,"
            " geom geometry(Point, 4326)) ON COMMIT DROP"
        )
        conn.execute(
            "INSERT INTO s3_stage SELECT i, c, n, ST_SetSRID(ST_MakePoint(x, y), 4326)"
            " FROM unnest(%s::text[], %s::text[], %s::text[], %s::float8[], %s::float8[])"
            " AS u(i, c, n, x, y)",
            [
                [r.source_id for r in rows],
                [r.category for r in rows],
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

        unit_of = (lambda c: c) if table == "amenity" else (lambda c: "all")
        incoming = dict.fromkeys(target["units"], 0)
        for (category,) in conn.execute("SELECT category FROM s3_stage").fetchall():
            incoming[unit_of(category)] += 1
        previous = dict(
            conn.execute(
                "SELECT unit, row_count FROM load_unit WHERE source = %s", (source,)
            ).fetchall()
        )
        plan = plan_unit_replacements(previous, incoming)
        params = {"source": source, "units": plan.replace, "base_date": manifest["base_date"]}
        conn.execute(target["delete"], params)
        conn.execute(target["insert"], params)

        checksums = dict(conn.execute(target["checksum"], params).fetchall())
        for unit in plan.replace:
            conn.execute(
                "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
                " VALUES (%s, %s, %s, %s, %s)"
                " ON CONFLICT (source, unit) DO UPDATE SET row_count = EXCLUDED.row_count,"
                " checksum = EXCLUDED.checksum, snapshot = EXCLUDED.snapshot, loaded_at = now()",
                (source, unit, incoming[unit], checksums.get(unit, ""), snapshot),
            )

    result = PointLoadResult(
        source=source,
        loaded={u: incoming[u] for u in plan.replace},
        held=plan.held,
        dropped=dict(dropped),
    )
    if plan.held:
        logger.warning("%s: 행 수 급감으로 교체하지 않은 단위 %s", source, plan.held)
    logger.info("%s loaded: %s", source, result)
    return result


def load_amenity(conn: psycopg.Connection, snapshot_dir: Path) -> PointLoadResult:
    return _load(conn, snapshot_dir, SBIZ_SOURCE, "amenity", parse_sbiz)


def load_bus_stops(conn: psycopg.Connection, snapshot_dir: Path) -> PointLoadResult:
    return _load(conn, snapshot_dir, BUS_FILE_SOURCE, "bus_stop", parse_bus_stops)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.data.amenity")
    parser.add_argument("cmd", choices=["load-amenity", "load-bus"])
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args(argv)
    load = load_amenity if args.cmd == "load-amenity" else load_bus_stops
    with psycopg.connect(os.environ.get("DATABASE_URL", "")) as conn:
        load(conn, args.snapshot)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
