"""건물·단지 후보 적재·좌표 매칭·역 도보·점수·보고 (S6a, PostGIS 통합).

세계는 s6a_fixtures 설명을 본다. 후보는 아파트 6(A1~A6), 오피스텔 1(O1), 연립다세대 3(R1~R3)이다.
"""

import hashlib
import json
import re
import shutil
import struct
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from s6a_fixtures import (
    A1,
    A2,
    A3,
    A4,
    A5,
    A6,
    GA,
    NA,
    O1,
    R1,
    R2,
    R3,
    R4,
    R5,
    R6,
    SINGYO,
    apt_snapshot,
    rent_snapshot,
    seed_amenity_and_bus,
    seed_dongs,
    world_complexes,
    world_contracts,
    write_graph,
)

from sari.commute.build import file_sha256
from sari.commute.calc import dong_station_walk
from sari.commute.graph import load_graph
from sari.data import building_release, buildings
from sari.data.adm_dong import LoadHeldError
from sari.data.apartments import load_apartments
from sari.data.building_address import read_base_links
from sari.data.buildings import (
    MAX_POINT_CHUNK,
    building_report,
    compute_building_points,
    load_buildings,
    station_points,
)
from sari.data.buildings import main as buildings_main
from sari.data.rent import SOURCE, load_rent
from sari.data.rent_clean import API_KEY, natural_key
from sari.data.snapshot import read_snapshot, write_snapshot
from sari.db.migrate import MIGRATIONS_DIR, apply_migrations, ensure_login_role
from sari.scores import compute_dong_scores, score_points
from tests.test_rent_clean import raw_row

CANDIDATES = {"아파트": 6, "오피스텔": 1, "연립다세대": 3}
PERIOD = (date(2025, 9, 1), date(2026, 8, 31))


@dataclass
class World:
    conn: psycopg.Connection
    dsn: str
    raw_root: Path  # raw/seoul-rent/<수집일>/이 이 아래에 있다
    apt: Path  # OA-15818 스냅샷 폴더
    tmp: Path


@pytest.fixture
def world(migrated_db, tmp_path):
    raw_root = tmp_path / "data"
    with psycopg.connect(migrated_db) as conn:
        seed_dongs(conn)
        # 통계 기간 12개월 모두 world_contracts에 실제 계약이 있어 load_rent가 달마다 적재한다.
        load_rent(conn, rent_snapshot(raw_root, world_contracts()), expected_dongs=3)
        apt = apt_snapshot(tmp_path / "apt", world_complexes())
        load_apartments(conn, apt, max_bad_share=0.5)
        yield World(conn, migrated_db, raw_root, apt, tmp_path)


def _load(w: World, **kw):
    w.conn.commit()  # 적재기는 열린 트랜잭션이 없는 연결만 받는다
    return load_buildings(w.conn, w.raw_root, **kw)


def _points(w: World, graph, sha: str, **kw):
    w.conn.commit()
    return compute_building_points(w.conn, graph, sha, **kw)


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def _buildings(conn) -> dict[str, tuple]:
    """키 → (유형, 표시 이름, 행정동, 판정 출처, 매칭 방법, 신뢰도, 매칭 실패 사유, 좌표 있음)."""
    rows = conn.execute(
        "SELECT building_key, housing_type, display_name, adm_cd10, adm_source, match_method,"
        " match_confidence, match_miss, geom IS NOT NULL FROM building"
    ).fetchall()
    return {r[0]: r[1:] for r in rows}


def _dongs(conn, key: str) -> list[str]:
    rows = conn.execute(
        "SELECT adm_cd10 FROM building_dong WHERE building_key = %s ORDER BY 1", (key,)
    ).fetchall()
    return [r[0] for r in rows]


def test_every_stats_month_is_loaded_with_its_real_contract_count(world):
    # S1b의 빠진 달 검사를 가짜 행 수로 통과시키지 않는다. 세계의 모든 달은 load_rent로 실제
    # 계약을 적재한 것이고 load_unit.row_count는 그 달의 rent_contract 행 수와 같아야 한다.
    rows = world.conn.execute(
        "SELECT to_char(m, 'YYYY-MM'), u.row_count,"
        " (SELECT count(*) FROM rent_contract c WHERE c.contract_month = to_char(m, 'YYYY-MM'))"
        " FROM generate_series(%s::date, %s::date, interval '1 month') m"
        " LEFT JOIN load_unit u ON u.source = %s AND u.unit = to_char(m, 'YYYY-MM')"
        " ORDER BY 1",
        (*PERIOD, SOURCE),
    ).fetchall()

    assert len(rows) == 12
    assert [(month, n) for month, n, actual in rows if n != actual or not actual] == []


# ── 후보 기준·지번 정규화 ───────────────────────────────────


def test_candidates_need_three_wolse_contracts_in_the_stats_period(world):
    result = _load(world)

    assert result.candidates == CANDIDATES
    assert set(_buildings(world.conn)) == {A1, A2, A3, A4, A5, A6, O1, R1, R2, R3}
    # R2는 딱 3건이라 들어간다. R4(월세 2 + 전세 2)·R5(기간 안 2 + 기간 전 1)는 빠진다.
    assert result.below_threshold == {"아파트": 0, "오피스텔": 0, "연립다세대": 2}
    # R6은 3건이지만 면적 구간마다 1건이라 통계 행이 없다. 가격을 낼 수 없으니 후보가 아니다.
    assert result.no_band_stats == {"아파트": 0, "오피스텔": 0, "연립다세대": 1}
    assert (result.period_start, result.period_end) == PERIOD
    assert result.excluded == {}


def test_threshold_is_configurable(world):
    result = _load(world, min_contracts=2)

    assert {R4, R5} <= set(_buildings(world.conn))  # 월세·기간 안 계약만 2건씩
    assert result.candidates["연립다세대"] == 5
    assert result.no_band_stats["연립다세대"] == 1  # R6은 구간마다 1건


def test_every_candidate_keeps_at_least_one_band_of_stats(world):
    _load(world)

    no_stats = world.conn.execute(
        "SELECT building_key FROM building b WHERE NOT EXISTS"
        " (SELECT 1 FROM building_stats s WHERE s.building_key = b.building_key)"
    ).fetchall()

    assert no_stats == []
    assert R6 not in _buildings(world.conn)


def test_jibun_variants_collapse_and_lookalike_lots_stay_apart(world):
    _load(world)
    n = dict(world.conn.execute("SELECT building_key, sum(n) FROM building_stats GROUP BY 1"))

    assert n[A1] == 3  # 0012-0003 · 12-3 · 012-03 은 한 건물
    assert (n[R1], n[R2], n[R3]) == (4, 3, 4)  # 45, 산45, 4-5 는 서로 다른 건물
    assert n[O1] == 4  # A1과 같은 지번이라도 오피스텔은 다른 건물


def test_stats_percentiles_match_hand_computation(world):
    _load(world)
    got = world.conn.execute(
        "SELECT rent_p25, rent_p50, rent_p75, deposit_p25, deposit_p50, deposit_p75, n,"
        " latest_contract, build_year, period_start, period_end FROM building_stats"
        " WHERE building_key = %s AND area_band = 'le33'",
        (R1,),
    ).fetchone()
    bands = world.conn.execute(
        "SELECT area_band, n, rent_p50 FROM building_stats WHERE building_key = %s", (A2,)
    ).fetchall()

    # 월세 40·50·60·70, 보증금 500·1000·1000·2000 → percentile_cont(선형 보간)
    assert [float(v) for v in got[:6]] == [47.5, 55, 62.5, 875, 1000, 1250]
    assert got[6:] == (4, date(2026, 5, 10), 2015, *PERIOD)
    # A2는 구간마다 4·1·1건이라 후보 기준(3건) 미만 구간은 통계를 두지 않는다.
    assert [(b[0], b[1], float(b[2])) for b in bands] == [("le33", 4, 95)]


def test_stats_keep_the_median_exclusive_area_for_the_s6b_response(world):
    # S6b 응답의 전용면적(area_m2). R1은 23㎡ 넷, A2 le33은 25㎡ 넷(45·84㎡는 구간 밖).
    _load(world)
    got = dict(
        world.conn.execute(
            "SELECT building_key, area_m2_p50 FROM building_stats"
            " WHERE building_key = ANY(%s) AND area_band = 'le33'",
            ([R1, A2],),
        ).fetchall()
    )

    assert {k: float(v) for k, v in got.items()} == {R1: 23.0, A2: 25.0}


def test_display_name_falls_back_to_dong_jibun_and_type(world):
    _load(world)
    names = {key: row[1] for key, row in _buildings(world.conn).items()}

    assert names[A1] == "청운아파트"
    assert names[R1] == "신교동 45 연립다세대"  # 이름이 "45", "(45)", "45번지", 빈 값뿐
    assert names[R2] == "신교동 산45 연립다세대"
    assert names[R3] == "가나빌라"  # "가나빌라" 3, "가나 빌라" 1


# ── 행정동 판정 ────────────────────────────────────────────


def test_shared_beop_building_lists_every_candidate_dong(world):
    _load(world)
    b = _buildings(world.conn)

    assert b[O1][2:4] == (None, "shared_beop")
    assert _dongs(world.conn, O1) == [GA, NA]
    assert b[R1][2:4] == (NA, "beop_map_unique")
    assert _dongs(world.conn, R1) == [NA]


def test_apartment_point_decides_the_dong_of_a_shared_beop(world):
    _load(world)

    assert _buildings(world.conn)[A1][2:4] == (NA, "point_in_polygon")
    assert _dongs(world.conn, A1) == [NA]


# ── 아파트 좌표(D1: OA-15818만) ─────────────────────────────


def test_apartments_match_oa15818_by_jibun_with_a_reason_for_each_miss(world):
    _load(world)
    b = _buildings(world.conn)
    a4 = world.conn.execute(
        "SELECT ST_X(geom), ST_Y(geom) FROM building WHERE building_key = %s", (A4,)
    )

    assert b[A1][4:] == ("oa15818_jibun", "high", None, True)
    assert b[A2][4:] == ("oa15818_jibun", "high", None, True)  # DADDR "…857번지"
    assert b[A4][4:] == ("oa15818_jibun_multi", "medium", None, True)  # 분양·임대 단지 둘
    assert a4.fetchone() == pytest.approx((127.0201, 37.58005))  # 두 단지의 가운데
    assert b[A3][4:] == (None, None, "no_complex", False)
    assert b[A5][4:] == (None, None, "point_outside_beop", False)  # 단지 좌표가 가동 안
    assert b[A6][4:] == (None, None, "ambiguous_jibun", False)  # 같은 지번 두 단지가 1km 넘게
    assert b[A6][2:4] == (b[A3][2], "beop_map_unique")


def test_only_apartments_get_coordinates(world):
    _load(world)
    typed = world.conn.execute("SELECT DISTINCT housing_type FROM building WHERE geom IS NOT NULL")

    assert typed.fetchall() == [("아파트",)]
    # O1은 OA-15818 단지가 있는 A1과 같은 지번이지만 좌표를 받지 않는다. DB도 막는다.
    assert _buildings(world.conn)[O1][-1] is False
    with pytest.raises(psycopg.errors.CheckViolation), world.conn.transaction():
        world.conn.execute(
            "UPDATE building SET geom = ST_SetSRID(ST_MakePoint(127.003, 37.581), 4326),"
            " match_method = 'oa15818_jibun', match_confidence = 'high'"
            " WHERE building_key = %s",
            (O1,),
        )


# ── 재적재·가드·실패 ────────────────────────────────────────


def _tables(conn) -> dict[str, list]:
    return {
        "units": conn.execute(
            "SELECT unit, row_count, checksum FROM load_unit WHERE source = 'building' ORDER BY 1"
        ).fetchall(),
        "building": conn.execute(
            "SELECT building_key, display_name, adm_cd10, adm_source, ST_AsText(geom),"
            " match_method, match_confidence, match_miss FROM building ORDER BY 1"
        ).fetchall(),
        "dong": conn.execute("SELECT * FROM building_dong ORDER BY 1, 2").fetchall(),
        "stats": conn.execute("SELECT * FROM building_stats ORDER BY 1, 2").fetchall(),
    }


def test_reload_with_the_same_inputs_is_idempotent(world):
    first = _load(world)
    tables = _tables(world.conn)
    second = _load(world)

    assert first == second
    assert _tables(world.conn) == tables
    assert {u[:2] for u in tables["units"]} == {("아파트", 6), ("연립다세대", 3), ("오피스텔", 1)}


def test_type_whose_candidates_halve_is_held_and_raises_after_commit(world):
    _load(world)

    # 기준 4건: 아파트 6 → 1(절반 밑, 보류), 오피스텔 1 → 1, 연립다세대 3 → 2(교체)
    with pytest.raises(LoadHeldError) as exc:
        _load(world, min_contracts=4)

    assert exc.value.result.held == ["아파트"]
    assert exc.value.result.replaced == ["연립다세대", "오피스텔"]
    keys = set(_buildings(world.conn))
    assert {A1, A3, A4, A5, A6} <= keys  # 아파트는 직전 그대로
    assert R2 not in keys
    assert {R1, R3, O1} <= keys


def test_first_load_with_an_empty_type_writes_nothing(world):
    with pytest.raises(ValueError, match="후보") as exc:
        _load(world, min_contracts=5)

    assert exc.value.code == "empty_type"
    assert _count(world.conn, "building") == 0


def test_load_needs_rent_stats_for_the_period(migrated_db, tmp_path):
    with psycopg.connect(migrated_db) as conn:
        seed_dongs(conn)
        with pytest.raises(ValueError, match="rent_stats") as exc:
            load_buildings(conn, tmp_path)

    assert exc.value.code == "no_rent_stats"


def test_missing_rent_raw_snapshot_fails_loudly(world):
    shutil.rmtree(world.raw_root / "raw" / "seoul-rent")

    with pytest.raises(ValueError, match="원본") as exc:
        _load(world)

    assert exc.value.code == "rent_raw_missing"


def test_contract_missing_from_its_raw_snapshot_fails_loudly(world):
    world.conn.execute(
        "INSERT INTO rent_contract (natural_key, contract_month, beop_cd10, housing_type,"
        " jibun_main, jibun_sub, area_m2, deposit_man, rent_man, contract_date, new_renewal)"
        " VALUES (%s, '2026-05', %s, '연립다세대', '0077', '0000', 20, 500, 50,"
        " DATE '2026-05-11', '신규')",
        ("f" * 64, SINGYO),
    )
    world.conn.commit()

    with pytest.raises(ValueError, match="지번구분") as exc:
        _load(world)

    assert exc.value.code == "lot_kind_missing"
    assert _count(world.conn, "building") == 0


def test_unusable_jibun_share_over_the_limit_rolls_back(world):
    world.conn.execute(
        "UPDATE rent_contract SET jibun_main = 'x' WHERE housing_type = '연립다세대'"
    )
    world.conn.commit()

    with pytest.raises(ValueError, match="한도") as exc:
        _load(world)

    assert exc.value.code == "jibun_share"
    assert _count(world.conn, "building") == 0


def test_a_few_unusable_contracts_are_counted_and_skipped(world):
    world.conn.execute(
        "UPDATE rent_contract SET jibun_main = 'x' WHERE natural_key ="
        " (SELECT min(natural_key) FROM rent_contract WHERE jibun_main = '0007' AND rent_man > 0)"
    )
    # 매핑표에 없는 법정동은 원본을 찾기 전에 뺀다.
    world.conn.execute(
        "INSERT INTO rent_contract (natural_key, contract_month, beop_cd10, housing_type,"
        " jibun_main, jibun_sub, area_m2, deposit_man, rent_man, contract_date, new_renewal)"
        " VALUES (%s, '2026-05', '1111099900', '아파트', '0001', '0000', 20, 500, 50,"
        " DATE '2026-05-11', '신규')",
        ("e" * 64,),
    )
    world.conn.commit()

    result = _load(world, max_drop_share=0.1)

    assert result.excluded == {"bad_jibun": 1, "unmapped_beop": 1}
    assert result.candidates == CANDIDATES


# ── 역 도보·점수(좌표가 있는 건물만, 일괄 계산) ────────────────


@pytest.fixture
def scored(world):
    _load(world)
    seed_amenity_and_bus(world.conn)
    path = write_graph(world.tmp / "commute_graph_v1.json")
    graph = load_graph(path)
    compute_dong_scores(world.conn, station_points(graph), "test", expected_dongs=3)
    world.conn.commit()
    return world, graph, file_sha256(path)


def _geom_points(conn) -> list[tuple[str, float, float]]:
    return conn.execute(
        "SELECT building_key, ST_X(geom), ST_Y(geom) FROM building WHERE geom IS NOT NULL"
        " ORDER BY 1"
    ).fetchall()


def _points_rows(conn) -> tuple[list, list]:
    walks = conn.execute(
        "SELECT building_key, rank, station_id, walk_min, straight_km"
        " FROM building_station_walk ORDER BY 1, 2"
    ).fetchall()
    scores = conn.execute(
        "SELECT building_key, amenity_score, transit_score, amenity_counts, transit_inputs,"
        " inputs_version, graph_sha256 FROM building_score ORDER BY 1"
    ).fetchall()
    return walks, scores


def test_station_walk_is_stored_only_for_buildings_with_coordinates(scored):
    w, graph, sha = scored

    result = _points(w, graph, sha)
    walks, _ = _points_rows(w.conn)

    assert result.buildings == 3
    assert {row[0] for row in walks} == {A1, A2, A4}
    expected = dong_station_walk(
        {key: (lat, lon) for key, lon, lat in _geom_points(w.conn)}, graph.stations.values()
    )
    for key, walk in expected.items():
        got = [row for row in walks if row[0] == key]
        assert [(r[1], r[2]) for r in got] == [(i, s) for i, (s, _) in enumerate(walk.stations, 1)]
        assert [r[3] for r in got] == pytest.approx([m for _, m in walk.stations])
        assert got[0][4] == pytest.approx(walk.nearest_km)
    graphs = w.conn.execute("SELECT DISTINCT graph_sha256 FROM building_score").fetchall()
    assert graphs == [(sha,)]


def test_scores_are_s3_scores_of_the_same_point(scored):
    w, graph, sha = scored

    _points(w, graph, sha)
    _, scores = _points_rows(w.conn)
    expected = score_points(w.conn, _geom_points(w.conn), station_points(graph))

    stored = {row[0]: row[1:] for row in scores}
    assert set(stored) == {A1, A2, A4}
    for key, s in expected.items():
        assert stored[key][:2] == (s.amenity_score, s.transit_score)
        assert stored[key][3]["stations_800"] == s.transit.stations_800
    # dong_score처럼 0(주변에 없음)과 null(서울 전체에 자료 없음)을 가른다.
    assert stored[A1][2] == {
        "convenience_store": 1,
        "supermarket": None,
        "cafe": 1,
        "restaurant": None,
        "clinic": None,
        "pharmacy": None,
    }
    assert stored[A2][2]["convenience_store"] == 0
    assert stored[A1][4].startswith(f"graph={sha}")


def test_point_chunks_give_the_same_rows_and_are_capped(scored):
    w, graph, sha = scored

    small = _points(w, graph, sha, chunk_size=1)
    rows = _points_rows(w.conn)
    full = _points(w, graph, sha)

    assert (small.chunks, full.chunks) == (3, 1)
    assert _points_rows(w.conn) == rows  # 다시 계산해도 행이 늘지 않는다
    for bad in (0, MAX_POINT_CHUNK + 1):
        with pytest.raises(ValueError, match="chunk_size"):
            _points(w, graph, sha, chunk_size=bad)


def test_points_refuse_to_run_without_dong_scores_and_keep_old_rows(scored):
    w, graph, sha = scored
    _points(w, graph, sha)
    w.conn.execute("DELETE FROM dong_score")
    w.conn.commit()

    with pytest.raises(ValueError, match="dong_score"):
        _points(w, graph, sha)

    assert _count(w.conn, "building_score") == 3


# ── 보고·CLI·권한 ──────────────────────────────────────────


def test_report_counts_candidates_and_the_apartment_match_rate(scored):
    w, graph, sha = scored
    before = building_report(w.conn)
    _points(w, graph, sha)

    report = building_report(w.conn)

    assert before.points_missing == 3
    assert report.points_missing == 0
    assert report.period == PERIOD
    assert report.candidates == CANDIDATES
    assert report.with_geom == {"아파트": 3, "오피스텔": 0, "연립다세대": 0}
    assert report.apartment_match_rate == 0.5
    assert report.apartment_misses == {
        "ambiguous_jibun": 1,
        "no_complex": 1,
        "point_outside_beop": 1,
    }
    assert [(m[0], m[2]) for m in report.apartment_miss_list] == [
        (A3, "no_complex"),
        (A5, "point_outside_beop"),
        (A6, "ambiguous_jibun"),
    ]
    assert report.adm_source == {"beop_map_unique": 8, "point_in_polygon": 1, "shared_beop": 1}
    assert report.complex_status == {
        "bad_coord": 2,
        "inactive": 1,
        "no_jibun": 1,
        "ok": 7,
        "unknown_dong": 1,
    }


def _cli_load(w: World, graph: Path | None, *extra: str) -> None:
    """기존 테스트 세계에서 건물 적재 CLI를 실행한다."""
    buildings_main(
        [
            "load",
            "--apt",
            str(w.apt),
            "--rent-raw",
            str(w.raw_root),
            *(("--graph", str(graph)) if graph is not None else ()),
            "--max-bad-share",
            "0.5",
            *extra,
        ]
    )


@pytest.fixture
def cli_world(world, monkeypatch):
    """CLI가 쓸 그래프와 dong_score까지 준비한 세계."""
    monkeypatch.setenv("DATABASE_URL", world.dsn)
    seed_amenity_and_bus(world.conn)
    graph = write_graph(world.tmp / "graph.json")
    compute_dong_scores(world.conn, station_points(load_graph(graph)), "t", expected_dongs=3)
    world.conn.commit()  # CLI는 다른 연결이다
    return world, graph


@pytest.mark.parametrize("partial_new_pair", [False, True])
def test_cli_load_shares_the_api_default_graph(cli_world, monkeypatch, capsys, partial_new_pair):
    from sari.commute import build

    world, graph = cli_world
    canonical = world.tmp / "new" / graph.name
    monkeypatch.setattr(build, "DEFAULT_OUT", canonical)
    monkeypatch.setattr(build, "LEGACY_OUT", graph)
    monkeypatch.delenv("SARI_COMMUTE_GRAPH", raising=False)
    monkeypatch.delenv("SARI_DONG_WALK", raising=False)
    if partial_new_pair:
        graph.with_name(build.DONG_WALK_FILE).touch()
        canonical.parent.mkdir()
        canonical.write_bytes(b"incomplete graph")

    _cli_load(world, None)

    assert json.loads(capsys.readouterr().out)["report"]["points_missing"] == 0


def test_cli_load_runs_every_step_and_report_prints_json(world, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", world.dsn)
    seed_amenity_and_bus(world.conn)
    graph = write_graph(world.tmp / "graph.json")
    compute_dong_scores(world.conn, station_points(load_graph(graph)), "t", expected_dongs=3)
    world.conn.commit()  # CLI는 다른 연결이다

    _cli_load(world, graph)
    loaded = json.loads(capsys.readouterr().out)  # load도 보고를 찍는다
    buildings_main(["report"])
    out = json.loads(capsys.readouterr().out)

    assert loaded["report"] == out
    assert loaded["load"]["no_band_stats"] == {"아파트": 0, "오피스텔": 0, "연립다세대": 1}
    assert out["candidates"] == CANDIDATES
    assert out["apartment_match_rate"] == 0.5
    assert out["points_missing"] == 0


@pytest.mark.parametrize("legacy_override", [False, True])
def test_cli_load_reports_low_apartment_match_rate(cli_world, capsys, legacy_override):
    w, graph = cli_world

    extra = ("--allow-low-match",) if legacy_override else ()
    _cli_load(w, graph, *extra)
    out = json.loads(capsys.readouterr().out)

    assert out["report"]["apartment_match_rate"] == 0.5
    assert out["report"]["points_missing"] == 0
    assert _count(w.conn, "building_score") == 3


@pytest.mark.parametrize("legacy_override", [False, True])
def test_cli_load_fails_when_points_are_missing(cli_world, monkeypatch, capsys, legacy_override):
    w, graph = cli_world
    monkeypatch.setattr(buildings, "compute_building_points", lambda *a, **kw: None)

    extra = ("--allow-low-match",) if legacy_override else ()

    with pytest.raises(SystemExit, match="points_missing"):
        _cli_load(w, graph, *extra)

    assert json.loads(capsys.readouterr().out)["report"]["points_missing"] == 3


@pytest.mark.parametrize(
    "break_input", ["missing_graph", "empty_dong_score", "partial_dong_score", "bad_chunk_size"]
)
def test_cli_load_checks_graph_and_dong_scores_before_writing(cli_world, break_input):
    w, graph = cli_world
    _cli_load(w, graph)
    before = _tables(w.conn)
    complexes = _count(w.conn, "apt_complex")
    walks, scores = _count(w.conn, "building_station_walk"), _count(w.conn, "building_score")
    extra: tuple[str, ...] = ()
    expected: type[Exception] = ValueError
    if break_input == "missing_graph":
        graph = w.tmp / "nope.json"
        expected = FileNotFoundError
    elif break_input == "empty_dong_score":
        w.conn.execute("DELETE FROM dong_score")
    elif (
        break_input == "partial_dong_score"
    ):  # 대표점을 옮기면(apply_rep_point) 그 동 행이 지워진다
        w.conn.execute("DELETE FROM dong_score WHERE adm_cd10 = %s", (GA,))
    else:  # bad_chunk_size
        extra = ("--allow-low-match", "--chunk-size", str(MAX_POINT_CHUNK + 1))
    w.conn.execute("DELETE FROM apt_complex")  # 단지 적재가 돌았다면 다시 채워진다
    w.conn.commit()

    with pytest.raises(expected):
        _cli_load(w, graph, *extra)

    assert _tables(w.conn) == before  # 건물·후보 동·통계 그대로
    assert (_count(w.conn, "building_station_walk"), _count(w.conn, "building_score")) == (
        walks,
        scores,
    )
    assert _count(w.conn, "apt_complex") == 0 != complexes  # 첫 쓰기(단지 적재) 전에 멈췄다


def test_cli_scores_replaced_apartments_even_when_another_type_is_held(cli_world):
    world, graph = cli_world
    _cli_load(world, graph)
    # R1·R2 계약을 지우면 연립다세대 후보가 3 → 1로 줄어 보류된다. 아파트는 다시 쓰인다.
    world.conn.execute(
        "DELETE FROM rent_contract WHERE beop_cd10 = %s AND housing_type = '연립다세대'"
        " AND ltrim(jibun_main, '0') = '45'",
        (SINGYO,),
    )
    world.conn.commit()

    with pytest.raises(LoadHeldError, match="연립다세대"):
        _cli_load(world, graph)

    assert _count(world.conn, "building_score") == 3  # 다시 쓴 아파트도 점수가 있다
    assert R1 in _buildings(world.conn)  # 보류된 연립다세대는 직전 그대로


def test_api_role_reads_building_tables_but_cannot_write(migrated_db):
    with psycopg.connect(migrated_db) as c:
        ensure_login_role(c, "sari_api", "sari_read", "test-only-password")
        c.commit()
    api_dsn = make_conninfo(migrated_db, user="sari_api", password="test-only-password")
    with psycopg.connect(api_dsn, autocommit=True) as c:
        for table in (
            "apt_complex",
            "building",
            "building_dong",
            "building_stats",
            "building_station_walk",
            "building_score",
        ):
            assert _count(c, table) == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"DELETE FROM {table}")  # noqa: S608


# ── 동시 실행·트랜잭션·키 일관성(DB 리뷰) ─────────────────────


def test_building_load_waits_for_a_running_rent_load(world):
    # 월세 적재(S1b)가 같은 advisory lock을 쥐고 있으면 그 사이 rent_contract를 읽지 않는다.
    with psycopg.connect(world.dsn) as rent_loader, rent_loader.transaction():
        rent_loader.execute("SELECT pg_advisory_xact_lock(hashtext('seoul-rent'))")
        world.conn.execute("SET lock_timeout = '300ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            _load(world)

    assert _count(world.conn, "building") == 0


def test_points_run_refuses_while_another_points_run_is_going(scored):
    w, graph, sha = scored
    with psycopg.connect(w.dsn, autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(hashtext('building'))")
        with pytest.raises(RuntimeError, match="점수 계산"):
            _points(w, graph, sha)
        # 연결을 닫아 풀면 서버가 비동기로 풀어 다음 실행이 아직 잠긴 것을 볼 수 있다
        # (CI 간헐 실패). 닫기 전에 직접 푼다.
        other.execute("SELECT pg_advisory_unlock(hashtext('building'))")

    assert _points(w, graph, sha).buildings == 3  # 잠금을 풀면 다시 돈다


def test_failed_chunk_keeps_the_previous_rows_of_later_buildings(scored, monkeypatch):
    w, graph, sha = scored
    _points(w, graph, sha)
    w.conn.execute("UPDATE building_score SET inputs_version = 'old'")
    calls = []

    def flaky(conn, points, stations):
        calls.append(points)
        if len(calls) == 2:
            raise RuntimeError("두 번째 묶음 실패")
        return score_points(conn, points, stations)

    monkeypatch.setattr("sari.data.buildings.score_points", flaky)
    with pytest.raises(RuntimeError, match="두 번째"):
        _points(w, graph, sha, chunk_size=1)

    versions = dict(w.conn.execute("SELECT building_key, inputs_version FROM building_score"))
    assert versions[A1] != "old"  # 첫 묶음은 새 값으로 바뀌었다
    assert versions[A2] == versions[A4] == "old"  # 나머지는 지우지 않고 예전 값 그대로
    assert _count(w.conn, "building_station_walk") == 9
    w.conn.commit()
    graph_file = w.tmp / "commute_graph_v1.json"
    with pytest.raises(ValueError, match="점수 구축 입력"):
        building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_file)


def test_loads_refuse_a_connection_with_an_open_transaction(scored):
    w, graph, sha = scored
    w.conn.execute("SELECT 1")  # 묵시적 트랜잭션이 열린다

    with pytest.raises(ValueError, match="트랜잭션"):
        load_buildings(w.conn, w.raw_root)
    with pytest.raises(ValueError, match="트랜잭션"):
        compute_building_points(w.conn, graph, sha)
    w.conn.rollback()


@pytest.mark.parametrize(
    "change",
    ["san = NOT san", "main_no = main_no + 1", "sub_no = 9", "housing_type = '오피스텔'"],
)
def test_building_key_must_match_its_columns(world, change):
    _load(world)

    with pytest.raises(psycopg.errors.CheckViolation), world.conn.transaction():
        world.conn.execute(f"UPDATE building SET {change} WHERE building_key = %s", (R1,))  # noqa: S608


# ── 리뷰 후속(S6a 남은 일) ──────────────────────────────────


def test_reset_high_water_lets_a_smaller_load_replace_and_restarts_the_record(world):
    # MEDIUM 5: 큰 실행(--min-contracts 1 등) 뒤 최고 기록이 남아 보통 적재가 계속 보류되는 경우
    _load(world)
    world.conn.execute("UPDATE load_unit SET max_row_count = 100 WHERE source = 'building'")
    world.conn.commit()
    with pytest.raises(LoadHeldError):
        _load(world)

    result = _load(world, reset_high_water=True)

    assert result.held == []
    assert result.candidates == CANDIDATES
    units = world.conn.execute(
        "SELECT unit, row_count, max_row_count FROM load_unit WHERE source = 'building'"
    ).fetchall()  # 한글 정렬은 DB 콜레이션마다 달라 순서 없이 비교한다
    assert {u: (n, high) for u, n, high in units} == {
        "아파트": (6, 6),
        "연립다세대": (3, 3),
        "오피스텔": (1, 1),
    }


def test_cli_load_passes_reset_high_water(cli_world):
    world, graph = cli_world
    _cli_load(world, graph)
    world.conn.execute("UPDATE load_unit SET max_row_count = 100 WHERE source = 'building'")
    world.conn.commit()

    with pytest.raises(LoadHeldError):
        _cli_load(world, graph)
    _cli_load(world, graph, "--allow-low-match", "--reset-high-water")

    (high,) = world.conn.execute(
        "SELECT max(max_row_count) FROM load_unit WHERE source = 'building'"
    ).fetchone()
    assert high == 6


def _temp_stats(conn, names: tuple[str, ...]) -> dict[str, float]:
    rows = conn.execute(
        "SELECT relname, reltuples FROM pg_class WHERE relpersistence = 't' AND relname = ANY(%s)",
        (list(names),),
    ).fetchall()
    return dict(rows)


def test_staging_tables_are_analyzed_before_the_insert_joins(world, monkeypatch):
    # MEDIUM 8: ANALYZE하지 않은 임시 표는 reltuples = -1이라 플래너가 행 수를 모른다.
    seen: dict[str, float] = {}
    stage = buildings._stage

    def spy(conn, *args):
        stage(conn, *args)
        seen.update(_temp_stats(conn, ("s6a_building", "s6a_contract")))

    monkeypatch.setattr(buildings, "_stage", spy)
    _load(world)

    assert seen["s6a_building"] == 10
    (contracts,) = world.conn.execute("SELECT sum(n) FROM building_stats").fetchone()
    assert seen["s6a_contract"] >= contracts > 0


def test_point_on_a_dong_border_goes_to_the_smaller_dong_code(world):
    # LOW 11: 경계선 위 점은 두 폴리곤과 모두 만난다(ST_Intersects). 그때는 작은 행정동 코드다.
    world.conn.execute(
        "UPDATE apt_complex SET geom = ST_SetSRID(ST_MakePoint(126.99, 37.581), 4326)"
        " WHERE apt_cd = 'A10000001'"
    )
    touching = world.conn.execute(
        "SELECT array_agg(d.adm_cd10::text ORDER BY d.adm_cd10) FROM adm_dong d, apt_complex a"
        " WHERE a.apt_cd = 'A10000001' AND ST_Intersects(d.geom, a.geom)"
    ).fetchone()
    assert touching == ([GA, NA],)  # 전제: 점이 가동·나동 경계 위에 있다

    _load(world)

    assert _buildings(world.conn)[A1][2:4] == (GA, "point_in_polygon")
    assert _dongs(world.conn, A1) == [GA]


def _checksums(conn) -> dict[str, str]:
    return {t: c for t, _, c in conn.execute(buildings._CHECKSUMS, (list(buildings.TYPES),))}


def test_checksum_covers_match_confidence(world):
    # LOW 12
    _load(world)
    before = _checksums(world.conn)
    world.conn.execute(
        "UPDATE building SET match_confidence = 'medium' WHERE building_key = %s", (A1,)
    )

    assert _checksums(world.conn)["아파트"] != before["아파트"]


def test_checksum_covers_building_stats(world):
    # LOW 12: 건물 목록은 같고 통계만 바뀐 재적재도 체크섬이 바뀐다.
    _load(world)
    before = _checksums(world.conn)
    world.conn.execute(
        "UPDATE building_stats SET rent_p50 = rent_p50 + 1 WHERE building_key = %s", (A2,)
    )

    after = _checksums(world.conn)
    assert after["아파트"] != before["아파트"]
    assert after["연립다세대"] == before["연립다세대"]


def test_checksum_covers_the_stats_area(world):
    # 적대 리뷰 X5: S6b가 더한 전용면적 중앙값만 바뀐 재적재도 체크섬이 바뀐다.
    _load(world)
    before = _checksums(world.conn)
    world.conn.execute(
        "UPDATE building_stats SET area_m2_p50 = area_m2_p50 + 1 WHERE building_key = %s", (A2,)
    )

    assert _checksums(world.conn)["아파트"] != before["아파트"]


def test_apartments_alone_refuse_to_leave_building_points_stale(world):
    # LOW 13: 아파트 건물이 있는데 단지만 바꾸면 building.geom이 예전 단지 기준으로 남는다.
    _load(world)
    world.conn.commit()

    with pytest.raises(ValueError, match="load") as exc:
        load_apartments(world.conn, world.apt, max_bad_share=0.5)
    assert exc.value.code == "stale_buildings"

    result = load_apartments(world.conn, world.apt, max_bad_share=0.5, buildings_follow=True)
    assert result.rows == 12


def test_graph_version_is_stored_once_per_building(scored):
    # LOW 14: 역 도보 행마다 반복하지 않고 building_score에 한 번 둔다.
    w, graph, sha = scored
    _points(w, graph, sha)

    columns = {
        r[0]
        for r in w.conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'building_station_walk'"
        )
    }
    assert "graph_sha256" not in columns
    stored = w.conn.execute("SELECT DISTINCT graph_sha256 FROM building_score").fetchall()
    assert stored == [(sha,)]


FOLLOWUP_MIGRATION = "202611031200_building_review_followups.sql"


def test_unused_apartment_jibun_index_is_dropped(migrated_db):
    # LOW 10: 약 2,900행이라 플래너가 쓰지 않는다.
    with psycopg.connect(migrated_db) as c:
        assert c.execute("SELECT to_regclass('apt_complex_jibun_idx')").fetchone() == (None,)


def test_graph_version_migration_keeps_existing_points(empty_db, tmp_path):
    # LOW 14: 이미 계산한 값의 그래프 버전을 옮기고, 옮길 수 없는 점수 행만 지운다(다시 계산한다).
    older = tmp_path / "older"
    older.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name < FOLLOWUP_MIGRATION:
            shutil.copy(path, older / path.name)
    with psycopg.connect(empty_db) as c:
        apply_migrations(c, older)
        seed_dongs(c)
        for key, main in (
            ("1111010200108570000-apt", 857),
            ("1111010200108580000-apt", 858),
            ("1111010200108590000-apt", 859),
        ):
            c.execute(
                "INSERT INTO building VALUES (%s, %s, false, %s, 0, '아파트', 'x', %s,"
                " 'beop_map_unique', ST_SetSRID(ST_MakePoint(126.995, 37.575), 4326),"
                " 'oa15818_jibun', 'high', NULL)",
                (key, SINGYO, main, NA),
            )
        c.execute(
            "INSERT INTO building_station_walk VALUES"
            " ('1111010200108570000-apt', 1, 'S1', 3, 0.2, 'abc'),"
            " ('1111010200108570000-apt', 2, 'S2', 5, 0.3, 'abc'),"
            " ('1111010200108590000-apt', 1, 'S1', 3, 0.2, 'abc')"  # 점수 행이 없다
        )
        c.execute(
            "INSERT INTO building_score (building_key, amenity_counts, transit_inputs,"
            " inputs_version) VALUES ('1111010200108570000-apt', '{}', '{}', 'graph=abc;d=t'),"
            " ('1111010200108580000-apt', '{}', '{}', 'unknown')"
        )
        c.commit()

        later = sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql") if p.name >= FOLLOWUP_MIGRATION)
        assert apply_migrations(c) == later  # 뒤에 붙는 마이그레이션(S6b 등)까지
        rows = c.execute("SELECT building_key, graph_sha256 FROM building_score").fetchall()
        assert rows == [("1111010200108570000-apt", "abc")]
        # 버전을 알 수 없게 된 역 도보(점수 행이 없는 건물)도 지운다
        assert _count(c, "building_station_walk") == 2


def test_report_flags_apartment_buildings_built_from_an_older_complex_list(world, tmp_path):
    # 리뷰 후속: buildings load가 단지를 바꾼 뒤 건물 적재가 실패·보류되면 건물 좌표가 낡는다.
    _load(world)
    assert building_report(world.conn).apartments_stale is False

    moved = [
        r | {"XCRD": "127.0031"} if r["APT_CD"] == "A10000001" else r for r in world_complexes()
    ]
    world.conn.commit()
    load_apartments(
        world.conn, apt_snapshot(tmp_path / "moved", moved), max_bad_share=0.5,
        buildings_follow=True,
    )  # fmt: skip
    assert building_report(world.conn).apartments_stale is True

    _load(world)
    assert building_report(world.conn).apartments_stale is False


def test_cli_load_fails_while_apartment_buildings_are_stale(cli_world, monkeypatch):
    world, graph = cli_world

    def broken(*args, **kwargs):
        raise buildings.BuildingLoadError("empty_type", "건물 적재 실패")

    _cli_load(world, graph)
    monkeypatch.setattr(buildings, "load_buildings", broken)
    moved = [
        r | {"XCRD": "127.0031"} if r["APT_CD"] == "A10000001" else r for r in world_complexes()
    ]
    world.apt = apt_snapshot(world.tmp / "moved", moved)
    with pytest.raises(ValueError, match="건물 적재 실패"):
        _cli_load(world, graph)
    monkeypatch.undo()
    monkeypatch.setenv("DATABASE_URL", world.dsn)

    assert building_report(world.conn).apartments_stale is True


def test_checksum_covers_candidate_dongs(world):
    _load(world)
    before = _checksums(world.conn)
    world.conn.execute(
        "DELETE FROM building_dong WHERE building_key = %s AND adm_cd10 = %s", (O1, NA)
    )

    assert _checksums(world.conn)["오피스텔"] != before["오피스텔"]


def test_checksum_ignores_the_session_date_style(world):
    _load(world)
    before = _checksums(world.conn)
    world.conn.execute("SET DateStyle = 'SQL, DMY'")

    assert _checksums(world.conn) == before


def test_apartments_stale_is_unknown_for_a_unit_loaded_before_the_suffix(world):
    # 리뷰 후속(PR #51 santa 1라운드): 배포 전 적재한 아파트 단위에는 단지 체크섬 접미사가 없다.
    # 그때는 낡았다고 단정하지 않고 알 수 없음(None)으로 둔다.
    _load(world)
    world.conn.execute(
        "UPDATE load_unit SET snapshot = 'rent_stats 2025-09-01~2026-08-31'"
        " WHERE source = 'building' AND unit = '아파트'"
    )

    assert building_report(world.conn).apartments_stale is None


def test_followup_migration_sets_a_lock_timeout():
    # 리뷰 후속: 운영 표를 ALTER하는 동안 잠금을 오래 기다리지 않는다
    text = (MIGRATIONS_DIR / FOLLOWUP_MIGRATION).read_text(encoding="utf-8")

    assert "SET LOCAL lock_timeout = '5s'" in text


def test_backfill_snapshot_reads_only_requested_lot_kinds(tmp_path):
    """백필 원본 전체를 검증하되 필요한 계약월의 지번구분만 읽는다."""
    source = "seoul-rent-backfill-2026-09-2026-10"

    rows = [
        raw_row(CTRT_DAY="20261120", LOTNO_SE="1"),
        raw_row(CTRT_DAY="20261015", LOTNO_SE="2"),
        raw_row(CTRT_DAY="20260915", LOTNO_SE="1"),
        raw_row(CTRT_DAY="20260831", LOTNO_SE="2"),
    ]

    body = {
        API_KEY: {
            "RESULT": {"CODE": "INFO-000"},
            "list_total_count": len(rows),
            "row": rows,
        }
    }

    snapshot = write_snapshot(
        root=tmp_path,
        source=source,
        collected=date(2026, 11, 23),
        files={
            "page_000001.json": json.dumps(
                body,
                ensure_ascii=False,
            ).encode("utf-8"),
        },
        source_url="https://data.seoul.go.kr/",
        base_date="2026-11-23",
        row_count=len(rows),
    )

    relative = snapshot.relative_to(tmp_path).as_posix()

    class FakeConnection:
        def execute(self, query, params):
            assert params == (SOURCE, ["2026-09"])
            return self

        def fetchall(self):
            return [("2026-09", relative)]

    kinds = buildings.load_lot_kinds(
        FakeConnection(),
        tmp_path,
        {"2026-09"},
    )

    # 10월도 원본에 있지만 요청한 9월의 지번구분만 반환
    assert kinds == {
        natural_key(rows[2]): "1",
    }


def _gis_polygon(
    x: float,
    y: float,
    radius: float = 10,
) -> bytes:
    points = [
        (x - radius, y - radius),
        (x - radius, y + radius),
        (x + radius, y + radius),
        (x + radius, y - radius),
        (x - radius, y - radius),
    ]

    return (
        struct.pack(
            "<i4d2i",
            5,
            x - radius,
            y - radius,
            x + radius,
            y + radius,
            1,
            len(points),
        )
        + struct.pack("<i", 0)
        + b"".join(struct.pack("<dd", px, py) for px, py in points)
    )


def _gis_archive(
    path: Path,
    records: list[tuple[str, str, bytes]],
) -> Path:
    """공동주택 GIS 적재기의 DBF/SHP 입력을 합성한다."""
    fields = [
        ("A2", 19),
        ("A3", 10),
        ("A8", 5),
    ]

    descriptors = bytearray()

    for name, width in fields:
        field = bytearray(32)
        field[: len(name)] = name.encode("ascii")
        field[11] = ord("C")
        field[16] = width
        descriptors.extend(field)

    descriptors.append(13)

    record_size = 1 + sum(width for _, width in fields)
    header_size = 32 + len(descriptors)

    header = bytearray(32)
    header[0] = 3

    struct.pack_into(
        "<IHH",
        header,
        4,
        len(records),
        header_size,
        record_size,
    )

    dbf = bytearray(header + descriptors)
    shp_records = bytearray()

    for index, (pnu, usage, shape) in enumerate(records, 1):
        dbf.extend((" " + pnu + pnu[:10] + usage.ljust(5)).encode("ascii"))

        shp_records.extend(struct.pack(">ii", index, len(shape) // 2))
        shp_records.extend(shape)

    dbf.append(26)

    shp_header = bytearray(100)
    struct.pack_into(">i", shp_header, 0, 9994)
    struct.pack_into(">i", shp_header, 24, (100 + len(shp_records)) // 2)
    struct.pack_into("<ii", shp_header, 28, 1000, 5)

    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("buildings.dbf", dbf)
        archive.writestr("buildings.shp", shp_header + shp_records)
        archive.writestr(
            "buildings.prj",
            'AUTHORITY["EPSG","5186"]',
        )

    return path


def _c_base_row(
    pnu: str,
    road_code: str,
    road_name: str,
    road_number: int,
) -> str:
    fields = [""] * 31

    fields[0] = pnu[:10]
    fields[2] = "중구"
    fields[5] = str(int(pnu[10]) - 1)
    fields[6] = pnu[11:15]
    fields[7] = pnu[15:19]
    fields[8] = road_code
    fields[9] = road_name
    fields[10] = "0"
    fields[11] = str(road_number)
    fields[12] = "0"
    fields[26] = "1"

    return "|".join(fields)


def test_extended_coordinates_keep_priority_and_are_idempotent(world):
    w = world

    x, y = w.conn.execute(
        """
        SELECT ST_X(pt), ST_Y(pt)
        FROM (
            SELECT ST_Transform(
                ST_SetSRID(ST_MakePoint(127.022, 37.582), 4326),
                5186
            ) AS pt
        ) s
        """
    ).fetchone()

    outside_x, outside_y = w.conn.execute(
        """
        SELECT ST_X(pt), ST_Y(pt)
        FROM (
            SELECT ST_Transform(
                ST_SetSRID(ST_MakePoint(126.980, 37.580), 4326),
                5186
            ) AS pt
        ) s
        """
    ).fetchone()

    archive = _gis_archive(
        w.tmp / "gis.zip",
        [
            (A1[:19], "02000", _gis_polygon(x, y)),
            (A3[:19], "02000", _gis_polygon(x, y)),
            (
                A5[:19],
                "02000",
                _gis_polygon(outside_x, outside_y),
            ),
            (A6[:19], "02000", struct.pack("<i", 0)),
        ],
    )

    rows = world_complexes()
    rows[7]["APT_RDN_ADDR"] = "서울특별시 중구 시험로 10"

    apt = apt_snapshot(w.tmp / "extended-apt", rows)

    w.conn.commit()

    load_apartments(
        w.conn,
        apt,
        max_bad_share=0.5,
        buildings_follow=True,
    )

    base = w.tmp / "build_seoul.txt"
    base.write_text(
        "\n".join(
            [
                _c_base_row(A3[:19], "111400000001", "시험로", 10),
                _c_base_row(A5[:19], "111400000001", "시험로", 10),
            ]
        )
        + "\n",
        encoding="cp949",
    )

    first = _load(
        w,
        gis_archive=archive,
        apt_snapshot=apt,
        c_base_path=base,
    )

    b = _buildings(w.conn)

    # 기존 OA 좌표는 GIS보다 우선한다.
    assert b[A1][4:] == ("oa15818_jibun", "high", None, True)

    # GIS 공동주택이 C 기본지번보다 우선한다.
    assert b[A3][4:] == ("gis_residential", "medium", None, True)

    # 법정동 경계 밖 GIS 좌표는 버리고 C 좌표로 보완한다.
    assert b[A5][4:] == ("oa15818_c_base", "medium", None, True)

    # 유효한 도형이 없으면 좌표를 부여하지 않는다.
    assert b[A6][4:] == (None, None, "gis_no_valid_coordinate", False)

    # 같은 지번의 오피스텔에는 좌표를 부여하지 않는다.
    assert b[O1][-1] is False

    # 최종 행정동 판정과 후보 동 테이블이 일치한다.
    for key in (A1, A3, A5):
        assert _dongs(w.conn, key) == [b[key][2]]

    report = building_report(w.conn)

    assert report.apartment_match_methods == {
        "oa15818_jibun": 2,
        "oa15818_jibun_multi": 1,
        "gis_residential": 1,
        "oa15818_c_base": 1,
    }

    assert report.apartment_match_rate == pytest.approx(5 / 6)

    before = _tables(w.conn)

    second = _load(
        w,
        gis_archive=archive,
        apt_snapshot=apt,
        c_base_path=base,
    )

    assert first == second
    assert _tables(w.conn) == before


def test_c_base_rejects_duplicate_oa_addresses(tmp_path):
    path = tmp_path / "build_seoul.txt"

    path.write_text(
        _c_base_row(
            A3[:19],
            "111400000001",
            "시험로",
            10,
        )
        + "\n",
        encoding="cp949",
    )

    roads = {
        "A10000001": ("중구", "시험로10"),
        "A10000002": ("중구", "시험로10"),
    }

    eligible = {
        "A10000001": A3[:10],
        "A10000002": A3[:10],
    }

    _, links = read_base_links(path, roads, eligible)

    assert links == {}


def test_c_base_keeps_ambiguous_pnu_for_rejection(tmp_path):
    path = tmp_path / "build_seoul.txt"

    path.write_text(
        "\n".join(
            [
                _c_base_row(A3[:19], "111400000001", "시험로", 10),
                _c_base_row(A3[:19], "111400000002", "다른로", 20),
            ]
        )
        + "\n",
        encoding="cp949",
    )

    roads = {
        "A10000001": ("중구", "시험로10"),
        "A10000002": ("중구", "다른로20"),
    }

    eligible = {
        "A10000001": A3[:10],
        "A10000002": A3[:10],
    }

    _, links = read_base_links(path, roads, eligible)

    assert links == {A3[:19]: {"A10000001", "A10000002"}}


def test_replaying_building_release_preserves_published_rent_predictions(scored):
    w, graph, sha = scored
    _points(w, graph, sha)
    graph_path = w.tmp / "commute_graph_v1.json"
    w.conn.commit()
    folder = building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_path)
    with w.conn.transaction():
        w.conn.execute("""
            INSERT INTO rent_model_prediction
            SELECT s.building_key, s.area_band, d, 50.0, false
            FROM building_stats s CROSS JOIN unnest(ARRAY[500, 1000, 2000, 3000, 5000]) AS d
        """)
        w.conn.execute(
            """
            INSERT INTO rent_model_release
            SELECT true, '2026-12-05', %s, repeat('a', 64), %s, 'model', count(*)
            FROM rent_model_prediction
            """,
            (PERIOD[1], sha),
        )
    rows = w.conn.execute("TABLE rent_model_prediction ORDER BY 1, 2, 3").fetchall()
    model = w.conn.execute("TABLE rent_model_release").fetchall()
    assert rows and model
    w.conn.commit()

    # 로컬 구축·덤프 복원 직후에는 building-v1 적재 기록이 없다.
    for _ in range(2):
        building_release.load_release(w.conn, folder, graph_path)
        assert w.conn.execute("TABLE rent_model_prediction ORDER BY 1, 2, 3").fetchall() == rows
        assert w.conn.execute("TABLE rent_model_release").fetchall() == model
        w.conn.commit()

    # 발행 기록만 믿으면 DB가 바뀐 뒤 같은 파일로 복구할 때 오래된 모델이 남는다.
    w.conn.execute("UPDATE building_stats SET n = n + 1")
    w.conn.commit()
    building_release.load_release(w.conn, folder, graph_path)
    assert _count(w.conn, "rent_model_prediction") == 0
    assert w.conn.execute("TABLE rent_model_release").fetchall() == model


def test_building_release_roundtrip_as_loader(scored):
    w, graph, sha = scored
    _points(w, graph, sha)

    graph_path = w.tmp / "commute_graph_v1.json"

    w.conn.commit()

    folder = building_release.export_release(
        w.conn,
        w.raw_root,
        date(2026, 12, 5),
        graph_path,
    )

    manifest, files = read_snapshot(folder)

    assert manifest["source"] == "building-v1"
    assert manifest["row_count"] == 10

    # AWS와 같은 권한의 적재 사용자로 검증한다.
    ensure_login_role(
        w.conn,
        "sari_loader",
        "sari_write",
        "test-only-password",
    )

    # 선행 데이터만 구축된 환경을 만든다.
    w.conn.execute("DELETE FROM building")
    w.conn.execute("DELETE FROM apt_complex")
    w.conn.execute("DELETE FROM load_unit WHERE source IN ('building', 'seoul-apt')")
    w.conn.commit()

    dsn = make_conninfo(
        w.dsn,
        user="sari_loader",
        password="test-only-password",
    )

    with psycopg.connect(dsn) as conn:
        first = building_release.load_release(conn, folder, graph_path)

        assert first["status"] == "loaded"
        assert first["counts"]["building"] == 10
        assert first["counts"]["building_score"] == 3
        assert first["graph_sha256"] == sha

        for table, digest in first["sha256"].items():
            assert digest == manifest["files"][f"{table}.csv"]

        # 같은 발행본을 다시 적재해도 실제 DB 결과가 같다.
        second = building_release.load_release(conn, folder, graph_path)

        assert first == second

        # 파일의 SHA-256 자체는 맞지만 PK가 중복된 발행본.
        # 이미 기존 행을 지운 뒤 COPY 중 실패하는 상황을 검증한다.
        broken = dict(files)
        broken["building.csv"] *= 2

        broken_folder = write_snapshot(
            w.raw_root,
            building_release.SOURCE,
            date(2026, 12, 6),
            broken,
            source_url=manifest["source_url"],
            base_date=manifest["base_date"],
            row_count=manifest["row_count"],
            area="derived",
        )

        with pytest.raises(psycopg.errors.UniqueViolation):
            building_release.load_release(conn, broken_folder, graph_path)

        # 적재 실패 전의 데이터와 발행 기록이 유지되어야 한다.
        with conn.transaction():
            building_release._session_format(conn)

            assert building_release._counts(conn) == first["counts"]

            assert {
                table: building_release._digest(conn, building_release._select(table))
                for table in building_release.TABLES
            } == first["sha256"]

            assert (
                conn.execute(
                    """
                SELECT snapshot_sha256
                FROM load_unit
                WHERE source = 'building-v1'
                  AND unit = 'all'
                """
                ).fetchone()[0]
                == first["manifest_sha256"]
            )

        # 선행 데이터가 변경됐다면 같은 발행본이라도 적재를 거부한다.
        with conn.transaction():
            conn.execute("UPDATE rent_stats SET rent_p50 = rent_p50 + 1")

        with pytest.raises(ValueError, match="건물 구축 입력 불일치"):
            building_release.load_release(conn, folder, graph_path)

        with conn.transaction():
            building_release._session_format(conn)

            assert {
                table: building_release._digest(conn, building_release._select(table))
                for table in building_release.TABLES
            } == first["sha256"]


def test_export_requires_the_inputs_used_to_build_candidates_and_points(scored):
    w, graph, sha = scored
    graph_file = w.tmp / "commute_graph_v1.json"
    _points(w, graph, sha)

    # 기존 fixture의 다른 편의점 하나를 첫 건물의 반경 600m 안으로 옮긴다.
    changed = w.conn.execute(
        """
        UPDATE amenity SET geom = (SELECT geom FROM building WHERE building_key = %s)
        WHERE category = 'convenience_store' AND NOT ST_DWithin(
            geom::geography, (SELECT geom::geography FROM building WHERE building_key = %s), 600)
        """,
        (A1, A1),
    ).rowcount
    assert changed == 1
    w.conn.commit()
    with pytest.raises(ValueError, match="점수 구축 입력"):
        building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_file)
    _points(w, graph, sha)
    assert w.conn.execute(
        "SELECT amenity_counts->>'convenience_store' FROM building_score WHERE building_key=%s",
        (A1,),
    ).fetchone() == ("2",)
    w.conn.commit()
    building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_file)

    # 계약/시세 기간이 같아도 건물 후보 구축 당시의 입력과 달라졌다.
    with w.conn.transaction():
        w.conn.execute("UPDATE rent_stats SET rent_p50 = rent_p50 + 1")
    with pytest.raises(ValueError, match="후보 구축 입력"):
        building_release.export_release(w.conn, w.raw_root, date(2026, 12, 6), graph_file)
    _load(w)
    _points(w, graph, sha)
    building_release.export_release(w.conn, w.raw_root, date(2026, 12, 6), graph_file)


def test_chunks_use_one_source_snapshot_and_can_retry(scored, monkeypatch):
    w, graph, sha = scored
    _points(w, graph, sha)
    graph_file = w.tmp / "commute_graph_v1.json"
    reads = []

    def move_store_between_chunks(reader, points, stations):
        reads.append(
            reader.execute("SELECT pg_current_snapshot()::text, pg_backend_pid()").fetchone()
        )
        if len(reads) == 2:
            with psycopg.connect(w.dsn) as updater:
                updater.execute(
                    "UPDATE amenity SET geom = ST_Translate(geom, 0.03, 0) "
                    "WHERE category='convenience_store'"
                )
        return score_points(reader, points, stations)

    monkeypatch.setattr(buildings, "score_points", move_store_between_chunks)
    _points(w, graph, sha, chunk_size=1)
    assert len(reads) == 3 and len(set(reads)) == 1
    with pytest.raises(ValueError, match="점수 구축 입력"):
        building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_file)

    monkeypatch.setattr(buildings, "score_points", score_points)
    _points(w, graph, sha)
    building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_file)


def test_existing_v1_can_be_restored_without_relabeling_its_build_inputs(scored):
    w, graph, sha = scored
    _points(w, graph, sha)
    graph_file = w.tmp / "commute_graph_v1.json"
    current = building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_file)
    manifest, files = read_snapshot(current)
    # 실제 v1 구조에는 HIRA 선택 지문이나 구축 시점 표식이 없었다.
    meta = json.loads(re.sub(rb"; candidate_inputs=[0-9a-f]{64}", b"", files["release.json"]))
    meta["schema_version"] = 1
    del meta["inputs"]["preferred_hira_units"]
    files["release.json"] = json.dumps(meta).encode()
    files["building_score.csv"] = re.sub(
        rb";point_inputs_v2=[0-9a-f]{64}", b"", files["building_score.csv"]
    )
    legacy = write_snapshot(
        w.tmp / "legacy",
        building_release.SOURCE,
        date(2026, 12, 5),
        files,
        source_url="local-s6a-building-release",
        base_date=manifest["base_date"],
        row_count=manifest["row_count"],
        area="derived",
    )
    loaded = building_release.load_release(w.conn, legacy, graph_file)
    assert loaded["status"] == "loaded" and loaded["input_verification"] == "exact"
    assert building_release.load_release(w.conn, legacy, graph_file) == loaded
    with pytest.raises(ValueError, match="후보 구축 입력"):
        building_release.export_release(w.conn, w.raw_root, date(2026, 12, 6), graph_file)


@pytest.mark.parametrize("selector", ["citywide_verified", "row_count"])
def test_hira_selection_controls_build_and_destination_validation(scored, selector):
    w, graph, sha = scored
    conn = w.conn
    graph_file = w.tmp / "commute_graph_v1.json"
    conn.execute(
        """
        INSERT INTO amenity (source, source_id, category, name, geom, base_date)
        SELECT v.source, v.id, 'clinic', 'fixture', b.geom, DATE '2026-12-01'
        FROM building b
        CROSS JOIN (VALUES ('sbiz_store','s'), ('hira-hospital','h1'), ('hira-hospital','h2'))
            AS v(source,id)
        WHERE b.building_key = %s
    """,
        (A1,),
    )
    conn.execute(
        """
        INSERT INTO load_unit (source,unit,row_count,checksum,snapshot,citywide_verified)
        VALUES ('hira-hospital','clinic',%s,'fixture','fixture',%s)
    """,
        (0 if selector == "row_count" else 2, selector == "row_count"),
    )
    compute_dong_scores(conn, station_points(graph), "fixture", expected_dongs=3)
    _points(w, graph, sha)
    count = "SELECT amenity_counts->>'clinic' FROM building_score WHERE building_key = %s"
    assert conn.execute(count, (A1,)).fetchone() == ("1",)
    conn.commit()
    release = building_release.export_release(conn, w.raw_root, date(2026, 12, 5), graph_file)
    _, files = read_snapshot(release)
    original = json.loads(files["release.json"])["inputs"]
    assert len(original) == 8
    ref = building_release.inspect_dong_scores(conn)["csv"].encode()

    with conn.transaction():
        conn.execute("""UPDATE load_unit SET row_count=2, citywide_verified=true
                        WHERE source='hira-hospital' AND unit='clinic'""")
    current = building_release.input_fingerprints(conn)
    assert {name for name in original if current[name] != original[name]} == {
        "preferred_hira_units"
    }
    conn.commit()
    with pytest.raises(ValueError, match="점수 구축 입력"):
        building_release.export_release(conn, w.raw_root, date(2026, 12, 6), graph_file)
    with pytest.raises(ValueError, match="preferred_hira_units"):
        building_release.load_release(conn, release, graph_file, dong_score_reference=ref)
    assert conn.execute(count, (A1,)).fetchone() == ("1",)
    _points(w, graph, sha)
    assert conn.execute(count, (A1,)).fetchone() == ("2",)
    conn.commit()
    updated = building_release.export_release(conn, w.raw_root, date(2026, 12, 6), graph_file)
    # 양수 간 변화와 무관한 메타데이터는 유효 원천 집합을 바꾸지 않는다.
    with conn.transaction():
        conn.execute("""UPDATE load_unit SET row_count=3, checksum='other'
                        WHERE source='hira-hospital' AND unit='clinic'""")
    loaded = building_release.load_release(conn, updated, graph_file)
    assert loaded["input_verification"] == "exact"


def test_v2_missing_selector_or_downgraded_metadata_is_rejected(scored):
    w, graph, sha = scored
    _points(w, graph, sha)
    graph_file = w.tmp / "commute_graph_v1.json"
    current = building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_file)
    manifest, files = read_snapshot(current)
    metadata = json.loads(files["release.json"])
    del metadata["inputs"]["preferred_hira_units"]
    for index, (version, source_url) in enumerate(
        (
            (2, manifest["source_url"]),
            (1, manifest["source_url"]),
            (1, "local-s6a-building-release"),
        )
    ):
        metadata["schema_version"] = version
        files["release.json"] = json.dumps(metadata).encode()
        broken = write_snapshot(
            w.tmp / str(index),
            building_release.SOURCE,
            date(2026, 12, 5),
            files,
            source_url=source_url,
            base_date=manifest["base_date"],
            row_count=manifest["row_count"],
            area="derived",
        )
        with pytest.raises(ValueError, match="스냅샷 버전"):
            building_release.load_release(w.conn, broken, graph_file)
    # release.json만 바꾸고 기존 manifest 해시를 사용하면 파일 검증이 먼저 실패한다.
    (current / "release.json").write_bytes(files["release.json"])
    with pytest.raises(ValueError, match="SHA-256|sha256"):
        building_release.load_release(w.conn, current, graph_file)


def test_build_and_graph_hash_use_the_same_bytes_if_the_file_is_replaced(cli_world, monkeypatch):
    w, path = cli_world
    original_bytes = path.read_bytes()
    replacement = json.loads(original_bytes)
    replacement["stations"][0]["lat"] += 0.05
    replacement_bytes = json.dumps(replacement).encode()
    parse = buildings.parse_graph

    def replace_after_parsing(data):
        result = parse(data)
        path.write_bytes(replacement_bytes)
        return result

    monkeypatch.setattr(buildings, "parse_graph", replace_after_parsing)
    _cli_load(w, path)
    hashes = w.conn.execute("SELECT DISTINCT graph_sha256 FROM building_score").fetchall()
    assert hashes == [(hashlib.sha256(original_bytes).hexdigest(),)]
    w.conn.commit()
    with pytest.raises(ValueError, match="그래프 버전 불일치"):
        building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), path)
    path.write_bytes(original_bytes)
    building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), path)


def test_v2_destination_accepts_only_explicit_dong_score_tolerance(scored):
    w, graph, sha = scored
    _points(w, graph, sha)
    graph_file = w.tmp / "commute_graph_v1.json"
    release = building_release.export_release(w.conn, w.raw_root, date(2026, 12, 5), graph_file)
    ref = building_release.inspect_dong_scores(w.conn)["csv"].encode()
    with w.conn.transaction():
        w.conn.execute("""UPDATE dong_score SET transit_score =
            CASE WHEN transit_score > 50 THEN transit_score - 1e-7 ELSE transit_score + 1e-7 END""")
    with pytest.raises(ValueError, match="입력 불일치"):
        building_release.load_release(w.conn, release, graph_file)
    result = building_release.load_release(w.conn, release, graph_file, dong_score_reference=ref)
    assert result["input_verification"] == "dong_score_tolerance"
