"""서울시 공동주택 아파트 정보(OA-15818, OpenAptInfo) 행 해석·적재 (S6a, D1-E)."""

import psycopg
import pytest
from s6a_fixtures import (
    APT_SOURCE,
    CHEONGUN,
    COLLECTED,
    apt_page,
    apt_row,
    apt_snapshot,
    seed_dongs,
    world_complexes,
)

from sari.data import apartments
from sari.data.adm_dong import LoadHeldError
from sari.data.apartments import load_apartments, parse_complex
from sari.data.jibun import Jibun
from sari.data.snapshot import write_snapshot

# ── 행 해석(순수) ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("daddr", "jibun"),
    [
        ("857", Jibun(False, 857, 0)),
        ("20-2", Jibun(False, 20, 2)),
        ("서울시 노원구 월계2동 940번지", Jibun(False, 940, 0)),
    ],
)
def test_jibun_comes_from_detail_address_in_its_real_shapes(daddr, jibun):
    c = parse_complex(apt_row(DADDR=daddr))

    assert (c.jibun, c.status) == (jibun, "ok")
    assert (c.apt_cd, c.name, c.sgg, c.emd) == (
        "A13876112",
        "송파파인타운13단지",
        "송파구",
        "장지동",
    )
    assert (c.lon, c.lat) == (127.1291789, 37.4768967)


def test_legal_dong_address_is_used_when_filled():
    c = parse_complex(apt_row(APT_STDG_ADDR="서울특별시 송파구 장지동 860", DADDR="857"))

    assert c.jibun == Jibun(False, 860, 0)
    assert c.address == "서울특별시 송파구 장지동 860"


def test_name_only_detail_address_has_no_jibun():
    # 샘플 1번 행처럼 DADDR에 단지 이름만 있으면 지번으로 맞출 수 없다(도로명 → 지번은 지오코더 몫).
    c = parse_complex(apt_row(DADDR="우리유앤미아파트"))

    assert (c.jibun, c.status) == (None, "no_jibun")


@pytest.mark.parametrize(
    ("x", "y"), [("", "37.5"), ("abc", "37.5"), ("127.0", "NaN"), ("inf", "37.5")]
)
def test_unreadable_coordinates_are_bad(x, y):
    c = parse_complex(apt_row(XCRD=x, YCRD=y))

    assert (c.lon, c.lat, c.status) == (None, None, "bad_coord")


def test_complex_not_in_use_is_inactive_before_anything_else():
    c = parse_complex(apt_row(USE_YN="N", XCRD="", DADDR="우리유앤미아파트"))

    assert c.status == "inactive"


def test_renamed_field_is_an_error_not_a_blank():
    raw = apt_row()
    del raw["DADDR"]

    with pytest.raises(ValueError, match="DADDR"):
        parse_complex(raw)


# ── 적재(PostGIS) ──────────────────────────────────────────


@pytest.fixture
def conn(migrated_db):
    with psycopg.connect(migrated_db) as c:
        seed_dongs(c)
        yield c


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def test_load_finds_beop_codes_by_dong_name_and_flags_unusable_complexes(conn, tmp_path):
    result = load_apartments(conn, apt_snapshot(tmp_path, world_complexes()), max_bad_share=0.5)

    assert result.statuses == {
        "ok": 7,
        "no_jibun": 1,
        "unknown_dong": 1,
        "bad_coord": 2,
        "inactive": 1,
    }
    got = conn.execute(
        "SELECT beop_cd10, san, main_no, sub_no, ST_X(geom), ST_Y(geom) FROM apt_complex"
        " WHERE apt_cd = 'A10000001'"
    ).fetchone()
    assert got == (CHEONGUN, False, 12, 3, 127.003, 37.581)
    # 좌표가 서울 경계(행정동 폴리곤의 합) 밖이면 좌표를 버리고 bad_coord다.
    outside = conn.execute("SELECT status, geom FROM apt_complex WHERE apt_cd = 'A10000012'")
    assert outside.fetchone() == ("bad_coord", None)


def test_too_many_unplaceable_complexes_write_nothing(conn, tmp_path):
    # bad_coord 2 + unknown_dong 1 = 3/12(25%) > 기본 한도 5%
    with pytest.raises(ValueError, match="한도") as exc:
        load_apartments(conn, apt_snapshot(tmp_path, world_complexes()))

    assert exc.value.code == "bad_share"
    assert _count(conn, "apt_complex") == 0
    assert _count(conn, "load_unit") == 0


def test_rows_must_add_up_to_the_api_total(conn, tmp_path):
    rows = world_complexes()
    folder = write_snapshot(
        tmp_path,
        APT_SOURCE,
        COLLECTED,
        {"0001.json": apt_page(rows[:5], total=len(rows))},  # 2쪽 이후가 빠졌다
        source_url="https://example.com",
        base_date=COLLECTED.isoformat(),
        row_count=5,
    )

    with pytest.raises(ValueError, match="list_total_count") as exc:
        load_apartments(conn, folder, max_bad_share=1.0)

    assert exc.value.code == "total_mismatch"
    assert _count(conn, "apt_complex") == 0


def test_reload_is_idempotent_and_a_halved_list_is_held(conn, tmp_path):
    rows = [
        apt_row(APT_CD=f"A{i:08d}", SGG_ADDR="중구", EMD_ADDR="소공동", DADDR=str(i + 1),
                XCRD="127.02", YCRD="37.58")
        for i in range(10)
    ]  # fmt: skip

    first = load_apartments(conn, apt_snapshot(tmp_path / "a", rows))
    second = load_apartments(conn, apt_snapshot(tmp_path / "b", rows))
    with pytest.raises(LoadHeldError):
        load_apartments(conn, apt_snapshot(tmp_path / "c", rows[:4]))

    assert first == second
    assert _count(conn, "apt_complex") == 10  # 보류된 목록은 쓰지 않았다


def test_checksum_tells_where_a_null_is(conn, tmp_path):
    # LOW 12(S6a 리뷰): concat_ws는 NULL을 건너뛰어 (본번 5, 부번 NULL)과 (NULL, 5)가 같아진다.
    load_apartments(conn, apt_snapshot(tmp_path, world_complexes()), max_bad_share=0.5)
    code = "A10000008"  # no_jibun: 지번 열이 비어 있어도 된다
    conn.execute("UPDATE apt_complex SET main_no = 5, sub_no = NULL WHERE apt_cd = %s", (code,))
    (before,) = conn.execute(apartments._CHECKSUM).fetchone()
    conn.execute("UPDATE apt_complex SET main_no = NULL, sub_no = 5 WHERE apt_cd = %s", (code,))
    (after,) = conn.execute(apartments._CHECKSUM).fetchone()

    assert before != after


def test_checksum_covers_every_column(conn, tmp_path):
    load_apartments(conn, apt_snapshot(tmp_path, world_complexes()), max_bad_share=0.5)
    (before,) = conn.execute(apartments._CHECKSUM).fetchone()
    conn.execute("UPDATE apt_complex SET address = address || ' ' WHERE apt_cd = 'A10000001'")
    (after,) = conn.execute(apartments._CHECKSUM).fetchone()

    assert before != after


def test_staging_table_is_analyzed(conn, tmp_path, monkeypatch):
    # MEDIUM 8(S6a 리뷰): 채운 임시 표를 ANALYZE해야 reltuples가 -1이 아니다.
    seen = {}
    stage = apartments._stage

    def spy(c, complexes):
        stage(c, complexes)
        seen.update(
            c.execute(
                "SELECT relname, reltuples FROM pg_class"
                " WHERE relpersistence = 't' AND relname = 's6a_apt'"
            ).fetchall()
        )

    monkeypatch.setattr(apartments, "_stage", spy)
    load_apartments(conn, apt_snapshot(tmp_path, world_complexes()), max_bad_share=0.5)

    assert seen == {"s6a_apt": 12}
