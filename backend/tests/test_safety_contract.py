"""S10b 계약(#93): weights.safety, breakdown.safety, safety 객체, meta.safety_ranking.

회귀 스냅샷(tests/snapshots/s10b_baseline.json)은 S10b 계약을 더하기 전 코드로 만든 응답이다.
안심 중요도를 생략하거나 0으로 보내면 새 키만 빼고 값과 키 순서가 모두 같아야 한다.
순위·점수 계산은 이 단계에 없다(2f): S10a 데이터가 없어 모든 후보의 안심 값이 NULL이다.
"""

import copy
import json
from pathlib import Path

import psycopg
import pytest
import s4_fixtures as fx
import s6b_fixtures as bx
from fastapi.testclient import TestClient
from s10b_cases import AREAS_URL, BUILDINGS_URL, DONGS, EMPTY_BUDGET, cases

from sari.api.areas import CommuteData, CommuteStore, get_commute_store
from sari.api.buildings import PredictionStore, get_prediction_store
from sari.api.main import app
from sari.api.safety_ranking import DEFAULT_WEIGHTS

SNAPSHOT = Path(__file__).parent / "snapshots" / "s10b_baseline.json"
GRAPH = fx.build_graph()
COMMUTE = CommuteData(GRAPH, fx.build_dong_walk(GRAPH), bx.GRAPH_SHA)
DONGS_P1 = DONGS["P1"]


@pytest.fixture(scope="module")
def seeded_dsn():
    from conftest import _create_database, _drop_database

    from sari.db.migrate import apply_migrations

    dsn = _create_database()
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        fx.seed(conn)
        bx.seed_buildings(conn)
    yield dsn
    _drop_database(dsn)


@pytest.fixture
def api(seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.delenv("SARI_RENT_MODEL_DIR", raising=False)
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(COMMUTE)
    app.dependency_overrides[get_prediction_store] = lambda: PredictionStore()
    yield TestClient(app)
    app.dependency_overrides.clear()


def with_safety(payload: dict, safety: int | None) -> dict:
    out = copy.deepcopy(payload)
    if safety is not None:
        out["weights"]["safety"] = safety
    return out


def strip_new_keys(node):
    """S10b가 더한 키(safety·safety_ranking)만 뺀다. 기존 응답에는 이 이름의 키가 없었다."""
    if isinstance(node, dict):
        return {
            k: strip_new_keys(v) for k, v in node.items() if k not in ("safety", "safety_ranking")
        }
    if isinstance(node, list):
        return [strip_new_keys(v) for v in node]
    return node


def dumps(body) -> str:
    """키 순서까지 비교하는 문자열(sort_keys 없음). 테스트를 돌린 날짜(적재 시각)는 가린다."""
    out = copy.deepcopy(body)
    sources = out.get("meta", {}).get("sources", {})
    for key in ("rent", "scores"):
        if key in sources:
            sources[key] = "<run date>"
    return json.dumps(out, ensure_ascii=False, indent=1)


# ── 회귀 스냅샷 ─────────────────────────────────────────────


def test_snapshot_covers_personas_and_empty_results_on_both_apis():
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))

    assert set(snap) == set(cases())
    assert all(snap[f"areas/{p}"]["data"]["areas"] for p in fx.PERSONAS)
    for p in fx.PERSONAS:  # 페르소나마다 건물이 하나 이상 있어야 건물 순위를 지킨다
        assert any(d["buildings"] for d in snap[f"buildings/{p}"]["data"]["dongs"]), p
    assert snap["areas/empty"]["data"]["areas"] == []
    assert not any(d["buildings"] for d in snap["buildings/empty"]["data"]["dongs"])


@pytest.mark.parametrize("safety", [None, 0], ids=["omitted", "zero"])
@pytest.mark.parametrize("name", list(cases()))
def test_omitted_or_zero_safety_keeps_existing_response_values_and_order(api, name, safety):
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    url, payload = cases()[name]

    res = api.post(url, json=with_safety(payload, safety))

    assert res.status_code == 200
    assert dumps(strip_new_keys(res.json())) == dumps(snap[name])


# ── 새 필드와 안심 중요도 처리 ─────────────────────────────────

ZERO = {"cost": 0, "commute": 0, "station": 0, "amenity": 0}


def _areas(api, **weight_changes) -> dict:
    payload = copy.deepcopy(fx.P1)
    payload["weights"] = {**payload["weights"], **weight_changes}
    res = api.post(AREAS_URL, json=payload)
    assert res.status_code == 200
    return res.json()


def _buildings(api, **weight_changes) -> dict:
    payload = {**copy.deepcopy(fx.P1), "adm_cd10s": DONGS_P1}
    payload["weights"] = {**payload["weights"], **weight_changes}
    res = api.post(BUILDINGS_URL, json=payload)
    assert res.status_code == 200
    return res.json()


def test_areas_always_carry_unknown_safety_until_s10a_data_exists(api):
    areas = _areas(api)["data"]["areas"]

    assert areas
    for a in areas:
        assert a["breakdown"]["safety"] is None
        assert a["safety"] == {"band": None, "cctv_count": None, "bell_count": None}


def test_buildings_carry_unknown_safety_with_basis_from_stored_coordinates(api):
    buildings = [b for d in _buildings(api)["data"]["dongs"] for b in d["buildings"]]

    assert {b["location"] is None for b in buildings} == {True, False}  # 두 경우를 모두 본다
    for b in buildings:
        assert b["breakdown"]["safety"] is None
        basis = "dong" if b["location"] is None else "building"
        assert b["safety"] == {"band": None, "cctv_count": None, "bell_count": None, "basis": basis}


@pytest.mark.parametrize("fetch", [_areas, _buildings])
def test_no_ranking_state_without_safety_weight(fetch, api):
    assert "safety_ranking" not in fetch(api)["meta"]
    assert "safety_ranking" not in fetch(api, safety=0)["meta"]


@pytest.mark.parametrize("fetch", [_areas, _buildings])
def test_mixed_weights_rank_like_omitted_safety_and_report_unavailable(fetch, api):
    base = fetch(api)

    mixed = fetch(api, safety=40)

    assert mixed["meta"]["safety_ranking"] == "unavailable"
    assert dumps(strip_new_keys(mixed)) == dumps(strip_new_keys(base))


@pytest.mark.parametrize("fetch", [_areas, _buildings])
def test_safety_only_ranks_with_the_default_weights_and_reports_fallback(fetch, api):
    default = fetch(api, **DEFAULT_WEIGHTS)

    only = fetch(api, **ZERO, safety=100)

    assert only["meta"]["safety_ranking"] == "fallback_unavailable"
    assert dumps(strip_new_keys(only)) == dumps(strip_new_keys(default))


@pytest.mark.parametrize("url", [AREAS_URL, BUILDINGS_URL])
@pytest.mark.parametrize("weights", [ZERO, {**ZERO, "safety": 0}, {**ZERO, "safety": 101}])
def test_all_five_zero_or_out_of_range_weights_are_422(api, url, weights):
    extra = {"adm_cd10s": DONGS_P1} if url == BUILDINGS_URL else {}

    res = api.post(url, json={**fx.P1, **extra, "weights": weights})

    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("url", [AREAS_URL, BUILDINGS_URL])
def test_empty_result_has_no_ranking_state_even_with_safety_weight(api, url):
    extra = {"adm_cd10s": DONGS_P1} if url == BUILDINGS_URL else {}
    weights = {**fx.P1["weights"], "safety": 100}

    res = api.post(url, json={**fx.P1, **extra, "budget": EMPTY_BUDGET, "weights": weights})

    assert res.status_code == 200
    assert "safety_ranking" not in res.json()["meta"]
