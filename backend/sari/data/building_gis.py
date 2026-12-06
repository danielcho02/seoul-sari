"""D1 추가 좌표 원천: GIS건물통합정보 공동주택 PNU 직접 매칭.

공공데이터포털 15083092.
docs/research/apt-coordinate-investigation/05, 06, 07의
검증된 공동주택 선택·도형·대표점 검사 방식을 사용한다.

국내 PC의 건물 구축 배치에서 사용한다.
"""

import hashlib
import logging
import math
import struct
import zipfile
from pathlib import Path

import psycopg

logger = logging.getLogger(__name__)

RESIDENTIAL_CODE = "02000"
SOURCE_SRID = 5186


def polygon_linework(data: bytes) -> str | None:
    """SHP Polygon의 닫힌 링들을 MultiLineString WKB로 변환한다."""
    if len(data) < 44 or struct.unpack_from("<i", data, 0)[0] != 5:
        return None

    n_parts, n_points = struct.unpack_from("<ii", data, 36)

    if n_parts < 1 or n_points < 4:
        return None

    point_offset = 44 + 4 * n_parts

    if len(data) != point_offset + 16 * n_points:
        return None

    parts = list(struct.unpack_from(f"<{n_parts}i", data, 44))

    if parts[0] != 0 or parts != sorted(set(parts)) or parts[-1] >= n_points:
        return None

    parts.append(n_points)
    rings = []

    for start, end in zip(parts[:-1], parts[1:], strict=True):
        if end - start < 4:
            return None

        raw = data[point_offset + start * 16 : point_offset + end * 16]

        if raw[:16] != raw[-16:]:
            return None

        if not all(
            math.isfinite(value) for pair in struct.iter_unpack("<dd", raw) for value in pair
        ):
            return None

        rings.append(struct.pack("<BII", 1, 2, end - start) + raw)

    return (struct.pack("<BII", 1, 5, len(rings)) + b"".join(rings)).hex()


def _member(archive: zipfile.ZipFile, suffix: str) -> str:
    names = [name for name in archive.namelist() if name.lower().endswith(suffix)]

    if len(names) != 1:
        raise ValueError(f"GIS ZIP의 {suffix} 파일이 하나가 아니다: {names}")

    return names[0]


def _dbf_fields(
    descriptors: bytes,
    record_size: int,
) -> dict[str, tuple[int, int]]:
    fields: dict[str, tuple[int, int]] = {}
    offset = 1

    for i in range(0, len(descriptors), 32):
        descriptor = descriptors[i : i + 32]

        if descriptor[0] == 13:
            break

        if len(descriptor) != 32:
            raise ValueError("GIS DBF 필드 헤더가 잘렸다")

        name = descriptor[:11].split(b"\0")[0].decode("ascii")
        width = descriptor[16]
        fields[name] = (offset, offset + width)
        offset += width

    if offset != record_size:
        raise ValueError("GIS DBF 레코드 길이 불일치")

    if not {"A2", "A3", "A8"}.issubset(fields):
        raise ValueError("GIS DBF 필수 필드 누락")

    return fields


def _value(
    record: bytes,
    fields: dict[str, tuple[int, int]],
    field: str,
) -> str:
    start, end = fields[field]
    return record[start:end].decode("cp949").strip("\x00 \t\r\n")


def read_residential_shapes(
    path: Path,
    targets: set[str],
) -> tuple[str, list[tuple[str, int, str | None]]]:
    """대상 PNU의 공동주택 도형과 원천 SHA-256을 읽는다.

    파싱 실패 도형도 None으로 남겨 해당 PNU 전체를 검증할 수 있게 한다.
    """
    rows: list[tuple[str, int, str | None]] = []

    with path.open("rb") as raw:
        digest = hashlib.file_digest(raw, "sha256").hexdigest()
        raw.seek(0)

        with zipfile.ZipFile(raw) as archive:
            projection = archive.read(_member(archive, ".prj")).decode("ascii")

            if 'AUTHORITY["EPSG","5186"]' not in projection:
                raise ValueError("GIS 원천 좌표계가 EPSG:5186이 아니다")

            with (
                archive.open(_member(archive, ".dbf")) as dbf,
                archive.open(_member(archive, ".shp")) as shp,
            ):
                header = dbf.read(32)

                if len(header) != 32:
                    raise ValueError("GIS DBF 헤더가 잘렸다")

                count, hsize, rsize = struct.unpack_from("<IHH", header, 4)

                if count == 0 or hsize <= 32 or rsize <= 1:
                    raise ValueError("GIS DBF 헤더 값이 잘못됐다")

                descriptors = dbf.read(hsize - 32)

                if len(descriptors) != hsize - 32:
                    raise ValueError("GIS DBF 필드 정보가 잘렸다")

                fields = _dbf_fields(descriptors, rsize)
                shape_header = shp.read(100)

                if len(shape_header) != 100 or struct.unpack_from("<i", shape_header, 32)[0] != 5:
                    raise ValueError("GIS SHP가 Polygon 형식이 아니다")

                for start in range(0, count, 4096):
                    size = min(4096, count - start)
                    batch = dbf.read(size * rsize)

                    if len(batch) != size * rsize:
                        raise ValueError("GIS DBF 레코드가 잘렸다")

                    for i in range(size):
                        record = batch[i * rsize : (i + 1) * rsize]
                        record_header = shp.read(8)

                        if len(record_header) != 8:
                            raise ValueError("GIS SHP 레코드 헤더가 잘렸다")

                        shape_id, words = struct.unpack(">ii", record_header)

                        if shape_id != start + i + 1 or words <= 0:
                            raise ValueError("GIS DBF/SHP 레코드 순서 불일치")

                        shape = shp.read(words * 2)

                        if len(shape) != words * 2:
                            raise ValueError("GIS SHP 레코드가 잘렸다")

                        if record[0] == 42:
                            continue

                        pnu = _value(record, fields, "A2")

                        if pnu not in targets:
                            continue

                        if _value(record, fields, "A3") != pnu[:10]:
                            continue

                        if _value(record, fields, "A8") != RESIDENTIAL_CODE:
                            continue

                        rows.append((pnu, shape_id, polygon_linework(shape)))

                if shp.read(1):
                    raise ValueError("GIS SHP에 추가 레코드가 있다")

    return digest, rows


_APPLY_GIS = """
WITH areas AS MATERIALIZED (
    SELECT pnu, shape_id,
           ST_BuildArea(
               ST_GeomFromWKB(decode(wkb, 'hex'), 5186)
           ) AS geom
    FROM s6a_gis_shape
), checked AS MATERIALIZED (
    SELECT pnu, shape_id, geom,
           CASE
               WHEN geom IS NOT NULL
                AND NOT ST_IsEmpty(geom)
                AND ST_IsValid(geom)
                AND ST_Area(geom) > 0
               THEN true
               ELSE false
           END AS valid
    FROM areas
), grouped AS (
    SELECT pnu,
           ST_Transform(
               ST_Centroid(
                   ST_Collect(geom ORDER BY shape_id)
                   FILTER (WHERE valid)
               ),
               4326
           ) AS pt
    FROM checked
    GROUP BY pnu
    HAVING bool_and(valid)
), matched AS (
    SELECT b.building_key, g.pt, d.adm_cd10, d.dong_count
    FROM grouped g
    JOIN building b ON b.building_key = g.pnu || '-apt'
    JOIN s6a_building s USING (building_key)
    CROSS JOIN LATERAL (
        SELECT min(bm.adm_cd10) FILTER (
                   WHERE ST_Intersects(ad.geom, g.pt)
               ) AS adm_cd10,
               count(*) AS dong_count
        FROM adm_beop_map bm
        JOIN adm_dong ad USING (adm_cd10)
        WHERE bm.beop_cd10 = b.beop_cd10
    ) d
    WHERE b.housing_type = '아파트'
      AND b.geom IS NULL
      AND d.adm_cd10 IS NOT NULL
)
UPDATE building b
SET geom = m.pt,
    adm_cd10 = m.adm_cd10,
    adm_source = CASE
        WHEN m.dong_count = 1 THEN 'beop_map_unique'
        ELSE 'point_in_polygon'
    END,
    match_method = 'gis_residential',
    match_confidence = 'medium',
    match_miss = NULL
FROM matched m
WHERE b.building_key = m.building_key
  AND b.geom IS NULL
"""


def apply_gis_coordinates(
    conn: psycopg.Connection,
    path: Path,
) -> str:
    """현재 적재 중인 좌표 미매칭 아파트에 GIS 좌표를 추가한다.

    호출자의 건물 적재 트랜잭션 안에서 수행한다.
    기존 OA 좌표는 변경하지 않는다.
    """
    targets = {
        row[0]
        for row in conn.execute(
            """
            SELECT left(b.building_key, 19)
            FROM building b
            JOIN s6a_building s USING (building_key)
            WHERE b.housing_type = '아파트'
              AND b.geom IS NULL
            """
        ).fetchall()
    }

    digest, shapes = read_residential_shapes(path, targets)

    conn.execute(
        "CREATE TEMP TABLE s6a_gis_shape (pnu text, shape_id integer, wkb text) ON COMMIT DROP"
    )

    with conn.cursor() as cur:
        with cur.copy("COPY s6a_gis_shape (pnu, shape_id, wkb) FROM STDIN") as copy:
            for row in shapes:
                copy.write_row(row)

    conn.execute("ANALYZE s6a_gis_shape")

    updated = conn.execute(_APPLY_GIS).rowcount

    conn.execute(
        """
        UPDATE building b
        SET match_miss = 'gis_no_valid_coordinate'
        WHERE b.housing_type = '아파트'
          AND b.geom IS NULL
          AND EXISTS (
              SELECT 1
              FROM s6a_gis_shape g
              WHERE g.pnu = left(b.building_key, 19)
          )
          AND EXISTS (
              SELECT 1
              FROM s6a_building s
              WHERE s.building_key = b.building_key
          )
        """
    )

    logger.info(
        "GIS coordinates: targets=%d shapes=%d matched=%d sha256=%s",
        len(targets),
        len(shapes),
        updated,
        digest,
    )

    return digest
