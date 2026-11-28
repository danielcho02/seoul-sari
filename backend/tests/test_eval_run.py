"""S8a 실행기: 합성 DB에서 실제 추천 엔진으로 끝까지 돈다(실제 결과는 보지 않는다)."""

import csv
import dataclasses
import json
import re
import shutil
import subprocess
from collections import Counter

import psycopg
import pytest
import s4_fixtures as fx
from fastapi.testclient import TestClient

from sari.api.areas import CommuteData, CommuteStore, get_commute_store
from sari.api.main import app
from sari.commute.build import file_sha256, write_dong_walk
from sari.eval import protocol, run
from sari.eval.fare import FareConfig
from sari.eval.kpi import summarize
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
    legal_cap_pct=4.5,
    max_commute_choices=(30, 45, 60),
    kpi1_margin_man=5.0,
    fare=FareConfig(1000, 10.0, ((50.0, 5.0, 100), (None, 8.0, 100))),
    n_personas=12,
    n_boot=200,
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
                assert o.cost >= 0 and o.minutes >= 0 and 0 <= o.conditions <= 1


def test_auxiliary_baselines_head_their_top5_lists(simulated):
    # ⑤⑥은 월세 순·통근 순 상위 5의 1위다(두 값이 따로 놀지 않는다).
    _, results = simulated

    for r in results:
        assert set(r.top) == {"engine", "rent", "commute"}
        for arm, key in (("B5", "rent"), ("B6", "commute"), ("engine", "engine")):
            first = r.top[key][0].adm_cd10 if r.top[key] else None
            assert first == (r.arms[arm] and r.arms[arm].adm_cd10)
            assert len(r.top[key]) <= 5
        minutes = [o.minutes for o in r.top["commute"]]
        assert minutes == sorted(minutes)
    assert any(r.top["rent"] for r in results)  # 합성 DB에서도 예산 안 동이 있다


def test_a_dong_without_a_fare_distance_is_left_out_of_the_auxiliary_lists(
    simulated, seeded_dsn, world, monkeypatch
):
    # 가장 가까운 역이 승차역이 아니면 통근 값이 있어도 운임 거리가 없을 수 있다. 그런 동은
    # ⑤⑥·상위 5 목록에서 빼고 실행을 멈추지 않는다(헤드라인 팔이 고르지 않은 동).
    _, results = simulated
    headline = ("engine", "B1", "B2", "B3", "B4")
    persona, ghost = next(
        (r.persona, o.adm_cd10)
        for r in results
        for key in ("rent", "commute")
        for o in r.top[key]
        if o.fare_won > 0  # 열차를 타는 동(walk_only는 운임 거리를 보지 않는다)
        and all(r.arms[a] is None or r.arms[a].adm_cd10 != o.adm_cd10 for a in headline)
    )
    real = run.commute_minutes

    def no_fare_station(*args, **kwargs):
        batch = real(*args, **kwargs)
        batch.dongs[ghost] = dataclasses.replace(batch.dongs[ghost], nearest_station="NOWHERE")
        return batch

    monkeypatch.setattr(run, "commute_minutes", no_fare_station)
    with psycopg.connect(seeded_dsn) as conn:
        [r] = run.evaluate(conn, world, [persona], SETTINGS)

    assert ghost not in {o.adm_cd10 for key in ("engine", "rent", "commute") for o in r.top[key]}
    assert all(r.arms[a] is None or r.arms[a].adm_cd10 != ghost for a in ("B5", "B6"))


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, *args):
        return iter(self.rows)


def test_dong_codes_stop_when_two_dongs_share_a_name():
    rows = [("관악구", "청룡동", "1162059500"), ("관악구", "청룡동", "1162059999")]

    with pytest.raises(ValueError, match=r"같은 \(구, 행정동\)"):
        run._dong_codes(_Rows(rows))
    assert run._dong_codes(_Rows(rows[:1])) == {("관악구", "청룡동"): "1162059500"}


def test_engine_picks_meet_the_commute_cap(simulated):
    _, results = simulated

    for r in results:
        engine = r.arms["engine"]
        if engine is not None:
            assert engine.minutes <= r.persona.max_commute_min
            assert engine.met[2] is True


def test_engine_arm_equals_the_api_top_result(simulated, seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(COMMUTE)
    try:
        client = TestClient(app)
        for r in simulated[1]:
            p = r.persona
            body = {
                "destination": {"lat": p.lat, "lng": p.lng},
                "budget": {"max_deposit": p.max_deposit, "max_rent": p.max_rent},
                "max_commute_min": p.max_commute_min,
                "weights": protocol.ENGINE_WEIGHTS,
                "area_band": p.area_band,
                "limit": 1,
            }
            areas = client.post("/v1/recommendations/areas", json=body).json()["data"]["areas"]
            engine = r.arms["engine"]
            assert (areas[0]["adm_cd10"] if areas else None) == (engine and engine.adm_cd10)
    finally:
        app.dependency_overrides.clear()


def test_empty_recommendation_is_a_failure_in_the_denominator(seeded_dsn, world):
    broke = Persona("tuning-900", "SNU", "서울대입구", 37.4812, 126.9527, 0, 1, 30, "le33")
    with psycopg.connect(seeded_dsn) as conn:
        [result] = run.evaluate(conn, world, [broke], SETTINGS)

    assert result.arms["engine"] is None
    summary = summarize([result], SETTINGS)
    assert summary["engine_empty"] == 1
    assert summary["rone"]["all"]["dominance"] == {"n": 1, "mean": 0.0, "ci": [0.0, 0.0]}


def test_results_are_exported_as_csv_and_json(simulated, tmp_path):
    personas, results = simulated
    summary = summarize(results, SETTINGS)

    run.write_results(tmp_path, personas, results, summary)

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
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8")) == summary
    charts = json.loads((tmp_path / "charts.json").read_text(encoding="utf-8"))
    assert set(charts) == {"light", "dark"} and set(charts["light"]) >= {"dominance", "kpi1"}


def test_a_failed_export_leaves_no_partial_output(simulated, tmp_path, monkeypatch):
    # 반쯤 쓴 검증용 폴더가 남으면 "한 번만" 검사가 다시 돌리는 것을 막는다. 다 만든 뒤에 쓴다.
    personas, results = simulated
    monkeypatch.setattr(run, "chart_specs", lambda *a: 1 / 0)

    with pytest.raises(ZeroDivisionError):
        run.write_results(tmp_path / "out", personas, results, summarize(results, SETTINGS))

    assert not (tmp_path / "out").exists()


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
        "RONE_RATE_PCT": SETTINGS.rate_pct,
        "RONE_RATE_MONTH": "2026-07",
        "BOK_BASE_RATE_PCT": 2.5,
        "MAX_COMMUTE_CHOICES": (30, 45),
        "HELDOUT_SEED_SHA256": seed_digest(HELD),
        "KPI1_MARGIN_MAN": 5.0,
        "DESTINATIONS": tuple(FIXTURE_DESTINATIONS),
        "N_PERSONAS": 6,
        "N_BOOT": 100,
    }
    for name, value in filled.items():
        monkeypatch.setattr(protocol, name, value)
    monkeypatch.setattr(run, "HELDOUT_LOG", tmp_path / "heldout-runs.tsv")
    return tmp_path


def test_cli_runs_a_tuning_split_and_records_the_data_vintage(cli, capsys):
    out = cli / "tuning-1"

    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(out)]) == 0

    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["n_personas"] == 6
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


def test_cli_runs_the_heldout_split_only_once(cli):
    out = cli / "heldout"
    args = ["--split", "heldout", "--seed", str(HELD), "--out", str(out)]

    assert run.main(args) == 0
    with pytest.raises(SystemExit, match="한 번만"):
        run.main(args)


def test_heldout_run_is_logged_and_refused_in_another_folder(cli):
    # 출력 폴더만 보면 --out을 바꿔 다시 돌릴 수 있다. 시드 해시를 키로 한 기록이 막는다.
    first = ["--split", "heldout", "--seed", str(HELD), "--out", str(cli / "a")]
    assert run.main(first) == 0

    [line] = (cli / "heldout-runs.tsv").read_text(encoding="utf-8").splitlines()
    assert line.split("\t")[0] == seed_digest(HELD)
    with pytest.raises(SystemExit, match="한 번만"):
        run.main(["--split", "heldout", "--seed", str(HELD), "--out", str(cli / "b")])
    assert not (cli / "b").exists()


def test_tuning_runs_are_not_logged(cli):
    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(cli / "t")]) == 0
    assert not (cli / "heldout-runs.tsv").exists()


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


def test_heldout_run_reads_the_commit_once_before_claiming(cli, monkeypatch):
    # 표식을 만들기 전에 한 번 읽고, 요약과 실행 기록에 같은 값을 쓴다.
    marker = cli / f"heldout-{seed_digest(HELD)}.started"
    calls = []

    def fake_sha(*args):
        calls.append(marker.exists())
        return "b" * 40

    monkeypatch.setattr(run, "git_sha", fake_sha)
    out = cli / "e"
    assert run.main(["--split", "heldout", "--seed", str(HELD), "--out", str(out)]) == 0

    assert calls == [False]
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    [line] = (cli / "heldout-runs.tsv").read_text(encoding="utf-8").splitlines()
    assert summary["settings"]["git_sha"] == line.split("\t")[3] == "b" * 40


def test_an_overlapping_heldout_run_is_refused_before_computing(cli, monkeypatch):
    # 다른 실행이 이미 시작해 표식을 만들었으면(아직 기록 전) 계산 전에 멈춘다.
    marker = cli / f"heldout-{seed_digest(HELD)}.started"
    marker.write_text("", encoding="utf-8")
    monkeypatch.setattr(run, "evaluate", lambda *a: 1 / 0)  # 계산까지 가면 실패한다

    # 복구 방법(결과 폴더가 없는지 확인 → 표식 삭제 → 기록)을 알려 준다.
    with pytest.raises(SystemExit, match="한 번만.*결과 폴더.*표식을 지우고.*보고서"):
        run.main(["--split", "heldout", "--seed", str(HELD), "--out", str(cli / "c")])
    assert not (cli / "c").exists()


def test_a_heldout_run_leaves_its_start_marker(cli):
    assert run.main(["--split", "heldout", "--seed", str(HELD), "--out", str(cli / "d")]) == 0
    assert (cli / f"heldout-{seed_digest(HELD)}.started").exists()


def test_cli_refuses_to_run_with_empty_placeholders(cli, monkeypatch):
    monkeypatch.setattr(protocol, "KPI1_MARGIN_MAN", None)

    with pytest.raises(ValueError, match="KPI1_MARGIN_MAN"):
        run.main(["--split", "tuning", "--seed", "1", "--out", str(cli / "x")])


# ── S8b: 참가자 통근 외부 정답(통근 모델 값) ──────────────────


CANDS = (("관악구", "청룡동"), ("관악구", "서원동"), ("강남구", "역삼1동"))


def _person(pid, gu, dong, station, minutes=30.0, a_cands=CANDS, order=1):
    from sari.eval.participants import Participant

    return Participant(
        id=pid, order=order, a_minutes=10.0, b_minutes=5.0, a_completed=None not in a_cands,
        b_completed=True, a_candidates=a_cands, b_candidates=CANDS,
        a_self=tuple(c is not None for c in a_cands), b_self=(True,) * 3, a_satisfaction=3,
        b_satisfaction=4, sus=(3,) * 10, home_gu=gu, home_dong=dong, commute_station=station,
        commute_minutes=minutes, commute_bus=False,
        a_apps=2, b_apps=1, b_empty=False, b_relax_path=None, b_recovered=None,
    )  # fmt: skip


# ── S8b: K2 판정 스크립트(#56 2·3행) ──────────────────────────


def _task(station, max_deposit=1000, max_rent=60, max_commute=40, band="le33"):
    return protocol.Task(station, max_deposit, max_rent, max_commute, band)


def _expected_valid(conn, task):
    """같은 규칙을 독립으로 계산: 동 중앙값 둘 다 예산 안 + 통근 모델 ≤ 최대 통근."""
    from sari.commute.calc import commute_minutes

    facts, _ = run.fetch_area_facts(
        conn, task.area_band, run.ALL_HOUSING_TYPES, task.max_deposit, task.max_rent
    )
    st = resolve_destinations(GRAPH, [task.station])[0]
    commutes = commute_minutes(GRAPH, st.lat, st.lng, COMMUTE.dongs).dongs
    return {
        code
        for code, f in facts.items()
        if f.rent is not None
        and f.rent.median_deposit <= task.max_deposit
        and f.rent.median_rent <= task.max_rent
        and code in commutes
        and commutes[code].minutes <= task.max_commute_min
    }


def test_candidate_validity_judges_each_slot_by_dong_medians_and_the_commute_model(seeded_dsn):
    tasks = {"T1": _task("서울대입구"), "T2": _task("강남", 3000, 80, 45)}
    people = [_person("P01", None, None, None, None, a_cands=(*CANDS[:2], None))]
    with psycopg.connect(seeded_dsn) as conn:
        validity, valid_dongs, period = run.candidate_validity(conn, COMMUTE, people, tasks)
        expected = {name: _expected_valid(conn, task) for name, task in tasks.items()}
        vintage = run.data_vintage(conn)

    codes = {"청룡동": "1162059500", "서원동": "1162064500", "역삼1동": "1168064000"}
    # 순서 1: 기존 방식(a) = T1, 서비스(b) = T2. 빈 칸은 None(실패로 센다).
    assert validity["P01"]["a"] == (
        codes["청룡동"] in expected["T1"],
        codes["서원동"] in expected["T1"],
        None,
    )
    assert validity["P01"]["b"] == tuple(codes[d] in expected["T2"] for _, d in CANDS)
    assert valid_dongs == {name: len(v) for name, v in expected.items()}
    assert period == vintage["rent_period"] and None not in period  # 판정에 쓴 월세 통계 기간
    # 손으로 아는 경우: 역삼1동(월세 80·보증금 2,000)은 T1 예산(1,000/60) 밖이다
    assert codes["역삼1동"] not in expected["T1"]


@pytest.mark.parametrize(
    "missing", [{"period_start": None, "period_end": None}, {"period_end": None}]
)
def test_candidate_validity_stops_without_rent_statistics(seeded_dsn, monkeypatch, missing):
    real = run.fetch_area_facts

    def no_rent(*args, **kwargs):
        facts, src = real(*args, **kwargs)
        return facts, dataclasses.replace(src, **missing)

    monkeypatch.setattr(run, "fetch_area_facts", no_rent)
    tasks = {"T1": _task("서울대입구"), "T2": _task("강남", 3000, 80, 45)}
    people = [_person("P01", None, None, None, None)]
    # 빈 DB면 모든 과제가 유효 동 0곳으로 빠지고 보고서가 과제 설계 탓을 한다. 그 전에 멈춘다
    with psycopg.connect(seeded_dsn) as conn, pytest.raises(ValueError, match="월세 통계가 없다"):
        run.candidate_validity(conn, COMMUTE, people, tasks)


def test_candidate_validity_stops_on_unknown_dongs_and_unresolved_stations(seeded_dsn):
    tasks = {"T1": _task("서울대입구"), "T2": _task("서울대입구")}
    wrong = [_person("P01", None, None, None, None, a_cands=(("강남구", "청룡동"), None, None))]
    with psycopg.connect(seeded_dsn) as conn:
        with pytest.raises(ValueError, match="P01"):
            run.candidate_validity(conn, COMMUTE, wrong, tasks)
        with pytest.raises(ValueError, match="판교"):
            run.candidate_validity(
                conn,
                COMMUTE,
                [_person("P02", None, None, None, None)],
                {**tasks, "T2": _task("판교")},
            )


def test_participant_model_minutes_use_the_engine_commute_model(seeded_dsn):
    from sari.commute.calc import commute_minutes

    people = [
        _person("P01", "관악구", "청룡동", "서울대입구"),
        _person("P02", "종로구", "사직동", "광화문역"),  # 끝 "역"은 무시한다
        _person("P03", None, None, None, None),  # 집 정보 없음
    ]
    with psycopg.connect(seeded_dsn) as conn:
        got = run.participant_model_minutes(conn, COMMUTE, people)

    snu, ghm = GRAPH.stations["SNU"], GRAPH.stations["GHM"]
    assert got == {
        "P01": commute_minutes(GRAPH, snu.lat, snu.lng, COMMUTE.dongs).dongs["1162059500"].minutes,
        "P02": commute_minutes(GRAPH, ghm.lat, ghm.lng, COMMUTE.dongs).dongs["1111053000"].minutes,
    }


def test_participant_model_minutes_stop_on_unknown_dongs_and_skip_unknown_stations(seeded_dsn):
    with psycopg.connect(seeded_dsn) as conn:
        with pytest.raises(ValueError, match="P01"):
            run.participant_model_minutes(
                conn, COMMUTE, [_person("P01", "강남구", "청룡동", "강남")]
            )
        # 서울 밖(판교 등)·없는 역은 실행을 멈추지 않고 "모델 값 없음"으로 센다
        got = run.participant_model_minutes(
            conn, COMMUTE, [_person("P02", "관악구", "청룡동", "판교")]
        )
        assert got == {"P02": None}


def test_participant_model_minutes_are_none_when_unreachable(seeded_dsn, monkeypatch):
    far = dataclasses.replace(COMMUTE, dongs={})  # 대표점 도보 자료가 없는 동
    with psycopg.connect(seeded_dsn) as conn:
        got = run.participant_model_minutes(conn, far, [_person("P01", "관악구", "청룡동", "강남")])
    assert got == {"P01": None}


def test_cli_report_computes_commute_error_statistics_from_the_model(cli, tmp_path):
    from sari.eval.participants import COLUMNS, participant_rows

    sim = tmp_path / "sim"
    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(sim)]) == 0
    people = [
        _person("P01", "관악구", "청룡동", "서울대입구", 20.0),
        _person("P02", "종로구", "사직동", "광화문", 25.0),
    ]
    csv_path = tmp_path / "participants.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows(participant_rows(people))
    out = tmp_path / "report.md"

    args = ["report", "--sim", str(sim), "--participants", str(csv_path), "--out", str(out)]
    assert run.main(args) == 0

    text = out.read_text(encoding="utf-8")
    section = text.split("## 4. 통근 외부 정답")[1].split("## 5.")[0]
    assert "| 전체 | 2 |" in section
    assert "검증용(heldout)이 아닌 `tuning`" in text
    assert "X_s(만족도 기준)를 정하지 않아" in text  # protocol의 X_s는 아직 TODO다
    # 참가자별 모델 값은 어떤 출력 파일에도 남지 않는다(보고서·차트에는 집계값만)
    charts = (tmp_path / "report.charts.json").read_text(encoding="utf-8")
    assert "P01" not in section and "P01" not in charts


def _write_people(path, people):
    from sari.eval.participants import COLUMNS, participant_rows

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows(participant_rows(people))


def test_cli_report_runs_the_k2_judgement_once_task_stations_are_set(cli, tmp_path, monkeypatch):
    tasks = {"T1": _task("서울대입구"), "T2": _task("광화문", 3000, 80, 45)}
    monkeypatch.setattr(protocol, "TASKS", tasks)
    sim = tmp_path / "sim"
    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(sim)]) == 0
    csv_path, out = tmp_path / "p.csv", tmp_path / "report.md"
    _write_people(csv_path, [_person("P01", None, None, None, None)])

    assert (
        run.main(["report", "--sim", str(sim), "--participants", str(csv_path), "--out", str(out)])
        == 0
    )

    text = out.read_text(encoding="utf-8")
    k2 = next(line for line in text.splitlines() if line.startswith("| K2 "))
    assert "보류" not in k2
    assert "판정 스크립트" not in text.split("### 5.1")[1].split("### 5.2")[0]
    assert "청룡동" not in text  # 참가자가 고른 동은 보고서에 옮기지 않는다(집계값만)
    start, end = json.loads((sim / "summary.json").read_text(encoding="utf-8"))["data"][
        "rent_period"
    ]
    assert f"월세 통계 기간: {start} ~ {end}" in text.split("### 3.3")[1].split("### 3.4")[0]


def test_k2_judgement_needs_every_task_station_not_just_one(monkeypatch):
    # 과제 목적지 역은 전부(all) 정해져야 판정 스크립트가 돈다. 하나라도 비면(any) 보류한다.
    # 집·통근도 적지 않았으면 DB를 열지 않고 빈 값만 돌려준다.
    monkeypatch.setattr(protocol, "TASKS", {"T1": _task("서울대입구"), "T2": _task(None)})
    monkeypatch.delenv("DATABASE_URL", raising=False)

    inputs = run._participant_inputs([_person("P01", None, None, None, None)])

    assert inputs == ({}, None, None, None)


def test_cli_report_stops_cleanly_on_an_unknown_home_dong(cli, tmp_path):
    from sari.eval.participants import COLUMNS, participant_rows

    sim = tmp_path / "sim"
    assert run.main(["--split", "tuning", "--seed", "1", "--out", str(sim)]) == 0
    csv_path = tmp_path / "participants.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows(participant_rows([_person("P01", "강남구", "청룡동", "강남")]))

    with pytest.raises(SystemExit, match="P01"):
        run.main(["report", "--sim", str(sim), "--participants", str(csv_path), "--out", "r.md"])


def test_candidate_validity_counts_a_commute_equal_to_the_limit_as_valid(seeded_dsn):
    from sari.commute.calc import commute_minutes

    st = resolve_destinations(GRAPH, ["서울대입구"])[0]
    limit = commute_minutes(GRAPH, st.lat, st.lng, COMMUTE.dongs).dongs["1162059500"].minutes
    people = [_person("P01", None, None, None, None)]  # 기존 방식(a) 첫 칸 = 청룡동

    def first_slot(max_commute):
        tasks = {t: _task("서울대입구", 100_000, 10_000, max_commute) for t in ("T1", "T2")}
        with psycopg.connect(seeded_dsn) as conn:
            validity, _, _ = run.candidate_validity(conn, COMMUTE, people, tasks)
        return validity["P01"]["a"][0]

    assert first_slot(limit) is True  # ≤ 최대 통근
    assert first_slot(limit - 0.5) is False
