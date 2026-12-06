"""S8a 실행기: 합성 DB에서 실제 추천 엔진으로 끝까지 돈다(실제 결과는 보지 않는다)."""

import csv
import dataclasses
import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import psycopg
import pytest
import s4_fixtures as fx
from fastapi.testclient import TestClient
from psycopg import sql

from sari.api.areas import CommuteData, CommuteStore, get_commute_store
from sari.api.main import app
from sari.commute import build
from sari.commute.build import file_sha256, write_dong_walk
from sari.eval import protocol, run
from sari.eval.fare import FareConfig
from sari.eval.personas import Persona, generate, resolve_destinations, seed_digest
from sari.eval.protocol import Settings

GRAPH = fx.build_graph()
COMMUTE = CommuteData(GRAPH, fx.build_dong_walk(GRAPH))
HELD = 2**40 + 99  # 검증용 시드(합성)
# 강남은 검증용 묶음이다. 교대(강남에서 약 1.3km)는 검증용과 2km 규칙에 걸려 넣지 않는다.
FIXTURE_DESTINATIONS = ["서울대입구", "강남", "광화문", "낙성대", "사당"]
SETTINGS = Settings(
    rate_pct={"le33": 6.0, "33to60": 5.0, "gt60": 4.0},
    rate_month="2026-07",
    max_commute_choices=(30, 45, 60),
    fare=FareConfig(1000, 10.0, ((50.0, 5.0, 100), (None, 8.0, 100))),
    n_personas=12,
)


@pytest.fixture(scope="module")
def seeded_dsn():
    from conftest import _create_database, _drop_database

    from sari.db.migrate import apply_migrations

    dsn = _create_database()
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        fx.seed(conn)
    yield dsn
    _drop_database(dsn)


@pytest.fixture(scope="module")
def world(seeded_dsn):
    with psycopg.connect(seeded_dsn) as conn:
        return run.load_world(conn, COMMUTE)


@pytest.fixture(scope="module")
def simulated(seeded_dsn, world):
    with psycopg.connect(seeded_dsn) as conn:
        budgets = run.load_budgets(conn)
        destinations = resolve_destinations(GRAPH, FIXTURE_DESTINATIONS)
        personas = generate(
            "tuning", 7, 12, destinations, budgets, SETTINGS.max_commute_choices,
            heldout_sha256=None,
        )  # fmt: skip
        results = run.evaluate(conn, world, personas, SETTINGS)
    return personas, results


def _period_budgets():
    return [
        (c.band, c.deposit_man, c.rent_man)
        for c in fx.CONTRACTS
        if c.rent_man > 0 and fx.date(2025, 9, 1) <= c.contract_date <= fx.date(2026, 8, 31)
    ]


def test_budgets_are_the_new_monthly_rent_contracts_of_the_stats_period(seeded_dsn):
    with psycopg.connect(seeded_dsn) as conn:
        budgets = run.load_budgets(conn)

    assert Counter(tuple(b) for b in budgets) == Counter(_period_budgets())


def test_budgets_stay_inside_the_api_input_range(seeded_dsn, monkeypatch):
    # 페르소나가 API에서 422가 될 예산을 받지 않게 API 상한 밖 계약은 표본에서 뺀다.
    monkeypatch.setattr(run, "MAX_RENT_MAN", 60)
    monkeypatch.setattr(run, "MAX_DEPOSIT_MAN", 1500)
    with psycopg.connect(seeded_dsn) as conn:
        budgets = run.load_budgets(conn)

    assert budgets and all(b.max_rent <= 60 and b.max_deposit <= 1500 for b in budgets)


def test_missing_engine_conversion_rate_stops_the_run(seeded_dsn, world, monkeypatch):
    # 전환율이 없으면 엔진의 주거비 점수가 조용히 바뀐다(예산 비율만). 결과를 내지 않고 멈춘다.
    real = run.fetch_area_facts

    def without_rate(*args, **kwargs):
        facts, src = real(*args, **kwargs)
        return facts, dataclasses.replace(src, rate_pct=None, rate_month=None)

    monkeypatch.setattr(run, "fetch_area_facts", without_rate)
    persona = Persona("tuning-901", "SNU", "서울대입구", 37.4812, 126.9527, 1000, 60, 45, "le33")
    with psycopg.connect(seeded_dsn) as conn, pytest.raises(ValueError, match="전환율"):
        run.evaluate(conn, world, [persona], SETTINGS)


def test_line_dongs_takes_any_line_of_the_destination_station_not_all(world):
    # 교대(GYO)는 2·3호선 환승역이다. 둘 중 어느 한 노선이라도 같으면 그 노선의 역이 폴리곤 안에
    # 있는 동이 들어간다(2호선 신림·서울대입구·낙성대, 3호선 종로3가). 5호선 서대문은 빠진다.
    # 두 노선을 모두 지나는 역만 본다면 교대 자신의 동 하나뿐이다.
    # 폴리곤 밖의 역(사당·광화문 등)은 노선이 같아도 넣지 않는다.
    assert run._line_dongs(world, "GYO") == {
        "1162064500",  # 신림(2)
        "1162059500",  # 서울대입구(2)
        "1162058500",  # 낙성대(2)
        "1165051000",  # 교대(2·3)
        "1111061500",  # 종로3가(3·5)
    }
    assert run._line_dongs(world, "GHM") == {"1111061500", "1141056500"}  # 5호선


def test_world_maps_stations_to_dongs_and_gus_to_neighbors(world):
    assert world.station_dong["SNU"] == ("1162059500", True)  # 청룡동 폴리곤 안
    assert world.station_dong["GN"][1] is False  # 어느 동 폴리곤에도 없다(가장 가까운 동만)
    # 합성 폴리곤(대표점 ±0.005° 사각형)에서 맞닿는 구는 서초–강남뿐이다. 구는 자기 자신을 포함한다.
    assert world.gu_neighbors["11650"] == {"11650", "11680"}
    assert world.gu_neighbors["11620"] == {"11620"}
    assert set(world.gu_neighbors) == {d.adm_cd10[:5] for d in fx.DONGS}


ALL_ARMS = {"engine", "B1", "B2", "B3", "B4", "B5", "B6"}


def test_simulation_runs_end_to_end_with_all_arms(simulated):
    personas, results = simulated

    assert [r.persona for r in results] == personas
    assert all(set(r.arms) == ALL_ARMS for r in results)
    assert any(r.arms["engine"] is not None for r in results)
    for r in results:
        for o in r.arms.values():
            if o is not None:
                assert o.median_rent >= 0 and o.minutes >= 0 and 0 <= o.budget_fit_share <= 1


def test_auxiliary_baselines_head_their_top5_lists(simulated, world):
    # ⑤⑥은 월세 순·통근 순 상위 5의 1위다(두 값이 따로 놀지 않는다).
    _, results = simulated

    for r in results:
        assert set(r.top) == {"engine", "rent", "commute"}
        for arm, key in (("B5", "rent"), ("B6", "commute"), ("engine", "engine")):
            first = r.top[key][0] if r.top[key] else None
            assert first == (r.arms[arm] and r.arms[arm].adm_cd10)
            assert len(r.top[key]) <= 5
        batch = run.commute_minutes(world.graph, r.persona.lat, r.persona.lng, world.dongs)
        minutes = [batch.dongs[code].minutes for code in r.top["commute"]]
        assert minutes == sorted(minutes)
    assert any(r.top["rent"] for r in results)  # 합성 DB에서도 예산 안 동이 있다


def test_a_dong_without_a_fare_distance_is_left_out_of_the_auxiliary_lists(
    simulated, seeded_dsn, world, monkeypatch
):
    # B5·B6은 기준선이 실제 사용하는 운임 거리까지 계산할 수 있는 동만 고른다.
    _, results = simulated
    persona, ghost = next(
        (r.persona, code)
        for r in results
        for key in ("rent", "commute")
        for code in r.top[key]
        if all(
            r.arms[a] is None or r.arms[a].adm_cd10 != code
            for a in ("engine", "B1", "B2", "B3", "B4")
        )
    )
    real = run.commute_minutes

    def no_fare_station(*args, **kwargs):
        batch = real(*args, **kwargs)
        batch.dongs[ghost] = dataclasses.replace(
            batch.dongs[ghost], mode="subway", nearest_station="NOWHERE"
        )
        return batch

    monkeypatch.setattr(run, "commute_minutes", no_fare_station)
    with psycopg.connect(seeded_dsn) as conn:
        [r] = run.evaluate(conn, world, [persona], SETTINGS)

    assert ghost not in r.top["rent"] and ghost not in r.top["commute"]
    assert all(r.arms[a] is None or r.arms[a].adm_cd10 != ghost for a in ("B5", "B6"))


def test_engine_rankings_keep_api_order_when_a_lower_pick_has_no_fare_distance(
    simulated, seeded_dsn, world, monkeypatch, tmp_path
):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.setitem(app.dependency_overrides, get_commute_store, lambda: CommuteStore(COMMUTE))
    client = TestClient(app)
    for result in simulated[1]:
        p = result.persona
        expected = _api_top_codes(client, p)
        required_picks = {
            o.adm_cd10
            for arm, o in result.arms.items()
            if arm in ("engine", "B1", "B2", "B3", "B4") and o
        }
        affected = [code for code in expected[1:] if code not in required_picks]
        if affected:
            break
    else:
        pytest.fail("운임 경로가 없는 2~5위 동을 검증할 합성 입력이 필요하다")
    missing = affected[0]
    original = run.commute_minutes

    def missing_fare(*args, **kwargs):
        batch = original(*args, **kwargs)
        batch.dongs[missing] = dataclasses.replace(
            batch.dongs[missing], mode="subway", nearest_station="NOWHERE"
        )
        return batch

    monkeypatch.setattr(run, "commute_minutes", missing_fare)
    with psycopg.connect(seeded_dsn) as conn:
        [actual] = run.evaluate(conn, world, [p], SETTINGS)
    out = tmp_path / "run"
    run.write_results(out, [p], [actual], {}, {})
    [ranking] = json.loads((out / "diagnostics.json").read_text(encoding="utf-8"))["rankings"]
    assert ranking["engine"] == expected
    assert missing not in ranking["rent"] and missing not in ranking["commute"]


@pytest.mark.parametrize(
    ("code", "station", "rent_cap", "affected_arms"),
    [
        ("1162058500", "GN", 65, {"engine", "B1"}),
        ("1162064500", "SNU", 55, {"engine", "B2", "B3", "B4"}),
    ],
)
def test_selected_dong_keeps_api_rank_and_conditions_without_a_fare_route(
    seeded_dsn, monkeypatch, tmp_path, code, station, rent_cap, affected_arms
):
    # 대표점 바로 옆의 역은 고립되어 있고, 다른 인근 역에서는 목적지까지 탈 수 있다.
    dong = next(d for d in fx.DONGS if d.adm_cd10 == code)
    monkeypatch.setattr(
        fx, "STATIONS", [*fx.STATIONS, ("ISO", "고립역", dong.lat, dong.lng, ["2"])]
    )
    graph = fx.build_graph()
    data = CommuteData(graph, fx.build_dong_walk(graph))
    dest = graph.stations[station]
    p = Persona("tuning-902", station, dest.name, dest.lat, dest.lng, 1000, rent_cap, 50, "le33")
    commute = run.commute_minutes(graph, p.lat, p.lng, data.dongs).dongs[code]
    assert (commute.nearest_station, commute.mode) == ("ISO", "subway")
    assert "ISO" not in run.shortest_km_to(graph, station)
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.setitem(app.dependency_overrides, get_commute_store, lambda: CommuteStore(data))
    expected = _api_top_codes(TestClient(app), p)
    assert expected[0] == code
    with psycopg.connect(seeded_dsn) as conn:
        [result] = run.evaluate(conn, run.load_world(conn, data), [p], SETTINGS)
        facts, _ = run.fetch_area_facts(
            conn, p.area_band, run.ALL_HOUSING_TYPES, p.max_deposit, p.max_rent
        )
    rent = facts[code].rent
    assert rent is not None
    out = tmp_path / "run"
    run.write_results(out, [p], [result], {}, {})
    diagnostics = json.loads((out / "diagnostics.json").read_text(encoding="utf-8"))
    [ranking] = diagnostics["rankings"]
    assert ranking["engine"] == expected
    assert code not in ranking["rent"] and code not in ranking["commute"]
    selected = [row for row in diagnostics["outcomes"] if row.get("adm_cd10") == code]
    assert {row["arm"] for row in selected} == affected_arms
    for row in selected:
        assert (row["empty"], row["engine_filter_passed"], row["met_commute"]) == (0, 1, 1)
        assert row["minutes"] == commute.minutes
        assert row["met_deposit"] == int(rent.median_deposit <= p.max_deposit)
        assert row["met_rent"] == int(rent.median_rent <= p.max_rent)
        assert row["has_dong_rent_stats"] == int(rent.fallback == "dong")
        assert row["fare_km"] is None and row["fare_won"] is None
    with (out / "outcomes.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 7
    for row in rows:
        if row["arm"] in affected_arms:
            assert (row["empty"], row["adm_cd10"], row["fare_km"], row["fare_won"]) == (
                "0",
                code,
                "",
                "",
            )


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, *args):
        return iter(self.rows)


def test_engine_picks_meet_the_commute_cap(simulated):
    _, results = simulated

    for r in results:
        engine = r.arms["engine"]
        if engine is not None:
            assert engine.minutes <= r.persona.max_commute_min
            assert engine.met[2] is True


def _api_top_codes(client, persona):
    body = {
        "destination": {"lat": persona.lat, "lng": persona.lng},
        "budget": {"max_deposit": persona.max_deposit, "max_rent": persona.max_rent},
        "max_commute_min": persona.max_commute_min,
        "weights": protocol.ENGINE_WEIGHTS,
        "area_band": persona.area_band,
        "limit": protocol.TOP_N,
    }
    response = client.post("/v1/recommendations/areas", json=body)
    assert response.status_code == 200
    return [area["adm_cd10"] for area in response.json()["data"]["areas"]]


def test_engine_arm_equals_the_api_top_result(simulated, seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.setitem(app.dependency_overrides, get_commute_store, lambda: CommuteStore(COMMUTE))
    client = TestClient(app)
    for r in simulated[1]:
        codes = _api_top_codes(client, r.persona)
        engine = r.arms["engine"]
        assert (codes[0] if codes else None) == (engine and engine.adm_cd10)
        assert list(r.top["engine"]) == codes


def test_empty_recommendation_keeps_filter_reason_and_input_fingerprints(
    seeded_dsn, world, tmp_path
):
    broke = Persona("tuning-900", "SNU", "서울대입구", 37.4812, 126.9527, 0, 1, 30, "le33")
    with psycopg.connect(seeded_dsn) as conn:
        [result] = run.evaluate(conn, world, [broke], SETTINGS)

    assert result.arms["engine"] is None
    hashes = {
        "graph_sha256": "1" * 64,
        "dong_walk_sha256": "2" * 64,
        "db_snapshot_sha256": "3" * 64,
    }
    metadata = {"split": "tuning", "git_sha": "a" * 40, "seed": 1}
    out = tmp_path / "empty"
    run.write_results(out, [broke], [result], hashes, metadata)
    with (out / "outcomes.csv").open(encoding="utf-8-sig", newline="") as f:
        engine = next(row for row in csv.DictReader(f) if row["arm"] == "engine")
    assert engine["empty"] == "1" and engine["adm_cd10"] == ""
    assert engine["empty_reason"] == result.empty_reason and engine["empty_reason"]
    assert engine["engine_filter_passed"] == ""
    assert {key: engine[key] for key in hashes} == hashes
    assert (engine["split"], engine["git_sha"], engine["seed"]) == ("tuning", "a" * 40, "1")


def test_results_are_exported_as_csv_and_json(simulated, tmp_path):
    tmp_path = tmp_path / "out"
    personas, results = simulated

    run.write_results(tmp_path, personas, results, {}, {})

    with (tmp_path / "personas.csv").open(encoding="utf-8-sig", newline="") as f:
        persona_rows = list(csv.DictReader(f))
    with (tmp_path / "outcomes.csv").open(encoding="utf-8-sig", newline="") as f:
        outcome_rows = list(csv.DictReader(f))
    assert len(persona_rows) == 12 and "weights" not in persona_rows[0]
    assert persona_rows[0]["station_name"] in FIXTURE_DESTINATIONS
    assert len(outcome_rows) == 12 * 7
    assert {r["arm"] for r in outcome_rows} == ALL_ARMS
    empty = [r for r in outcome_rows if r["empty"] == "1"]
    assert all(r["adm_cd10"] == "" for r in empty)
    document = json.loads((tmp_path / "diagnostics.json").read_text(encoding="utf-8"))
    assert set(document) == {"outcomes", "rankings", "data", "settings"}
    assert len(document["outcomes"]) == len(outcome_rows)
    selected = [r for r in document["outcomes"] if not r["empty"]]
    assert selected and all(
        row["engine_filter_passed"] for row in selected if row["arm"] == "engine"
    )
    assert any(row["median_rent"] > 0 and row["median_deposit"] >= 0 for row in selected)
    assert document["rankings"] == [
        {
            "persona_id": r.persona.id,
            **{key: list(values) for key, values in r.top.items()},
        }
        for r in results
    ]
    assert {p.name for p in tmp_path.iterdir()} == {
        "personas.csv",
        "outcomes.csv",
        "diagnostics.json",
    }


def test_serialization_failure_leaves_no_output_directory(simulated, tmp_path, monkeypatch):
    # 반쯤 쓴 검증용 폴더가 남으면 "한 번만" 검사가 다시 돌리는 것을 막는다. 다 만든 뒤에 쓴다.
    personas, results = simulated
    monkeypatch.setattr(run, "_json_text", lambda *a: 1 / 0)

    with pytest.raises(ZeroDivisionError):
        run.write_results(tmp_path / "out", personas, results, {}, {})

    assert not (tmp_path / "out").exists()


def test_csv_write_failure_leaves_no_output_directory(simulated, tmp_path, monkeypatch):
    personas, results = simulated
    original = Path.write_text

    def fail_second_csv(self, *args, **kwargs):
        if self.name == "outcomes.csv":
            raise OSError("simulated disk failure")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_second_csv)
    with pytest.raises(OSError, match="disk failure"):
        run.write_results(tmp_path / "out", personas, results, {}, {})
    assert not list(tmp_path.iterdir())


# ── 명령행 ──────────────────────────────────────────────────


@pytest.fixture
def cli(seeded_dsn, monkeypatch, tmp_path):
    """합성 그래프 파일과 채운 사전 등록 값으로 main을 부른다."""
    graph_path = tmp_path / "commute_graph_v1.json"
    graph_path.write_text(
        json.dumps(
            {
                "version": 1,
                "lines": [{"id": k, "name": k, "headway_min": v} for k, v in fx.HEADWAYS.items()],
                "stations": [
                    {"id": i, "name": n, "lat": la, "lng": lo, "lines": ls}
                    for i, n, la, lo, ls in fx.STATIONS
                ],
                "edges": [
                    {"from": a, "to": b, "line": ln, "minutes": m, "km": km}
                    for a, b, ln, m, km in fx.EDGES
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    walk_path = tmp_path / "dong_station_walk_v1.json"
    points = {d.adm_cd10: (d.lat, d.lng) for d in fx.DONGS}
    write_dong_walk(walk_path, points, GRAPH, file_sha256(graph_path))
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(graph_path))
    monkeypatch.setenv("SARI_DONG_WALK", str(walk_path))
    filled = {
        "RONE_RATE_PCT": {band: fx.CONVERSION[size] for band, size in run.SIZE_BAND.items()},
        "RONE_RATE_MONTH": "2026-07",
        "MAX_COMMUTE_CHOICES": (30, 45),
        "HELDOUT_SEED_SHA256": seed_digest(HELD),
        "DESTINATIONS": tuple(FIXTURE_DESTINATIONS),
        "N_PERSONAS": 6,
    }
    for name, value in filled.items():
        monkeypatch.setattr(protocol, name, value)
    monkeypatch.setattr(run, "HELDOUT_LOG", tmp_path / "heldout-runs.tsv")
    monkeypatch.setattr(
        run, "_heldout_marker", lambda digest: tmp_path / f"heldout-{digest}.started"
    )
    monkeypatch.setattr(run, "git_sha", lambda: "a" * 40)
    return tmp_path


def test_protocol_uses_the_agreed_september_rone_settings():
    settings = protocol.settings()

    assert settings.rate_pct == {"le33": 4.63, "33to60": 4.56, "gt60": 4.55}
    assert settings.rate_month == "2026-09"
    assert settings.max_commute_choices == (40, 45, 50)


def test_cli_runs_a_tuning_split_and_records_the_data_vintage(cli, capsys):
    out = cli / "tuning-1"

    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(out)]) == 0

    summary = json.loads((out / "diagnostics.json").read_text(encoding="utf-8"))
    assert len(summary["rankings"]) == 6
    assert summary["settings"]["split"] == "tuning" and summary["settings"]["seed"] == 1
    assert summary["settings"]["git_sha"] == run.git_sha()
    # 페르소나 예산은 DB 내용에 달려 있어 어떤 데이터로 돌렸는지 함께 남긴다.
    data = summary["data"]
    assert data["rent_period"] == ["2025-09-01", "2026-08-31"]
    assert data["engine_rate"] == {
        "le33": {"month": "2026-07", "pct": 5.8},
        "33to60": {"month": "2026-07", "pct": 5.2},
        "gt60": {"month": "2026-07", "pct": 4.6},
    }
    assert data["rent_computed"] and data["scores_computed"]
    assert data["graph_sha256"] == file_sha256(cli / "commute_graph_v1.json")
    assert data["budget_pool"] == len(_period_budgets())
    # 합성 폴리곤에서는 맞닿은 구가 없는 구가 있어 경고가 나온다(실데이터에서는 0개여야 한다).
    assert "맞닿은 구가 없는 구" in capsys.readouterr().err


def test_cli_refuses_the_heldout_seed_on_the_tuning_split(cli):
    with pytest.raises(ValueError, match="검증용 시드"):
        run.main(["--split", "tuning", "--seed", str(HELD), "--out", str(cli / "peek")])


@pytest.mark.parametrize("split", ["tuning", "heldout"])
def test_cli_records_matching_csv_metadata_and_hashes_the_commute_files_it_loaded(
    cli, monkeypatch, split
):
    graph = cli / "commute_graph_v1.json"
    walk = cli / "dong_station_walk_v1.json"
    graph_hash, walk_hash = file_sha256(graph), file_sha256(walk)
    evaluate = run.evaluate

    def replace_inputs(*args, **kwargs):
        graph.write_bytes(b"new graph")
        walk.write_bytes(b"new walk")
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(run, "evaluate", replace_inputs)
    out = cli / split
    db_hash = "3" * 64
    seed = 1 if split == "tuning" else HELD
    args = [
        "--split",
        split,
        "--seed",
        str(seed),
        "--out",
        str(out),
        "--db-snapshot-sha256",
        db_hash,
    ]
    if split == "heldout":
        args += ["--commit", run.git_sha()]
    assert run.main(args) == 0
    summary = json.loads((out / "diagnostics.json").read_text(encoding="utf-8"))
    data = summary["data"]
    assert data["graph_sha256"] == graph_hash != file_sha256(graph)
    assert data["dong_walk_sha256"] == walk_hash != file_sha256(walk)
    assert data["db_snapshot_sha256"] == db_hash

    expected = {
        "graph_sha256": graph_hash,
        "dong_walk_sha256": walk_hash,
        "db_snapshot_sha256": db_hash,
        "split": split,
        "git_sha": run.git_sha(),
        "seed": str(seed),
    }
    assert {key: str(summary["settings"][key]) for key in ("split", "git_sha", "seed")} == {
        key: expected[key] for key in ("split", "git_sha", "seed")
    }
    for filename in ("personas.csv", "outcomes.csv"):
        with (out / filename).open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        assert rows
        assert all({key: row[key] for key in expected} == expected for row in rows)


@pytest.mark.parametrize("db_hash", ["", "a" * 63, "A" * 64, "x" * 64])
def test_cli_refuses_an_invalid_db_snapshot_hash(db_hash, tmp_path, capsys):
    out = tmp_path / "invalid"
    args = [
        "--split", "tuning", "--seed", "1", "--out", str(out), "--db-snapshot-sha256", db_hash,
    ]  # fmt: skip

    with pytest.raises(SystemExit) as err:
        run.main(args)
    assert err.value.code == 2
    assert "--db-snapshot-sha256는 소문자 16진수 SHA-256(64자)" in capsys.readouterr().err
    assert not out.exists()


def test_cli_uses_the_legacy_commute_pair_with_no_paths_configured(cli, monkeypatch):
    graph = cli / "commute_graph_v1.json"
    monkeypatch.setattr(build, "DEFAULT_OUT", cli / "new" / graph.name)
    monkeypatch.setattr(build, "LEGACY_OUT", graph)
    monkeypatch.delenv("SARI_COMMUTE_GRAPH")
    monkeypatch.delenv("SARI_DONG_WALK")
    out = cli / "tuning-1"
    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(out)]) == 0
    summary = json.loads((out / "diagnostics.json").read_text(encoding="utf-8"))
    assert summary["data"]["graph_sha256"] == file_sha256(graph)


def _heldout_args(out, commit="a" * 40):
    return ["--split", "heldout", "--seed", str(HELD), "--out", str(out), "--commit", commit]


@pytest.mark.parametrize("sha", ["unknown", "a" * 40 + "-dirty"])
def test_unreproducible_heldout_run_does_not_claim_the_seed(cli, monkeypatch, sha):
    monkeypatch.setattr(run, "git_sha", lambda: sha)
    out = cli / "heldout"
    with pytest.raises(SystemExit, match="변경 사항이 없는 Git 작업 트리"):
        run.main(_heldout_args(out))
    assert not out.exists()
    assert not (cli / "heldout-runs.tsv").exists()
    assert not list(cli.glob("heldout-*.started"))


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM conversion_rate WHERE size_band = 'le30'",
        "UPDATE conversion_rate SET month = '2026-08-01' WHERE size_band = 'le30'",
        "UPDATE conversion_rate SET rate_pct = 4.63 WHERE size_band = 'le30'",
    ],
    ids=["missing-band", "wrong-month", "wrong-rate"],
)
def test_engine_rate_mismatch_does_not_consume_the_heldout_seed(cli, seeded_dsn, change):
    with psycopg.connect(seeded_dsn) as conn:
        saved = conn.execute("SELECT * FROM conversion_rate WHERE size_band = 'le30'").fetchone()
        conn.execute(sql.SQL(change))
    try:
        out = cli / "heldout"
        with pytest.raises(ValueError, match="엔진 전환율.*사전 등록"):
            run.main(_heldout_args(out))
        assert not out.exists()
        assert not list(cli.glob("heldout-*.started"))
    finally:
        with psycopg.connect(seeded_dsn) as conn:
            conn.execute("DELETE FROM conversion_rate WHERE size_band = 'le30'")
            conn.execute("INSERT INTO conversion_rate VALUES (%s, %s, %s, %s, %s)", saved)


def test_missing_commute_graph_does_not_claim_the_heldout_seed(cli, monkeypatch):
    monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(cli / "missing.json"))
    out = cli / "heldout"

    with pytest.raises(FileNotFoundError):
        run.main(_heldout_args(out))

    assert not out.exists()
    assert not list(cli.glob("heldout-*.started"))


def test_cli_runs_the_heldout_split_only_once(cli):
    out = cli / "heldout"
    args = _heldout_args(out)

    assert run.main(args) == 0
    with pytest.raises(SystemExit, match="한 번만"):
        run.main(args)


def test_heldout_run_is_logged_and_refused_in_another_folder(cli):
    # 출력 폴더만 보면 --out을 바꿔 다시 돌릴 수 있다. 시드 해시를 키로 한 기록이 막는다.
    first = _heldout_args(cli / "a")
    assert run.main(first) == 0

    [line] = (cli / "heldout-runs.tsv").read_text(encoding="utf-8").splitlines()
    assert line.split("\t")[0] == seed_digest(HELD)
    with pytest.raises(SystemExit, match="한 번만"):
        run.main(_heldout_args(cli / "b"))
    assert not (cli / "b").exists()


def test_tuning_runs_are_not_logged(cli):
    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(cli / "t")]) == 0
    assert not (cli / "heldout-runs.tsv").exists()


def test_tuning_cannot_overwrite_heldout_results(cli):
    out = cli / "heldout"
    assert run.main(_heldout_args(out)) == 0
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    with pytest.raises(SystemExit, match="결과 폴더"):
        run.main(["--split", "tuning", "--seed", "1", "--out", str(out)])
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before


@pytest.mark.parametrize("legacy", [False, True])
def test_record_only_recovers_completed_files_without_reopening_the_database(
    cli, monkeypatch, legacy
):
    out = cli / "heldout"
    log = cli / "heldout-runs.tsv"
    original = Path.replace

    def fail_log(self, target):
        if target == log:
            raise PermissionError("simulated log failure")
        return original(self, target)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "replace", fail_log)
        with pytest.raises(PermissionError, match="log failure"):
            run.main(_heldout_args(out))
    assert not log.exists()
    if legacy:
        completion = out / "diagnostics.json"
        settings = json.loads(completion.read_text(encoding="utf-8"))["settings"]
        (out / "summary.json").write_text(json.dumps({"settings": settings}), encoding="utf-8")
        completion.unlink()
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    monkeypatch.delenv("DATABASE_URL")

    with monkeypatch.context() as scoped:
        scoped.setattr(run, "HELDOUT_LOG", cli / "other-worktree.tsv")
        with pytest.raises(SystemExit, match="시작 표식과 완료된 결과"):
            run.main([*_heldout_args(out), "--record-only"])

    assert run.main([*_heldout_args(out), "--record-only"]) == 0
    assert run.main([*_heldout_args(out), "--record-only"]) == 0
    [line] = log.read_text(encoding="utf-8").splitlines()
    assert line.split("\t")[2:] == [out.name, "a" * 40]
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before


def test_eval_connection_keeps_one_read_only_snapshot(cli, monkeypatch):
    evaluate = run.evaluate

    def verify_transaction(conn, *args, **kwargs):
        assert conn.execute("SHOW transaction_isolation").fetchone() == ("repeatable read",)
        assert conn.execute("SHOW transaction_read_only").fetchone() == ("on",)
        return evaluate(conn, *args, **kwargs)

    monkeypatch.setattr(run, "evaluate", verify_transaction)
    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(cli / "t")]) == 0


def test_completed_run_can_be_reproduced_without_creating_a_second_log_entry(cli):
    first = cli / "first"
    copy = cli / "repeat"
    log = cli / "heldout-runs.tsv"
    db_snapshot = ["--db-snapshot-sha256", "3" * 64]
    assert run.main([*_heldout_args(first), *db_snapshot]) == 0
    original = log.read_bytes()

    with pytest.raises(SystemExit, match="시드와 커밋이 없다"):
        run.main([*_heldout_args(copy), *db_snapshot, "--reproduce-from", str(cli / "missing.tsv")])
    assert run.main([*_heldout_args(copy), *db_snapshot, "--reproduce-from", str(log)]) == 0
    assert log.read_bytes() == original
    assert {p.name: p.read_bytes() for p in first.iterdir()} == {
        p.name: p.read_bytes() for p in copy.iterdir()
    }


def test_git_sha_is_the_commit_or_unknown_without_git(monkeypatch):
    assert run.git_sha() == "unknown" or re.fullmatch("[0-9a-f]{40}(-dirty)?", run.git_sha())

    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(run.subprocess, "run", no_git)
    assert run.git_sha() == "unknown"


@pytest.mark.parametrize(
    ("porcelain", "expected"), [("", "a" * 40), (" M x.py\n", "a" * 40 + "-dirty")]
)
def test_git_sha_marks_a_dirty_tree(monkeypatch, porcelain, expected):
    def fake_git(args, **kwargs):
        out = porcelain if "status" in args else "a" * 40 + "\n"
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(run.subprocess, "run", fake_git)
    assert run.git_sha() == expected


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없다")
def test_git_sha_ignores_untracked_files_in_a_real_repo(tmp_path):
    # 검증용 시작 표식, data/derived 그래프, 옛 출력 폴더는 추적하지 않는 파일이라 dirty가 아니다.
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)  # noqa: S603, S607

    git("init", "-q")
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    git("add", "a.py")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    (tmp_path / "heldout-0.started").write_text("", encoding="utf-8")

    assert re.fullmatch("[0-9a-f]{40}", run.git_sha(tmp_path))
    (tmp_path / "a.py").write_text("x = 2\n", encoding="utf-8")  # 추적하는 파일을 고치면 dirty
    assert run.git_sha(tmp_path).endswith("-dirty")


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없다")
def test_linked_worktrees_share_the_heldout_claim(tmp_path):
    repo = tmp_path / "저장소"
    other = tmp_path / "연결 작업 트리"
    repo.mkdir()
    run._git(repo, "init", "-q")
    run._git(
        repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--allow-empty", "-m", "init"
    )
    run._git(repo, "worktree", "add", "--detach", str(other), "HEAD")
    digest, sha = seed_digest(HELD), run.git_sha(repo)
    marker = run._heldout_marker(digest, repo)
    assert marker == run._heldout_marker(digest, other)

    run._claim_heldout(marker, tmp_path / "first", sha)
    with pytest.raises(SystemExit, match="이미 시작됐다"):
        run._claim_heldout(run._heldout_marker(digest, other), tmp_path / "other-output", sha)
    assert run.git_sha(other) == sha


def test_heldout_run_verifies_commit_before_claiming_and_publishing(cli, monkeypatch):
    marker = cli / f"heldout-{seed_digest(HELD)}.started"
    calls = []

    def fake_sha(*args):
        calls.append(marker.exists())
        return "b" * 40

    monkeypatch.setattr(run, "git_sha", fake_sha)
    out = cli / "e"
    assert run.main(_heldout_args(out, "b" * 40)) == 0

    assert calls == [False, True]
    summary = json.loads((out / "diagnostics.json").read_text(encoding="utf-8"))
    [line] = (cli / "heldout-runs.tsv").read_text(encoding="utf-8").splitlines()
    assert summary["settings"]["git_sha"] == line.split("\t")[3] == "b" * 40


def test_heldout_run_refuses_a_different_commit_before_or_during_calculation(cli, monkeypatch):
    out = cli / "heldout"
    with pytest.raises(SystemExit, match="실행 커밋"):
        run.main(_heldout_args(out, "b" * 40))
    assert not list(cli.glob("heldout-*.started"))

    commits = iter(["a" * 40, "b" * 40])
    monkeypatch.setattr(run, "git_sha", lambda: next(commits))
    with pytest.raises(SystemExit, match="결과를 게시하지 않았다"):
        run.main(_heldout_args(out))
    assert not out.exists()
    assert not (cli / "heldout-runs.tsv").exists()


def test_an_overlapping_heldout_run_is_refused_before_computing(cli, monkeypatch):
    # 다른 실행이 이미 시작해 표식을 만들었으면(아직 기록 전) 계산 전에 멈춘다.
    marker = cli / f"heldout-{seed_digest(HELD)}.started"
    marker.write_text("", encoding="utf-8")
    monkeypatch.setattr(run, "evaluate", lambda *a: 1 / 0)  # 계산까지 가면 실패한다

    with pytest.raises(SystemExit, match="한 번만.*--record-only"):
        run.main(_heldout_args(cli / "c"))
    assert not (cli / "c").exists()


def test_a_heldout_run_leaves_its_start_marker(cli):
    assert run.main(_heldout_args(cli / "d")) == 0
    assert (cli / f"heldout-{seed_digest(HELD)}.started").exists()


def test_cli_refuses_to_run_with_empty_placeholders(cli, monkeypatch):
    monkeypatch.setattr(protocol, "RONE_RATE_MONTH", None)

    with pytest.raises(ValueError, match="RONE_RATE_MONTH"):
        run.main(["--split", "tuning", "--seed", "1", "--out", str(cli / "x")])
