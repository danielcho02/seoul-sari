"""행정동 경계(vuski/admdongkor ver20260701) 수집·적재·지도용 내보내기 (S1a).

uv run python -m sari.data.adm_dong fetch                # raw/admdongkor/<오늘>/ 스냅샷
uv run python -m sari.data.adm_dong load <스냅샷 폴더>   # adm_dong 적재(멱등)
uv run python -m sari.data.adm_dong export-map           # 프런트용 단순화 GeoJSON
"""

import argparse
import json
import logging
import re
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import psycopg

from sari.data.snapshot import read_snapshot, write_snapshot
from sari.db.env import database_url
from sari.db.rows import fetch_one

logger = logging.getLogger(__name__)

SOURCE = "admdongkor"
BASE_DATE = "2026-07-01"  # CLAUDE.md 데이터 규칙 3: 행정동 코드·경계 기준일 고정
BOUNDARY_FILE = "HangJeongDong_ver20260701.geojson"
# master는 바뀔 수 있으므로 ver20260701을 마지막으로 바꾼 커밋에 고정한다.
SOURCE_COMMIT = "7360288277dfd12d74e54b959c59bdd66f852e3a"
SOURCE_URL = (
    f"https://raw.githubusercontent.com/vuski/admdongkor/{SOURCE_COMMIT}/ver20260701/"
    + BOUNDARY_FILE
)
EXPECTED_DONGS = 427
EXPECTED_GU = 25
ATTRIBUTION = (
    "행정동 경계: vuski/admdongkor ver20260701 (CC BY 4.0), "
    "원자료 통계청 SGIS 행정구역 경계(공공누리 제1유형)"
)
REPO_ROOT = Path(__file__).resolve().parents[3]
MAP_OUT = REPO_ROOT / "frontend" / "public" / "data" / "adm_dong_20260701.geojson"
MAP_TOLERANCE_DEG = 0.0001  # 약 10m. 동 경계 판별에는 충분하고 1MB 목표를 맞춘다.

_ADM_CD10 = re.compile(r"^11\d{8}$")
_ADM_CD8 = re.compile(r"^\d{8}$")
_SGG = re.compile(r"^11\d{3}$")


class LoadHeldError(RuntimeError):
    """행 수가 직전 적재보다 급감해 교체하지 않았다(kikmix 등 건수가 변하는 적재기용)."""


@dataclass(frozen=True)
class DongRow:
    adm_cd10: str
    adm_cd8: str
    sgg_cd5: str
    gu_name: str
    dong_name: str
    geometry: str  # GeoJSON 문자열


@dataclass(frozen=True)
class LoadResult:
    rows: int
    gu_count: int
    repaired: int
    checksum: str


def parse_seoul_dongs(raw: bytes) -> list[DongRow]:
    rows = []
    for feature in json.loads(raw)["features"]:
        props = feature["properties"]
        if props.get("sido") != "11":
            continue
        code10, code8, sgg = props["adm_cd2"], props["adm_cd"], props["sgg"]
        if not (_ADM_CD10.match(code10) and _ADM_CD8.match(code8) and _SGG.match(sgg)):
            raise ValueError(f"코드 형식 오류: adm_cd2={code10!r} adm_cd={code8!r} sgg={sgg!r}")
        rows.append(
            DongRow(
                adm_cd10=code10,
                adm_cd8=code8,
                sgg_cd5=sgg,
                gu_name=props["sggnm"],
                dong_name=props["adm_nm"].split()[-1],
                geometry=json.dumps(feature["geometry"]),
            )
        )
    return rows


def _row_values(r: DongRow) -> tuple[str, str, str, str, str]:
    return (r.adm_cd10, r.adm_cd8, r.sgg_cd5, r.gu_name, r.dong_name)


_UPSERT = """
INSERT INTO adm_dong
  (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom, rep_point, code_base_date)
SELECT %s, %s, %s, %s, %s, g, ST_PointOnSurface(g), %s
FROM (SELECT ST_Multi(ST_CollectionExtract(
        ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)), 3)) AS g) s
ON CONFLICT (adm_cd10) DO UPDATE SET
  adm_cd8 = EXCLUDED.adm_cd8,
  sgg_cd5 = EXCLUDED.sgg_cd5,
  gu_name = EXCLUDED.gu_name,
  dong_name = EXCLUDED.dong_name,
  geom = EXCLUDED.geom,
  code_base_date = EXCLUDED.code_base_date,
  rep_point = CASE WHEN adm_dong.rep_point_source = 'point_on_surface'
                   THEN EXCLUDED.rep_point ELSE adm_dong.rep_point END
"""

_CHECKSUM = """
SELECT md5(string_agg(
  adm_cd10 || adm_cd8 || sgg_cd5 || gu_name || dong_name || encode(ST_AsEWKB(geom), 'hex'),
  ',' ORDER BY adm_cd10))
FROM adm_dong
"""


_GEOMETRY_CHECK = """
SELECT count(*) FILTER (WHERE NOT ST_IsValid(g)),
       count(*) FILTER (WHERE ST_IsEmpty(ST_CollectionExtract(ST_MakeValid(g), 3)))
FROM (SELECT ST_GeomFromGeoJSON(t) AS g FROM unnest(%s::text[]) AS t) s
"""


# 서울 전체를 넉넉히 감싸는 경위도 범위. ST_SetSRID(4326)는 입력 CRS를 덮어쓰므로
# 투영좌표(미터)가 들어와도 "유효한" 폴리곤이 된다. 범위로 잡는다.
SEOUL_EXTENT = (126.7, 37.4, 127.3, 37.75)  # 경도 최소, 위도 최소, 경도 최대, 위도 최대


def _check_loaded(conn: psycopg.Connection, expected_rows: int) -> None:
    rows, invalid, outside, in_seoul = fetch_one(
        conn,
        "SELECT count(*), count(*) FILTER (WHERE NOT ST_IsValid(geom)),"
        " count(*) FILTER (WHERE NOT ST_Intersects(geom, rep_point)),"
        " ST_CoveredBy(ST_Extent(geom)::geometry, ST_MakeEnvelope(%s, %s, %s, %s))"
        " FROM adm_dong",
        SEOUL_EXTENT,
    )
    if rows != expected_rows:
        raise ValueError(f"적재 후 행 수 {rows}가 {expected_rows}와 다르다")
    if invalid:
        raise ValueError(f"보정 후에도 유효하지 않은 경계 {invalid}개")
    if outside:
        raise ValueError(f"대표점이 경계 밖에 있는 행정동 {outside}개(옮긴 대표점을 다시 확인)")
    if not in_seoul:
        raise ValueError(f"경계가 서울 범위 {SEOUL_EXTENT} 밖에 있다(입력 좌표계가 WGS84인지 확인)")


def load_adm_dong(
    conn: psycopg.Connection,
    snapshot_dir: Path,
    expected_dongs: int = EXPECTED_DONGS,
    expected_gu: int = EXPECTED_GU,
) -> LoadResult:
    manifest, files = read_snapshot(snapshot_dir)
    if manifest["base_date"] != BASE_DATE:
        raise ValueError(f"기준일이 {BASE_DATE}가 아니다: {manifest['base_date']}")
    rows = parse_seoul_dongs(files[BOUNDARY_FILE])
    gu_count = len({r.sgg_cd5 for r in rows})
    if len({r.adm_cd10 for r in rows}) != len(rows) or len({r.adm_cd8 for r in rows}) != len(rows):
        raise ValueError("행정동 코드 중복이 있다")
    if len(rows) != expected_dongs or gu_count != expected_gu:
        raise ValueError(
            f"행정동 수 {len(rows)}·구 수 {gu_count}가 "
            f"기대값 {expected_dongs}·{expected_gu}와 다르다"
        )

    snapshot = "/".join(snapshot_dir.resolve().parts[-3:])
    with conn.transaction():
        # 행 수 급감 가드는 두지 않는다: 위의 "정확히 427개" 검사가 유일하고 더 강한 방어다.
        geometries = [r.geometry for r in rows]
        repaired, empty = fetch_one(conn, _GEOMETRY_CHECK, (geometries,))
        if empty:
            raise ValueError(f"보정하면 빈 경계가 되는 행정동 {empty}개")

        codes = [r.adm_cd10 for r in rows]
        orphans = conn.execute(
            "SELECT DISTINCT adm_cd10 FROM adm_beop_map WHERE NOT (adm_cd10 = ANY(%s))", (codes,)
        ).fetchall()
        if orphans:
            names = ", ".join(o[0] for o in orphans)
            raise ValueError(f"사라지는 행정동이 adm_beop_map에 남아 있다: {names}")
        # 코드가 바뀐 동(같은 adm_cd8)이 UNIQUE에 걸리지 않게 먼저 지운다.
        conn.execute("DELETE FROM adm_dong WHERE NOT (adm_cd10 = ANY(%s))", (codes,))
        with conn.cursor() as cur:
            cur.executemany(
                _UPSERT,
                [(*_row_values(r), BASE_DATE, r.geometry) for r in rows],
            )
        _check_loaded(conn, len(rows))
        (checksum,) = fetch_one(conn, _CHECKSUM)
        conn.execute(
            "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
            " VALUES (%s, %s, %s, %s, %s)"
            " ON CONFLICT (source, unit) DO UPDATE SET row_count = EXCLUDED.row_count,"
            " checksum = EXCLUDED.checksum, snapshot = EXCLUDED.snapshot, loaded_at = now()",
            (SOURCE, BASE_DATE, len(rows), checksum, snapshot),
        )
    result = LoadResult(rows=len(rows), gu_count=gu_count, repaired=repaired, checksum=checksum)
    logger.info("adm_dong loaded: %s", result)
    return result


def export_map(
    conn: psycopg.Connection,
    tolerance: float = MAP_TOLERANCE_DEG,
    expected_dongs: int = EXPECTED_DONGS,
) -> dict[str, Any]:
    # 적재 전에 내보내면 "features": null 지도가 조용히 써진다.
    (count,) = fetch_one(conn, "SELECT count(*) FROM adm_dong")
    if count != expected_dongs:
        raise ValueError(f"행정동 수 {count}가 기대값 {expected_dongs}와 다르다")
    (collection,) = fetch_one(
        conn,
        """
        SELECT json_build_object(
          'type', 'FeatureCollection',
          'attribution', %s::text,
          'base_date', %s::text,
          'features', json_agg(json_build_object(
            'type', 'Feature',
            'properties', json_build_object(
              'adm_cd10', adm_cd10, 'name', gu_name || ' ' || dong_name),
            'geometry', ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, %s), 5)::json
          ) ORDER BY adm_cd10))
        FROM adm_dong
        """,
        (ATTRIBUTION, BASE_DATE, tolerance),
    )
    return collection


def fetch(root: Path, today: date) -> Path:
    # 고정 https URL만 연다.
    with urllib.request.urlopen(SOURCE_URL, timeout=120) as res:  # noqa: S310
        raw = res.read()
    count = len(json.loads(raw)["features"])
    return write_snapshot(
        root,
        SOURCE,
        today,
        {BOUNDARY_FILE: raw},
        source_url=SOURCE_URL,
        base_date=BASE_DATE,
        row_count=count,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.data.adm_dong")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_fetch = sub.add_parser("fetch")
    p_fetch.add_argument("--root", type=Path, default=REPO_ROOT / "data")
    p_load = sub.add_parser("load")
    p_load.add_argument("snapshot", type=Path)
    p_map = sub.add_parser("export-map")
    p_map.add_argument("--out", type=Path, default=MAP_OUT)
    args = parser.parse_args(argv)

    if args.cmd == "fetch":
        logger.info("snapshot written: %s", fetch(args.root, date.today()))
        return
    with psycopg.connect(database_url()) as conn:
        if args.cmd == "load":
            load_adm_dong(conn, args.snapshot)
        else:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps(export_map(conn), ensure_ascii=False, separators=(",", ":"))
            args.out.write_text(text, encoding="utf-8")
            logger.info("map written: %s (%d bytes)", args.out, len(text.encode()))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
