"""건물 후보와 점수 산출 및 발행이 공통으로 쓰는 입력 직렬화와 지문."""

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import LiteralString

import psycopg
from psycopg import sql

from sari.data.amenity import PREFERRED_HIRA_UNITS

# 건물 구축 결과가 어떤 입력 DB에 의존하는지 확인한다.
# 실행 시각만 달라지는 computed_at은 입력 지문에서 제외한다.
INPUTS: dict[str, LiteralString] = {
    "rent_contract": """
        SELECT *
        FROM rent_contract
        WHERE contract_date BETWEEN
            (SELECT min(period_start) FROM rent_stats)
            AND
            (SELECT max(period_end) FROM rent_stats)
        ORDER BY natural_key COLLATE "C"
    """,
    "rent_stats": """
        SELECT adm_cd10, type_mask, area_band,
               rent_p25, rent_p50, rent_p75,
               deposit_p25, deposit_p50, deposit_p75,
               n, fallback, shared_beop, period_start, period_end
        FROM rent_stats
        ORDER BY adm_cd10 COLLATE "C",
                 type_mask, area_band COLLATE "C"
    """,
    "adm_dong": """
        SELECT *
        FROM adm_dong
        ORDER BY adm_cd10 COLLATE "C"
    """,
    "adm_beop_map": """
        SELECT *
        FROM adm_beop_map
        ORDER BY adm_cd10 COLLATE "C", beop_cd10 COLLATE "C"
    """,
    "amenity": """
        SELECT *
        FROM amenity
        ORDER BY source COLLATE "C", source_id COLLATE "C"
    """,
    "bus_stop": """
        SELECT *
        FROM bus_stop
        ORDER BY id COLLATE "C"
    """,
    "dong_score": """
        SELECT adm_cd10, amenity_score, transit_score,
               amenity_counts, transit_inputs, inputs_version
        FROM dong_score
        ORDER BY adm_cd10 COLLATE "C"
    """,
    "preferred_hira_units": PREFERRED_HIRA_UNITS + ' ORDER BY source COLLATE "C", unit COLLATE "C"',
}

# 구 v1 파일의 7개 지문은 원래 COPY 열·순서·직렬화를 유지한다.
V1_INPUTS = (
    "rent_contract",
    "rent_stats",
    "adm_dong",
    "adm_beop_map",
    "amenity",
    "bus_stop",
    "dong_score",
)


def session_format(conn: psycopg.Connection) -> None:
    conn.execute("SET LOCAL DateStyle TO 'ISO, YMD'")
    conn.execute("SET LOCAL TimeZone TO 'UTC'")
    conn.execute("SET LOCAL extra_float_digits TO 3")


def digest(
    conn: psycopg.Connection,
    query: sql.Composable,
) -> str:
    statement = sql.SQL("COPY ({}) TO STDOUT WITH (FORMAT CSV, ENCODING 'UTF8')").format(query)

    digest = hashlib.sha256()

    with conn.cursor() as cur:
        with cur.copy(statement) as copy:
            for chunk in copy:
                digest.update(chunk)

    return digest.hexdigest()


def input_fingerprints(
    conn: psycopg.Connection,
    names: Sequence[str] = tuple(INPUTS),
) -> dict[str, str]:
    session_format(conn)
    return {name: digest(conn, sql.SQL(INPUTS[name])) for name in names}


CANDIDATE_INPUTS = ("rent_contract", "rent_stats", "adm_dong", "adm_beop_map")
POINT_INPUTS = ("amenity", "bus_stop", "dong_score", "preferred_hira_units")


def stage_digest(fingerprints: Mapping[str, str], names: Sequence[str]) -> str:
    hashes = {name: fingerprints[name] for name in names}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode("ascii")).hexdigest()
