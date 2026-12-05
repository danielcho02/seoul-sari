"""D1 보조 주소 원천: 행정안전부 건물DB 기본지번.

공식 도로명주소와 기본지번으로 OA-15818 단지의 좌표를 연결한다.
관련지번 및 다른 보조 주소 원천은 사용하지 않는다.
"""

import hashlib
import io
import logging
import re
from collections import defaultdict
from pathlib import Path

import psycopg

from sari.data.apartments import SOURCE, parse_complex, read_apt_pages
from sari.data.snapshot import read_snapshot

logger = logging.getLogger(__name__)

RoadAddress = tuple[str, str]
OfficialKey = tuple[str, str, int, int]


def road_key(gu: str, road: str) -> str:
    """조사 코드와 같은 방식으로 도로명주소를 정규화한다."""
    road = re.sub(r"\s*\([^)]*\)\s*$", "", road.strip())
    road = re.sub(r"\s+", "", road).lower()

    for prefix in ("서울특별시", "서울시"):
        road = road.removeprefix(prefix)

    return road.removeprefix(re.sub(r"\s+", "", gu).lower())


def make_pnu(
    beop: str,
    mountain: str,
    main: str,
    sub: str,
) -> str | None:
    """공식 건물DB 기본지번으로 PNU를 만든다."""
    if not re.fullmatch(r"11[0-9]{8}", beop):
        return None

    if mountain not in ("0", "1"):
        return None

    if not main.isdigit() or not sub.isdigit():
        return None

    main_no, sub_no = int(main), int(sub)

    if not 1 <= main_no <= 9999 or not 0 <= sub_no <= 9999:
        return None

    return f"{beop}{int(mountain) + 1}{main_no:04d}{sub_no:04d}"


def read_base_links(
    path: Path,
    roads: dict[str, RoadAddress],
    eligible: dict[str, str],
) -> tuple[str, dict[str, set[str]]]:
    """기본지번 PNU → OA 단지 ID 후보를 만든다.

    도로명주소 및 공식 주소 식별자가 유일한 경우에만 연결한다.
    하나의 PNU가 여러 단지에 연결되면 SQL 적재 단계에서 제외한다.
    """
    oa_by_road: dict[RoadAddress, set[str]] = defaultdict(set)

    for apt_id, address in roads.items():
        oa_by_road[address].add(apt_id)

    road_to_keys: dict[RoadAddress, set[OfficialKey]] = defaultdict(set)
    base_pnus: dict[OfficialKey, set[str]] = defaultdict(set)

    total = 0

    with path.open("rb") as raw:
        digest = hashlib.file_digest(raw, "sha256").hexdigest()
        raw.seek(0)

        with io.TextIOWrapper(raw, encoding="cp949") as stream:
            for line in stream:
                fields = line.rstrip("\r\n").split("|")

                if len(fields) != 31:
                    raise ValueError("건물DB 기본지번 원본의 열 수가 31이 아니다")

                total += 1

                # 지상 공동주택만 사용한다.
                if fields[10] != "0" or fields[26] != "1":
                    continue

                main, sub = int(fields[11]), int(fields[12])

                number = str(main)
                if sub:
                    number += f"-{sub}"

                gu = fields[2].strip()
                address = (
                    gu,
                    road_key(gu, fields[9] + " " + number),
                )

                if address not in oa_by_road:
                    continue

                key = (fields[8], fields[10], main, sub)
                road_to_keys[address].add(key)

                pnu = make_pnu(
                    fields[0],
                    fields[5],
                    fields[6],
                    fields[7],
                )

                if pnu is not None:
                    base_pnus[key].add(pnu)

    if total == 0:
        raise ValueError("건물DB 기본지번 원본이 비었다")

    links: dict[str, set[str]] = defaultdict(set)

    for apt_id, beop in sorted(eligible.items()):
        address = roads.get(apt_id)

        if address is None:
            continue

        if len(oa_by_road[address]) != 1:
            continue

        keys = road_to_keys.get(address, set())

        if len(keys) != 1:
            continue

        key = next(iter(keys))

        for pnu in base_pnus[key]:
            if pnu.startswith(beop):
                links[pnu].add(apt_id)

    logger.info(
        "C base: raw_rows=%d eligible=%d pnu_candidates=%d ambiguous=%d",
        total,
        len(eligible),
        len(links),
        sum(len(ids) > 1 for ids in links.values()),
    )

    return digest, dict(links)


def _oa_addresses(
    conn: psycopg.Connection,
    folder: Path,
) -> tuple[dict[str, RoadAddress], dict[str, str]]:
    """현재 적재된 OA와 같은 원본에서 도로명주소를 읽는다."""
    manifest, files = read_snapshot(folder)

    if manifest["source"] != SOURCE:
        raise ValueError("C 기본지번 매칭에 사용할 OA 원천이 잘못됐다")

    raws = read_apt_pages(files)

    if not raws or len(raws) != manifest["row_count"]:
        raise ValueError("OA 원본 행 수와 manifest가 일치하지 않는다")

    snapshot = "/".join(folder.resolve().parts[-3:])

    unit = conn.execute(
        """
        SELECT snapshot, row_count
        FROM load_unit
        WHERE source = 'seoul-apt' AND unit = 'all'
        """
    ).fetchone()

    if unit is None or unit[0] != snapshot:
        raise ValueError("현재 OA 적재 기록과 보조 주소 입력이 다르다")

    roads: dict[str, RoadAddress] = {}
    seen: set[str] = set()
    complexes = {}

    for raw in raws:
        complex_ = parse_complex(raw)
        apt_id = complex_.apt_cd

        # 기존 OA 적재기와 같이 첫 행을 보존한다.
        if apt_id in seen:
            continue

        seen.add(apt_id)
        complexes[apt_id] = complex_

        gu = complex_.sgg
        road = str(raw.get("APT_RDN_ADDR") or "").strip()

        if not road:
            road = " ".join(
                [
                    str(raw.get("RDN_ADDR") or ""),
                    str(raw.get("ROAD_DADDR") or ""),
                ]
            )

        key = road_key(gu, road)

        if gu and key:
            roads[apt_id] = (gu, key)

    stored_ids = {row[0] for row in conn.execute("SELECT apt_cd FROM apt_complex").fetchall()}

    if seen != stored_ids or len(seen) != unit[1]:
        raise ValueError("OA 원본 단지 ID와 현재 DB 적재 결과가 다르다")

    eligible: dict[str, str] = {}

    for apt_id, beop, gu, emd, lon, lat in conn.execute(
        """
        SELECT a.apt_cd, a.beop_cd10, a.sgg_name, a.emd_name,
               ST_X(a.geom), ST_Y(a.geom)
        FROM apt_complex a
        WHERE a.status IN ('ok', 'no_jibun')
          AND a.geom IS NOT NULL
          AND a.beop_cd10 IS NOT NULL
          AND EXISTS (
              SELECT 1
              FROM adm_dong d
              WHERE ST_Intersects(d.geom, a.geom)
          )
        """
    ).fetchall():
        original = complexes[apt_id]

        if original.sgg != gu or original.emd != emd or original.lon != lon or original.lat != lat:
            raise ValueError(f"OA 원본과 적재된 단지 정보 불일치: {apt_id}")

        eligible[apt_id] = beop.strip()

    return roads, eligible


_APPLY_C_BASE = """
WITH unique_links AS (
    SELECT pnu, min(apt_cd) AS apt_cd
    FROM s6a_c_base
    GROUP BY pnu
    HAVING count(*) = 1
), matched AS (
    SELECT b.building_key, a.geom, d.adm_cd10, d.dong_count
    FROM unique_links l
    JOIN building b ON b.building_key = l.pnu || '-apt'
    JOIN s6a_building s USING (building_key)
    JOIN apt_complex a ON a.apt_cd = l.apt_cd
    CROSS JOIN LATERAL (
        SELECT min(bm.adm_cd10) FILTER (
                   WHERE ST_Intersects(ad.geom, a.geom)
               ) AS adm_cd10,
               count(*) AS dong_count
        FROM adm_beop_map bm
        JOIN adm_dong ad USING (adm_cd10)
        WHERE bm.beop_cd10 = b.beop_cd10
    ) d
    WHERE b.housing_type = '아파트'
      AND b.geom IS NULL
      AND a.status IN ('ok', 'no_jibun')
      AND a.geom IS NOT NULL
      AND a.beop_cd10 = b.beop_cd10
      AND d.adm_cd10 IS NOT NULL
)
UPDATE building b
SET geom = m.geom,
    adm_cd10 = m.adm_cd10,
    adm_source = CASE
        WHEN m.dong_count = 1 THEN 'beop_map_unique'
        ELSE 'point_in_polygon'
    END,
    match_method = 'oa15818_c_base',
    match_confidence = 'medium',
    match_miss = NULL
FROM matched m
WHERE b.building_key = m.building_key
  AND b.geom IS NULL
"""


def apply_base_coordinates(
    conn: psycopg.Connection,
    apt_snapshot: Path,
    base_path: Path,
) -> str:
    """OA 직접 매칭과 GIS 이후에도 좌표가 없는 건물을 보완한다."""
    roads, eligible = _oa_addresses(conn, apt_snapshot)
    digest, links = read_base_links(base_path, roads, eligible)

    conn.execute(
        "CREATE TEMP TABLE s6a_c_base ("
        "pnu text, apt_cd text, PRIMARY KEY (pnu, apt_cd)"
        ") ON COMMIT DROP"
    )

    with conn.cursor() as cur:
        with cur.copy("COPY s6a_c_base (pnu, apt_cd) FROM STDIN") as copy:
            for pnu, apt_ids in sorted(links.items()):
                for apt_id in sorted(apt_ids):
                    copy.write_row((pnu, apt_id))

    conn.execute("ANALYZE s6a_c_base")

    updated = conn.execute(_APPLY_C_BASE).rowcount

    conn.execute(
        """
        WITH counts AS (
            SELECT pnu, count(*) AS n
            FROM s6a_c_base
            GROUP BY pnu
        )
        UPDATE building b
        SET match_miss = CASE
            WHEN c.n > 1 THEN 'c_base_ambiguous'
            ELSE 'c_base_outside_beop'
        END
        FROM counts c
        WHERE b.building_key = c.pnu || '-apt'
          AND b.geom IS NULL
          AND EXISTS (
              SELECT 1
              FROM s6a_building s
              WHERE s.building_key = b.building_key
          )
        """
    )

    logger.info(
        "C base coordinates: matched=%d sha256=%s",
        updated,
        digest,
    )

    return digest
