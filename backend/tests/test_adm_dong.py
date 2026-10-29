import json
from datetime import date

import psycopg
import pytest

from sari.data.adm_dong import BOUNDARY_FILE, export_map, load_adm_dong
from sari.data.snapshot import write_snapshot


def _square(x: float, y: float, size: float = 0.01) -> list:
    return [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]]


def _feature(adm_cd2: str, adm_cd: str, sgg: str, sggnm: str, dong: str, rings: list) -> dict:
    sido = adm_cd2[:2]
    return {
        "type": "Feature",
        "properties": {
            "adm_nm": f"서울특별시 {sggnm} {dong}",
            "adm_cd2": adm_cd2,
            "sgg": sgg,
            "sido": sido,
            "sidonm": "서울특별시",
            "sggnm": sggnm,
            "adm_cd": adm_cd,
        },
        "geometry": {"type": "MultiPolygon", "coordinates": [rings]},
    }


BOWTIE = [[[127.00, 37.50], [127.01, 37.51], [127.01, 37.50], [127.00, 37.51], [127.00, 37.50]]]

FEATURES = [
    _feature("1111000001", "11010001", "11110", "종로구", "가동", _square(126.97, 37.57)),
    _feature("1111000002", "11010002", "11110", "종로구", "나동", _square(126.98, 37.57)),
    _feature("1114000001", "11020001", "11140", "중구", "다동", BOWTIE),
    _feature("2611000001", "21010001", "26110", "중구", "부산동", _square(129.03, 35.10)),
]


def _snapshot(tmp_path, features=FEATURES, base_date="2026-07-01", collected=date(2026, 10, 19)):
    raw = json.dumps({"type": "FeatureCollection", "features": features}).encode()
    return write_snapshot(
        tmp_path,
        "admdongkor",
        collected,
        {BOUNDARY_FILE: raw},
        source_url="https://example.com",
        base_date=base_date,
        row_count=len(features),
    )


def _load(conn, folder, **kw):
    return load_adm_dong(conn, folder, expected_dongs=kw.get("dongs", 3), expected_gu=2)


def test_loads_only_seoul_dongs_with_valid_geometry(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        result = _load(conn, _snapshot(tmp_path))
        rows = conn.execute(
            "SELECT count(*), count(DISTINCT sgg_cd5), bool_and(ST_IsValid(geom)),"
            " bool_and(ST_Intersects(geom, rep_point)), min(code_base_date)::text FROM adm_dong"
        ).fetchone()

    assert (result.rows, result.gu_count, result.repaired) == (3, 2, 1)
    assert rows == (3, 2, True, True, "2026-07-01")


def test_rejects_wrong_base_date(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="기준일"):
            _load(conn, _snapshot(tmp_path, base_date="2025-07-01"))
        assert conn.execute("SELECT count(*) FROM adm_dong").fetchone()[0] == 0


def test_rejects_unexpected_dong_count(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="행정동 수"):
            _load(conn, _snapshot(tmp_path), dongs=427)


def test_reloading_same_snapshot_is_idempotent(migrated_db, tmp_path):
    folder = _snapshot(tmp_path)
    with psycopg.connect(migrated_db) as conn:
        first = _load(conn, folder)
        second = _load(conn, folder)
        units = conn.execute("SELECT count(*) FROM load_unit").fetchone()[0]
        count = conn.execute("SELECT count(*) FROM adm_dong").fetchone()[0]

    assert first.checksum == second.checksum
    assert (count, units) == (3, 1)


def test_reload_keeps_manually_moved_rep_point(migrated_db, tmp_path):
    folder = _snapshot(tmp_path)
    moved = "SRID=4326;POINT(126.975 37.575)"
    with psycopg.connect(migrated_db) as conn:
        _load(conn, folder)
        conn.execute(
            "UPDATE adm_dong SET rep_point = %s::geometry, rep_point_source = 'store_median'"
            " WHERE adm_cd10 = '1111000001'",
            (moved,),
        )
        _load(conn, folder)
        point = conn.execute(
            "SELECT ST_AsEWKT(rep_point) FROM adm_dong WHERE adm_cd10 = '1111000001'"
        ).fetchone()[0]

    assert point == moved


def test_projected_coordinates_outside_seoul_are_rejected(migrated_db, tmp_path):
    # ST_SetSRID(4326)는 입력 CRS를 덮어쓴다. 투영좌표(미터)도 "유효한" 폴리곤이 된다.
    projected = _feature(
        "1114000001", "11020001", "11140", "중구", "다동", _square(953000.0, 1952000.0, 100.0)
    )
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="서울 범위"):
            _load(conn, _snapshot(tmp_path, features=[*FEATURES[:2], projected]))
        assert conn.execute("SELECT count(*) FROM adm_dong").fetchone()[0] == 0


def test_load_unit_records_the_table_checksum(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        result = _load(conn, _snapshot(tmp_path))
        stored = conn.execute("SELECT row_count, checksum FROM load_unit").fetchone()

    assert stored == (3, result.checksum)


def test_rejects_duplicate_dong_codes(migrated_db, tmp_path):
    dup = _feature("1111000001", "11010009", "11110", "종로구", "라동", _square(126.99, 37.57))
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="중복"):
            _load(conn, _snapshot(tmp_path, features=[*FEATURES, dup]), dongs=4)


def test_rejects_eight_digit_code_in_ten_digit_field(migrated_db, tmp_path):
    bad = _feature("11010001", "11010001", "11110", "종로구", "가동", _square(126.97, 37.57))
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="코드 형식"):
            _load(conn, _snapshot(tmp_path, features=[bad]), dongs=1)


def test_rejects_degenerate_geometry(migrated_db, tmp_path):
    line = [[[127.0, 37.5], [127.01, 37.5], [127.02, 37.5], [127.0, 37.5]]]
    flat = _feature("1114000001", "11020001", "11140", "중구", "다동", line)
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="빈 경계"):
            _load(conn, _snapshot(tmp_path, features=[*FEATURES[:2], flat]))
        assert conn.execute("SELECT count(*) FROM adm_dong").fetchone()[0] == 0


def test_removing_a_mapped_dong_fails_with_a_clear_message(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        _load(conn, _snapshot(tmp_path))
        conn.execute(
            "INSERT INTO adm_beop_map VALUES ('1111000002', '1111010100', '가법정동', '2026-07-01')"
        )
        conn.commit()
        without_dong2 = [FEATURES[0], FEATURES[2], FEATURES[3]]
        with pytest.raises(ValueError, match="adm_beop_map"):
            _load(
                conn,
                _snapshot(tmp_path, features=without_dong2, collected=date(2026, 10, 20)),
                dongs=2,
            )


def test_moved_rep_point_outside_new_boundary_fails(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        _load(conn, _snapshot(tmp_path))
        conn.execute(
            "UPDATE adm_dong SET rep_point = 'SRID=4326;POINT(128 36)'::geometry,"
            " rep_point_source = 'store_median' WHERE adm_cd10 = '1111000001'"
        )
        conn.commit()
        with pytest.raises(ValueError, match="대표점"):
            _load(conn, _snapshot(tmp_path))


def test_export_map_refuses_an_empty_table(migrated_db):
    # 적재 전 실행하면 "features": null 지도가 조용히 써지던 문제
    with psycopg.connect(migrated_db) as conn, pytest.raises(ValueError, match="행정동 수"):
        export_map(conn)


def test_export_map_has_attribution_and_all_dongs(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        _load(conn, _snapshot(tmp_path))
        collection = export_map(conn, expected_dongs=3)

    assert collection["type"] == "FeatureCollection"
    assert "CC BY 4.0" in collection["attribution"]
    assert [f["properties"] for f in collection["features"]] == [
        {"adm_cd10": "1111000001", "name": "종로구 가동"},
        {"adm_cd10": "1111000002", "name": "종로구 나동"},
        {"adm_cd10": "1114000001", "name": "중구 다동"},
    ]
