import contextlib
import json
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from s3_fixtures import (
    BUS_HEADER,
    SBIZ_HEADER,
    csv_bytes,
    insert_dongs,
    sbiz_csv,
    snapshot,
    snapshot_files,
)

from sari.data.adm_dong import LoadHeldError
from sari.data.amenity import (
    BUS_FILE_SOURCE,
    CATEGORIES,
    MAX_DROP_SHARE,
    SBIZ_SOURCE,
    category_of,
    load_bus_stops,
    main,
    parse_bus_stops,
    parse_sbiz,
)
from sari.data.amenity import load_amenity as strict_load_amenity
from sari.data.local_facilities import (
    BUS_URL,
    SBIZ_URL,
    prepare_one,
)
from sari.data.local_facilities import (
    main as prepare_local_main,
)
from sari.data.snapshot import read_snapshot
from sari.db.migrate import ensure_login_role


def load_amenity(conn, folder, **kwargs):
    """대부분의 테스트는 6개 카테고리 중 일부만 있는 작은 파일로 다른 동작을 본다.
    첫 적재 0행 카테고리 관문은 strict_load_amenity로 따로 시험한다."""
    return strict_load_amenity(conn, folder, **{"allow_empty_category": True, **kwargs})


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
# 버릴 행이 없는 스냅샷: 편의점·카페·식당 하나씩.
CLEAN_ROWS = [
    ["s1", "편의점A", "G20405", "126.98", "37.58"],
    ["s2", "카페B", "I21201", "127.00", "37.58"],
    ["s7", "식당C", "I20101", "127.02", "37.58"],
]
LENIENT = 1.0  # 버린 행 비율 관문을 끈다. 버린 건수를 세는 테스트에서만 쓴다.


def test_parse_sbiz_drops_and_counts_unknown_and_bad_rows():
    raw = sbiz_csv(SBIZ_ROWS) + "s9,짧은행,G20405\n".encode()
    rows, dropped = parse_sbiz(raw)

    # 중복 ID는 파일을 모두 합친 뒤 적재기가 거른다(파일 사이 중복까지 잡으려고).
    assert [r.source_id for r in rows] == ["s1", "s2", "s6", "s1", "s7"]
    assert rows[0].category == "convenience_store"
    assert (rows[0].lon, rows[0].lat) == (126.98, 37.58)
    # 주점(I21101)은 형식이 맞는 범위 밖 업종, 옛 코드(Q01A01)는 형식이 틀린 코드다.
    assert dropped == {"unknown_category": 1, "invalid_code": 1, "bad_coord": 2, "bad_row": 1}


def test_parse_sbiz_reads_cp949():
    rows, _ = parse_sbiz(sbiz_csv([["s1", "편의점", "G20405", "126.98", "37.58"]], "cp949"))
    assert rows[0].name == "편의점"


def test_parse_rejects_missing_column():
    with pytest.raises(ValueError, match="위도"):
        parse_sbiz(csv_bytes(SBIZ_HEADER[:-1], [["s1", "a", "종합 소매업", "G20405", "편의점"]]))


def test_parse_fails_when_mapped_code_names_differ_from_expected():
    raw = csv_bytes(
        SBIZ_HEADER,
        [
            ["s1", "a", "종합 소매업", "G20405", "슈퍼마켓", "126.98", "37.58"],
            ["s2", "b", "주점업", "I20101", "백반/한정식", "126.98", "37.58"],
            ["s3", "c", "종합 소매업", "G20405", "슈퍼마켓", "126.98", "37.58"],
        ],
    )
    with pytest.raises(ValueError) as err:
        parse_sbiz(raw)
    message = str(err.value)
    assert "G20405" in message and "편의점" in message and "슈퍼마켓" in message
    assert "I201" in message and "한식 음식점업" in message and "주점업" in message


def test_parse_name_check_ignores_spacing():
    raw = csv_bytes(SBIZ_HEADER, [["s1", "a", "구내식당및뷔페", "I20701", "구내식당", "1", "2"]])
    rows, _ = parse_sbiz(raw)
    assert rows[0].category == "restaurant"


def test_parse_bus_stops_tolerates_spaces_in_header():
    raw = csv_bytes(BUS_HEADER, [["100", "01001", "정류소", "126.98", "37.58", "중앙차로"]])
    rows, dropped = parse_bus_stops(raw)
    assert (rows[0].source_id, rows[0].name, rows[0].category) == ("100", "정류소", "bus_stop")
    assert dropped == {}


def _sbiz_snapshot(tmp_path, rows=CLEAN_ROWS, collected=date(2026, 10, 19)):
    return snapshot(tmp_path, SBIZ_SOURCE, "seoul.csv", sbiz_csv(rows), collected)


def _committed_names(dsn):
    """적재한 연결과 다른 새 연결로 읽는다. 여기서 보이면 커밋된 것이다."""
    with psycopg.connect(dsn) as conn:
        return dict(conn.execute("SELECT source_id, name FROM amenity").fetchall())


def test_load_drops_points_outside_seoul_and_reports_counts(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        result = load_amenity(conn, _sbiz_snapshot(tmp_path, SBIZ_ROWS), max_drop_share=LENIENT)
        stored = conn.execute(
            "SELECT array_agg(source_id ORDER BY source_id), min(base_date)::text,"
            " bool_and(EXISTS (SELECT 1 FROM adm_dong d WHERE ST_Intersects(d.geom, a.geom)))"
            " FROM amenity a"
        ).fetchone()

    assert stored == (["s1", "s2", "s7"], "2026-06-30", True)
    assert result.dropped == {
        "unknown_category": 1,
        "invalid_code": 1,
        "bad_coord": 2,
        "duplicate_id": 1,
        "outside_seoul": 1,
    }
    assert result.loaded["convenience_store"] == 1
    assert result.loaded["supermarket"] == 0
    assert result.held == []


def test_too_many_dropped_rows_fail_the_whole_load(migrated_db, tmp_path):
    # SBIZ_ROWS: 6개 카테고리 행 7개 중 4개(좌표 오류 2·중복 1·서울 밖 1)를 버린다 → 57% > 5%
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        with pytest.raises(ValueError, match="버린 행"):
            load_amenity(conn, _sbiz_snapshot(tmp_path, SBIZ_ROWS))
        with pytest.raises(ValueError, match="max_drop_share"):
            load_amenity(conn, _sbiz_snapshot(tmp_path), max_drop_share=1.5)
        written = conn.execute(
            "SELECT (SELECT count(*) FROM amenity), (SELECT count(*) FROM load_unit)"
        ).fetchone()

    assert written == (0, 0)


def test_drop_share_gate_ignores_out_of_scope_rows_and_allows_the_limit(migrated_db, tmp_path):
    # 편의점 19행 + 좌표 오류 1행 → 버린 비율 1/20 = 5%(한도와 같으면 통과).
    # 6개 카테고리 밖 업종(주점 5행)은 일부러 거르는 행이라 비율에 넣지 않는다.
    rows = [[f"c{i}", "편의점", "G20405", "126.98", "37.58"] for i in range(19)]
    rows += [["bad", "좌표오류", "G20405", "abc", "37.58"]]
    rows += [[f"bar{i}", "술집", "I21101", "126.98", "37.58"] for i in range(5)]
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        result = load_amenity(conn, _sbiz_snapshot(tmp_path, rows))

    assert result.loaded["convenience_store"] == 19
    assert result.dropped == {"bad_coord": 1, "unknown_category": 5}


OLD_SCHEME_ROWS = [[f"o{i}", "옛코드", "Q01A01", "126.98", "37.58"] for i in range(3)]


@pytest.mark.parametrize(
    ("rows", "share", "message"),
    [
        # 업종코드 체계가 다른 파일: 기본 한도면 버린 행 비율 관문에서 invalid_code로 멈춘다.
        (OLD_SCHEME_ROWS, MAX_DROP_SHARE, "invalid_code"),
        # 관문을 꺼도 첫 적재 관문이 멈춘다: 들어온 행이 없다.
        (OLD_SCHEME_ROWS, LENIENT, "들어온 행이 없다"),
        # 일부만 맞는 파일: 3행 중 2행(67%)이 형식이 틀린 코드다.
        (
            [
                ["s1", "편의점A", "G20405", "126.98", "37.58"],
                ["o1", "옛코드", "Q01A01", "126.98", "37.58"],
                ["o2", "옛코드", "Q01A02", "126.98", "37.58"],
            ],
            LENIENT,
            "invalid_code 2/3",
        ),
    ],
)
def test_first_load_fails_when_codes_do_not_match(migrated_db, tmp_path, rows, share, message):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        with pytest.raises(ValueError, match=message):
            load_amenity(conn, _sbiz_snapshot(tmp_path, rows), max_drop_share=share)
        written = conn.execute(
            "SELECT (SELECT count(*) FROM amenity), (SELECT count(*) FROM load_unit)"
        ).fetchone()

    assert written == (0, 0)


def test_first_load_succeeds_when_most_rows_are_valid_out_of_scope_codes(migrated_db, tmp_path):
    # 실제 서울 파일은 대부분 6개 카테고리 밖 업종(주점·소매·서비스)이다. 첫 적재를 막지 않는다.
    rows = [
        ["s1", "편의점A", "G20405", "126.98", "37.58"],
        ["s2", "카페B", "I21201", "127.00", "37.58"],
        ["s3", "식당C", "I20101", "127.02", "37.58"],
        ["s4", "약국D", "G21501", "126.99", "37.58"],
    ]
    rows += [[f"bar{i}", "술집", "I21101", "126.98", "37.58"] for i in range(6)]
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        result = load_amenity(conn, _sbiz_snapshot(tmp_path, rows))

    assert result.dropped == {"unknown_category": 6}
    assert sum(result.loaded.values()) == 4


def test_first_load_fails_when_a_category_has_no_rows(migrated_db, tmp_path):
    # 첫 적재에 0행으로 기록된 카테고리는 다음 적재부터 급감 가드(before=0)가 지키지 못한다.
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        with pytest.raises(ValueError, match="supermarket, clinic, pharmacy"):
            strict_load_amenity(conn, _sbiz_snapshot(tmp_path))  # 편의점·카페·식당만 있다
        written = conn.execute(
            "SELECT (SELECT count(*) FROM amenity), (SELECT count(*) FROM load_unit)"
        ).fetchone()

    assert written == (0, 0)


def test_cli_allows_empty_category_only_with_explicit_flag(migrated_db, tmp_path, monkeypatch):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    folder = str(_sbiz_snapshot(tmp_path))
    with pytest.raises(ValueError, match="--allow-empty-category"):
        main(["load-amenity", folder])
    assert main(["load-amenity", folder, "--allow-empty-category"]) is None  # 종료 코드 0
    assert len(_committed_names(migrated_db)) == 3


def test_load_warns_for_categories_without_incoming_rows(migrated_db, tmp_path, caplog):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        with caplog.at_level("WARNING", logger="sari.data.amenity"):
            load_amenity(conn, _sbiz_snapshot(tmp_path))  # 편의점·카페·식당만 있다

    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warned) == 1
    assert "supermarket, clinic, pharmacy" in warned[0]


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


def test_held_category_raises_after_committing_the_other_units(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        load_amenity(conn, _sbiz_snapshot(tmp_path))
        # 다음 스냅샷: 편의점·식당이 사라지고(보류) 카페 이름이 바뀌었다(교체).
        rows = [["s2", "카페B2", "I21201", "127.00", "37.58"]]
        with pytest.raises(LoadHeldError) as err:
            load_amenity(conn, _sbiz_snapshot(tmp_path, rows, date(2026, 10, 20)))

    assert "convenience_store 1→0" in str(err.value)
    assert "restaurant 1→0" in str(err.value)
    # 카페 교체는 커밋됐고, 보류된 편의점·식당은 기존 행이 남았다.
    assert _committed_names(migrated_db) == {"s1": "편의점A", "s2": "카페B2", "s7": "식당C"}


def test_creeping_drop_is_held_against_the_high_water_count(migrated_db, tmp_path):
    # 1000 → 501(교체) → 251: 직전 501과 비교하면 통과하지만 최고 1000의 절반 미만이다.
    def cafes(n):
        return [[f"c{i}", "카페", "I21201", "127.00", "37.58"] for i in range(n)]

    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        load_amenity(conn, _sbiz_snapshot(tmp_path, cafes(1000)))
        load_amenity(conn, _sbiz_snapshot(tmp_path, cafes(501), date(2026, 10, 20)))
        with pytest.raises(LoadHeldError, match="cafe 1000→251"):
            load_amenity(conn, _sbiz_snapshot(tmp_path, cafes(251), date(2026, 10, 21)))
        unit = conn.execute(
            "SELECT row_count, max_row_count FROM load_unit WHERE source = %s AND unit = 'cafe'",
            (SBIZ_SOURCE,),
        ).fetchone()
        count = conn.execute("SELECT count(*) FROM amenity WHERE category = 'cafe'").fetchone()[0]

    assert unit == (501, 1000)
    assert count == 501


def test_store_moving_from_held_category_to_replaced_category(migrated_db, tmp_path):
    first = [
        ["s1", "편의점A", "G20405", "126.98", "37.58"],
        ["s9", "편의점B", "G20405", "126.981", "37.58"],
        ["s11", "편의점C", "G20405", "126.982", "37.58"],
        ["s2", "카페B", "I21201", "127.00", "37.58"],
        ["s7", "식당C", "I20101", "127.02", "37.58"],
    ]
    # 편의점 3 → 1(보류). s1은 카페로 업종을 바꿨고, 보류된 편의점의 새 행 s10은 쓰지 않는다.
    second = [
        ["s1", "카페A", "I21201", "126.98", "37.58"],
        ["s10", "편의점D", "G20405", "126.983", "37.58"],
        ["s2", "카페B", "I21201", "127.00", "37.58"],
        ["s7", "식당C", "I20101", "127.02", "37.58"],
    ]
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        load_amenity(conn, _sbiz_snapshot(tmp_path, first))
        with pytest.raises(LoadHeldError, match="convenience_store 3→1"):
            load_amenity(conn, _sbiz_snapshot(tmp_path, second, date(2026, 10, 20)))

    with psycopg.connect(migrated_db) as conn:
        stored = dict(conn.execute("SELECT source_id, category FROM amenity").fetchall())
    assert stored == {
        "s1": "cafe",
        "s2": "cafe",
        "s7": "restaurant",
        "s9": "convenience_store",
        "s11": "convenience_store",
    }


def test_duplicate_ids_across_files_are_dropped_and_counted(migrated_db, tmp_path):
    files = {
        "a.csv": sbiz_csv([["s1", "편의점A", "G20405", "126.98", "37.58"]]),
        "b.csv": sbiz_csv([["s1", "편의점A", "G20405", "126.98", "37.58"]]),
    }
    folder = snapshot_files(tmp_path, SBIZ_SOURCE, files)
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        result = load_amenity(conn, folder, max_drop_share=LENIENT)
        count = conn.execute("SELECT count(*) FROM amenity").fetchone()[0]

    assert result.dropped == {"duplicate_id": 1}
    assert count == 1


def test_load_refuses_without_adm_dong(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="adm_dong"):
            load_amenity(conn, _sbiz_snapshot(tmp_path))


def test_load_rejects_wrong_source_snapshot(migrated_db, tmp_path):
    folder = snapshot(tmp_path, "other", "x.csv", sbiz_csv(SBIZ_ROWS))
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
        result = load_bus_stops(conn, folder, max_drop_share=LENIENT)
        again = load_bus_stops(conn, folder, max_drop_share=LENIENT)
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


def test_cli_exits_non_zero_when_a_category_is_held(migrated_db, tmp_path, monkeypatch):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    dirty = str(_sbiz_snapshot(tmp_path, SBIZ_ROWS))
    with pytest.raises(ValueError, match="버린 행"):  # 기본 한도 5%에 걸린다
        main(["load-amenity", dirty])
    # 첫 적재라 0행 카테고리(슈퍼·병의원·약국)도 명시적으로 허용한다.
    assert main(["load-amenity", dirty, "--max-drop-share", "1", "--allow-empty-category"]) is None

    rows = [["s2", "카페B2", "I21201", "127.00", "37.58"]]  # 편의점·식당 보류, 카페 교체
    with pytest.raises(SystemExit) as exit_info:
        main(["load-amenity", str(_sbiz_snapshot(tmp_path, rows, date(2026, 10, 20)))])

    assert exit_info.value.code == 1
    assert _committed_names(migrated_db) == {"s1": "편의점A", "s2": "카페B2", "s7": "식당C"}


def test_load_raises_clear_error_when_boundary_check_returns_no_row(tmp_path):
    class NoRowConn:
        """SELECT EXISTS는 늘 한 행이다. 그래도 없으면 TypeError 대신 분명한 오류로 멈춘다."""

        def transaction(self):
            return contextlib.nullcontext()

        def execute(self, *args, **kwargs):
            return SimpleNamespace(fetchone=lambda: None)

    with pytest.raises(RuntimeError, match="adm_dong"):
        load_amenity(NoRowConn(), _sbiz_snapshot(tmp_path))


# -------------------------------------------------------
# 구형·신형 버스 CSV 호환성
# -------------------------------------------------------


def test_legacy_bus_csv_allows_blank_stop_type():
    """구형 노드 ID CSV는 유형 열이 있어도 빈 값을 허용한다."""
    raw = csv_bytes(
        BUS_HEADER,
        [
            ["100", "01001", "구형정류소A", "126.98", "37.58", ""],
            ["101", "01002", "구형정류소B", "127.00", "37.58", "가로변"],
        ],
    )

    rows, dropped = parse_bus_stops(raw)

    assert [row.source_id for row in rows] == ["100", "101"]
    assert all(row.category == "bus_stop" for row in rows)
    assert dropped == {}


def test_legacy_bus_csv_without_type_column():
    """구형 CSV에서는 정류소 유형 열 자체가 없어도 된다."""
    raw = csv_bytes(
        BUS_HEADER[:-1],
        [
            ["100", "01001", "구형정류소", "126.98", "37.58"],
        ],
    )

    rows, dropped = parse_bus_stops(raw)

    assert len(rows) == 1
    assert rows[0].source_id == "100"
    assert dropped == {}


@pytest.mark.parametrize(
    ("id_header", "expected_ids", "bad_rows"),
    [("노드 ID", ["100"], 1), ("NODE_ID", [], 2)],
)
def test_bus_csv_row_ending_at_y_coordinate(id_header, expected_ids, bad_rows):
    raw = csv_bytes(
        [id_header, *BUS_HEADER[1:]],
        [
            ["100", "01001", "정류소A", "126.98", "37.58"],
            ["101", "01002", "정류소B", "127.00"],
        ],
    )

    rows, dropped = parse_bus_stops(raw)

    assert [row.source_id for row in rows] == expected_ids
    assert dropped == {"bad_row": bad_rows}


def test_current_bus_csv_rejects_blank_stop_type():
    """신형 NODE_ID CSV는 정류소 유형이 필수다."""
    header = ["NODE_ID", *BUS_HEADER[1:]]

    raw = csv_bytes(
        header,
        [
            ["100", "01001", "신형정류소", "126.98", "37.58", ""],
        ],
    )

    with pytest.raises(
        ValueError,
        match="예상하지 못한 정류소타입",
    ):
        parse_bus_stops(raw)


def test_legacy_bus_csv_rejects_unknown_nonblank_type():
    """구형 형식도 알 수 없는 유형을 무조건 허용하지는 않는다."""
    raw = csv_bytes(
        BUS_HEADER,
        [
            ["100", "01001", "정류소", "126.98", "37.58", "알수없는유형"],
        ],
    )

    with pytest.raises(
        ValueError,
        match="예상하지 못한 정류소타입",
    ):
        parse_bus_stops(raw)


# -------------------------------------------------------
# 공식 CSV 스냅샷 재실행
# -------------------------------------------------------


def _local_sbiz_rows():
    """공식 CSV 준비 테스트용 6개 필수 카테고리."""
    return [
        ["s1", "편의점A", "G20405", "126.98", "37.58"],
        ["s2", "슈퍼마켓A", "G20404", "126.99", "37.58"],
        ["s3", "카페A", "I21201", "127.00", "37.58"],
        ["s4", "식당A", "I20101", "127.01", "37.58"],
        ["s5", "의원A", "Q10201", "127.02", "37.58"],
        ["s6", "약국A", "G21501", "127.03", "37.58"],
    ]


def test_local_facilities_retry_after_bus_failure(tmp_path, monkeypatch):
    """상가 성공·버스 실패 후 버스만 수정해 재실행할 수 있다."""
    sbiz_path = tmp_path / "sbiz.csv"
    bus_path = tmp_path / "bus.csv"

    sbiz_raw = sbiz_csv(_local_sbiz_rows())
    sbiz_path.write_bytes(sbiz_raw)

    # 첫 실행에서 버스 CSV에 잘못된 유형이 들어 있다.
    bus_path.write_bytes(
        csv_bytes(
            BUS_HEADER,
            [
                ["100", "01001", "정류소A", "126.98", "37.58", "잘못된유형"],
            ],
        )
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "local_facilities",
            "--sbiz",
            str(sbiz_path),
            "--bus",
            str(bus_path),
            "--sbiz-base-date",
            "2026-06-30",
            "--bus-base-date",
            "2026-06-30",
            "--root",
            str(tmp_path),
        ],
    )

    with pytest.raises(
        ValueError,
        match="예상하지 못한 정류소타입",
    ):
        prepare_local_main()

    collected = date.today().isoformat()

    sbiz_folder = tmp_path / "raw" / SBIZ_SOURCE / collected
    bus_folder = tmp_path / "raw" / BUS_FILE_SOURCE / collected

    # 상가 스냅샷만 생성되어 있다.
    assert sbiz_folder.is_dir()
    assert not bus_folder.exists()

    original_manifest, original_files = read_snapshot(sbiz_folder)

    assert original_files["source.csv"] == sbiz_raw

    # 버스 CSV 수정
    bus_raw = csv_bytes(
        BUS_HEADER,
        [
            ["100", "01001", "정류소A", "126.98", "37.58", "가로변"],
        ],
    )
    bus_path.write_bytes(bus_raw)

    # 같은 날짜에 다시 실행해도 성공해야 한다.
    prepare_local_main()

    assert sbiz_folder.is_dir()
    assert bus_folder.is_dir()

    current_manifest, current_files = read_snapshot(sbiz_folder)
    bus_manifest, bus_files = read_snapshot(bus_folder)

    # 기존 상가 스냅샷은 변경되지 않는다.
    assert current_manifest == original_manifest
    assert current_files == original_files

    # 수정한 버스 파일은 정상 저장된다.
    assert bus_files["source.csv"] == bus_raw
    assert bus_manifest["source"] == BUS_FILE_SOURCE


def test_local_facilities_retry_after_interrupted_snapshot_write(tmp_path, monkeypatch):
    path = tmp_path / "sbiz.csv"
    raw = sbiz_csv(_local_sbiz_rows())
    path.write_bytes(raw)
    target = tmp_path / "raw" / SBIZ_SOURCE / date.today().isoformat()
    options = {
        "root": tmp_path,
        "path": path,
        "source": SBIZ_SOURCE,
        "source_url": SBIZ_URL,
        "base_date": "2026-06-30",
    }
    write_text = Path.write_text

    def interrupt_manifest_write(file, *args, **kwargs):
        if file.name == "manifest.json":
            assert file.with_name("source.csv").read_bytes() == raw
            raise KeyboardInterrupt
        return write_text(file, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", interrupt_manifest_write)
        with pytest.raises(KeyboardInterrupt):
            prepare_one(**options)

    assert not target.exists()
    assert prepare_one(**options) == target
    manifest, files = read_snapshot(target)
    assert manifest["row_count"] == len(_local_sbiz_rows())
    assert files == {"source.csv": raw}
    assert set(target.parent.iterdir()) == {target}


def test_local_bus_normalizes_week_date_and_loads_legacy_manifest(migrated_db, tmp_path):
    path = tmp_path / "bus.csv"
    raw = csv_bytes(BUS_HEADER, [["100", "01001", "가정류소", "126.98", "37.58", "가로변"]])
    path.write_bytes(raw)
    options = {
        "root": tmp_path,
        "path": path,
        "source": BUS_FILE_SOURCE,
        "source_url": BUS_URL,
    }
    folder = prepare_one(**options, base_date="2026-W27-2")
    manifest, files = read_snapshot(folder)
    assert manifest["base_date"] == "2026-06-30"
    assert files == {"source.csv": raw}
    assert prepare_one(**options, base_date="2026-06-30") == folder

    # 이전 버전이 원문 그대로 기록한 스냅샷도 같은 기준일로 처리한다.
    manifest["base_date"] = "2026-W27-2"
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert prepare_one(**options, base_date="2026-06-30") == folder
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        result = load_bus_stops(conn, folder)
        stored = conn.execute("SELECT base_date FROM bus_stop").fetchone()
    assert result.loaded == {"all": 1}
    assert stored == (date(2026, 6, 30),)


def test_local_facilities_refuses_changed_existing_snapshot(
    tmp_path,
):
    """같은 날짜에 원본 또는 메타데이터가 달라지면 덮어쓰지 않는다."""
    path = tmp_path / "sbiz.csv"

    original = sbiz_csv(_local_sbiz_rows())
    path.write_bytes(original)

    folder = prepare_one(
        root=tmp_path,
        path=path,
        source=SBIZ_SOURCE,
        source_url=SBIZ_URL,
        base_date="2026-06-30",
    )

    original_manifest, original_files = read_snapshot(folder)

    # 같은 날짜에 원본 내용 변경
    changed_rows = _local_sbiz_rows()
    changed_rows[0][1] = "편의점이름변경"

    path.write_bytes(sbiz_csv(changed_rows))

    with pytest.raises(
        FileExistsError,
        match="다른 내용의 스냅샷",
    ):
        prepare_one(
            root=tmp_path,
            path=path,
            source=SBIZ_SOURCE,
            source_url=SBIZ_URL,
            base_date="2026-06-30",
        )

    # 원본을 되돌려도 기준일이 다르면 재사용 불가
    path.write_bytes(original)

    with pytest.raises(
        FileExistsError,
        match="다른 내용의 스냅샷",
    ):
        prepare_one(
            root=tmp_path,
            path=path,
            source=SBIZ_SOURCE,
            source_url=SBIZ_URL,
            base_date="2026-07-01",
        )

    # 기존 스냅샷은 그대로 유지
    current_manifest, current_files = read_snapshot(folder)

    assert current_manifest == original_manifest
    assert current_files == original_files


def test_local_facilities_rejects_corrupted_existing_snapshot(
    tmp_path,
):
    """기존 파일의 SHA-256이 다르면 재사용하지 않는다."""
    path = tmp_path / "sbiz.csv"
    path.write_bytes(sbiz_csv(_local_sbiz_rows()))

    folder = prepare_one(
        root=tmp_path,
        path=path,
        source=SBIZ_SOURCE,
        source_url=SBIZ_URL,
        base_date="2026-06-30",
    )

    # manifest의 체크섬을 바꾸지 않고 원본 파일만 손상
    (folder / "source.csv").write_bytes(b"corrupted")

    with pytest.raises(
        ValueError,
        match="sha256 불일치",
    ):
        prepare_one(
            root=tmp_path,
            path=path,
            source=SBIZ_SOURCE,
            source_url=SBIZ_URL,
            base_date="2026-06-30",
        )
