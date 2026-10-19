from datetime import date

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from s3_fixtures import BUS_HEADER, SBIZ_HEADER, csv_bytes, insert_dongs, snapshot

from sari.data.amenity import (
    BUS_FILE_SOURCE,
    CATEGORIES,
    SBIZ_SOURCE,
    category_of,
    load_amenity,
    load_bus_stops,
    parse_bus_stops,
    parse_sbiz,
)
from sari.db.migrate import ensure_login_role


@pytest.mark.parametrize(
    ("code", "category"),
    [
        ("G20405", "convenience_store"),
        ("G20404", "supermarket"),
        ("I21201", "cafe"),
        ("I20101", "restaurant"),
        ("I20202", "restaurant"),
        ("I21007", "restaurant"),
        ("Q10101", "clinic"),
        ("Q10201", "clinic"),
        ("Q10211", "clinic"),
        ("G21501", "pharmacy"),
        ("I21101", None),  # 주점
        ("Q10105", None),  # 요양병원
        ("G20499", None),  # 그 외 종합 소매
        ("Q01A01", None),  # 개편 전 옛 코드
        ("D03A01", None),
        ("", None),
        (" G20405 ", "convenience_store"),
    ],
)
def test_category_mapping(code, category):
    assert category_of(code) == category


def test_categories_are_the_six_planned():
    assert set(CATEGORIES) == {
        "convenience_store",
        "supermarket",
        "cafe",
        "restaurant",
        "clinic",
        "pharmacy",
    }


SBIZ_ROWS = [
    ["s1", "편의점A", "G20405", "126.98", "37.58"],
    ["s2", "카페B", "I21201", "127.00", "37.58"],
    ["s3", "술집", "I21101", "127.00", "37.58"],
    ["s4", "옛코드", "Q01A01", "127.00", "37.58"],
    ["s5", "약국좌표없음", "G21501", "", "37.58"],
    ["s6", "부산마트", "G20404", "129.03", "35.10"],
    ["s1", "편의점A중복", "G20405", "126.98", "37.58"],
    ["s7", "식당C", "I20101", "127.02", "37.58"],
    ["s8", "약국좌표오류", "G21501", "abc", "37.58"],
]


def test_parse_sbiz_drops_and_counts_unknown_bad_and_duplicate_rows():
    rows, dropped = parse_sbiz(csv_bytes(SBIZ_HEADER, SBIZ_ROWS))

    assert [r.source_id for r in rows] == ["s1", "s2", "s6", "s7"]
    assert rows[0].category == "convenience_store"
    assert (rows[0].lon, rows[0].lat) == (126.98, 37.58)
    assert dropped == {"unknown_category": 2, "bad_coord": 2, "duplicate_id": 1}


def test_parse_sbiz_reads_cp949():
    raw = csv_bytes(SBIZ_HEADER, [["s1", "편의점", "G20405", "126.98", "37.58"]], "cp949")
    rows, _ = parse_sbiz(raw)
    assert rows[0].name == "편의점"


def test_parse_rejects_missing_column():
    with pytest.raises(ValueError, match="위도"):
        parse_sbiz(csv_bytes(SBIZ_HEADER[:-1], [["s1", "a", "G20405", "126.98"]]))


def test_parse_bus_stops_tolerates_spaces_in_header():
    raw = csv_bytes(BUS_HEADER, [["100", "01001", "정류소", "126.98", "37.58", "중앙차로"]])
    rows, dropped = parse_bus_stops(raw)
    assert (rows[0].source_id, rows[0].name, rows[0].category) == ("100", "정류소", "bus_stop")
    assert dropped == {}


def _sbiz_snapshot(tmp_path, rows=SBIZ_ROWS, collected=date(2026, 10, 19)):
    return snapshot(tmp_path, SBIZ_SOURCE, "seoul.csv", csv_bytes(SBIZ_HEADER, rows), collected)


def test_load_drops_points_outside_seoul_and_reports_counts(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        result = load_amenity(conn, _sbiz_snapshot(tmp_path))
        stored = conn.execute(
            "SELECT array_agg(source_id ORDER BY source_id), min(base_date)::text,"
            " bool_and(EXISTS (SELECT 1 FROM adm_dong d WHERE ST_Intersects(d.geom, a.geom)))"
            " FROM amenity a"
        ).fetchone()

    assert stored == (["s1", "s2", "s7"], "2026-06-30", True)
    assert result.dropped == {
        "unknown_category": 2,
        "bad_coord": 2,
        "duplicate_id": 1,
        "outside_seoul": 1,
    }
    assert result.loaded["convenience_store"] == 1
    assert result.loaded["supermarket"] == 0
    assert result.held == []


def test_reloading_same_snapshot_is_idempotent(migrated_db, tmp_path):
    folder = _sbiz_snapshot(tmp_path)
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        load_amenity(conn, folder)
        first = conn.execute(
            "SELECT unit, row_count, checksum FROM load_unit WHERE source = %s ORDER BY unit",
            (SBIZ_SOURCE,),
        ).fetchall()
        load_amenity(conn, folder)
        second = conn.execute(
            "SELECT unit, row_count, checksum FROM load_unit WHERE source = %s ORDER BY unit",
            (SBIZ_SOURCE,),
        ).fetchall()
        count = conn.execute("SELECT count(*) FROM amenity").fetchone()[0]

    assert first == second
    assert len(first) == len(CATEGORIES)
    assert count == 3


def test_sharp_drop_in_one_category_holds_only_that_category(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        load_amenity(conn, _sbiz_snapshot(tmp_path))
        # 다음 스냅샷: 편의점이 사라지고 카페 이름이 바뀌었다.
        rows = [["s2", "카페B2", "I21201", "127.00", "37.58"]]
        result = load_amenity(conn, _sbiz_snapshot(tmp_path, rows, date(2026, 10, 20)))
        names = dict(conn.execute("SELECT source_id, name FROM amenity").fetchall())

    assert "convenience_store" in result.held
    assert "restaurant" in result.held
    assert names == {"s1": "편의점A", "s2": "카페B2", "s7": "식당C"}


def test_load_refuses_without_adm_dong(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="adm_dong"):
            load_amenity(conn, _sbiz_snapshot(tmp_path))


def test_load_rejects_wrong_source_snapshot(migrated_db, tmp_path):
    folder = snapshot(tmp_path, "other", "x.csv", csv_bytes(SBIZ_HEADER, SBIZ_ROWS))
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        with pytest.raises(ValueError, match="출처"):
            load_amenity(conn, folder)


def test_load_bus_stops(migrated_db, tmp_path):
    raw = csv_bytes(
        BUS_HEADER,
        [
            ["100", "01001", "가정류소", "126.98", "37.58", "가로변"],
            ["101", "01002", "부산정류소", "129.03", "35.10", "가로변"],
            ["102", "01003", "좌표없음", "0", "0", "가로변"],
        ],
    )
    folder = snapshot(tmp_path, BUS_FILE_SOURCE, "bus.csv", raw)
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        result = load_bus_stops(conn, folder)
        again = load_bus_stops(conn, folder)
        stops = conn.execute("SELECT id, name, base_date::text FROM bus_stop").fetchall()

    assert stops == [("100", "가정류소", "2026-06-30")]
    assert result.dropped == {"outside_seoul": 2}
    assert again.loaded == {"all": 1}


def test_loader_role_loads_and_api_role_only_reads(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        ensure_login_role(conn, "sari_loader", "sari_write", "test-only-password")
        ensure_login_role(conn, "sari_api", "sari_read", "test-only-password")
        conn.commit()

    loader_dsn = make_conninfo(migrated_db, user="sari_loader", password="test-only-password")
    with psycopg.connect(loader_dsn) as conn:
        assert load_amenity(conn, _sbiz_snapshot(tmp_path)).loaded["cafe"] == 1

    api_dsn = make_conninfo(migrated_db, user="sari_api", password="test-only-password")
    with psycopg.connect(api_dsn, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM amenity").fetchone()[0] == 3
        conn.execute("SELECT count(*) FROM bus_stop, dong_score")
        for stmt in ("DELETE FROM amenity", "DELETE FROM bus_stop", "DELETE FROM dong_score"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(stmt)
