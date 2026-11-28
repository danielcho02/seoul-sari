"""S10b 계약(#93) 중 DB가 필요 없는 부분: 스키마 모양, 중요도 판정, 입력 검증.
API 응답과 회귀 스냅샷은 test_safety_contract.py가 본다.
"""

import json

import pytest
from pydantic import ValidationError

from sari.api.openapi import OPENAPI_PATH
from sari.api.safety_ranking import DEFAULT_WEIGHTS, plan_ranking
from sari.api.schemas import Weights
from sari.eval.protocol import ENGINE_WEIGHTS

ZERO = {"cost": 0, "commute": 0, "station": 0, "amenity": 0}


def schemas() -> dict:
    return json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))["components"]["schemas"]


def weights(**kw) -> Weights:
    return Weights.model_validate({**ZERO, **kw})


# ── 계약: 커밋된 docs/api/openapi.json의 모양 ─────────────────


def test_request_contract_adds_optional_safety_weight_defaulting_to_zero():
    w = schemas()["Weights"]

    assert list(w["properties"])[-1] == "safety"
    assert "safety" not in w["required"]
    safety = w["properties"]["safety"]
    assert (safety["type"], safety["minimum"], safety["maximum"]) == ("integer", 0, 100)
    # 스키마에 default를 넣으면 생성 타입에서 필수가 된다(프런트 요청 전부가 바뀐다)
    assert "default" not in safety
    assert Weights.model_validate({**ZERO, "cost": 1}).safety == 0


def test_response_contract_always_has_safety_fields_and_optional_ranking_state():
    s = schemas()

    for model in ("Breakdown", "BuildingBreakdown", "Area", "Building"):
        assert "safety" in s[model]["required"]
    assert set(s["Safety"]["required"]) == {"band", "cctv_count", "bell_count"}
    assert set(s["BuildingSafety"]["required"]) == {"band", "cctv_count", "bell_count", "basis"}
    assert s["Safety"]["properties"]["band"]["anyOf"][0]["enum"] == ["high", "medium", "low"]
    for meta in ("AreaMeta", "BuildingMeta"):
        assert "safety_ranking" not in s[meta]["required"]
        assert list(s[meta]["properties"])[-1] == "safety_ranking"
    assert s["AreaMeta"]["properties"]["safety_ranking"]["enum"] == [
        "applied", "partial", "unavailable", "fallback_partial", "fallback_unavailable",
    ]  # fmt: skip


def test_new_response_fields_come_after_the_existing_ones():
    s = schemas()

    assert list(s["Breakdown"]["properties"])[:4] == ["cost", "commute", "station", "amenity"]
    for model in ("Breakdown", "BuildingBreakdown", "Area", "Building"):
        assert list(s[model]["properties"])[-1] == "safety"


def test_default_weights_match_the_eval_engine_screen_default():
    assert DEFAULT_WEIGHTS == ENGINE_WEIGHTS


# ── 중요도 판정(plan S10b 공통 순위 규칙의 "전부 NULL" 줄) ──────


@pytest.mark.parametrize(
    ("kw", "scores", "expected_weights", "state"),
    [
        ({"cost": 7, "commute": 3}, [None] * 5, {**ZERO, "cost": 7, "commute": 3}, None),
        ({"cost": 7, "safety": 0}, [None] * 5, {**ZERO, "cost": 7}, None),
        ({"cost": 7, "safety": 50}, [None] * 5, {**ZERO, "cost": 7}, "unavailable"),
        ({"safety": 100}, [None] * 5, DEFAULT_WEIGHTS, "fallback_unavailable"),
        ({"cost": 7, "safety": 50}, [], {**ZERO, "cost": 7}, None),
        ({"safety": 100}, [], ZERO, None),
    ],
)
def test_plan_ranking_with_no_known_safety_value(kw, scores, expected_weights, state):
    four, safety, got = plan_ranking(weights(**kw), scores)

    assert (four, safety, got) == (
        expected_weights,
        0,
        state,
    )  # 안심 값이 없으니 안심 중요도는 쓰지 않는다


@pytest.mark.parametrize(
    ("kw", "scores", "expected_weights", "safety", "state"),
    [
        ({"cost": 7, "safety": 50}, [0.0, 5.0], {**ZERO, "cost": 7}, 50, "applied"),  # 0점도 값
        ({"cost": 7, "safety": 50}, [0.0, None], {**ZERO, "cost": 7}, 50, "partial"),
        ({"safety": 100}, [0.0, 5.0], ZERO, 100, "applied"),
        ({"safety": 100}, [0.0, None], DEFAULT_WEIGHTS, 0, "fallback_partial"),
        ({"cost": 7, "safety": 0}, [0.0, 5.0], {**ZERO, "cost": 7}, 0, None),
    ],
)
def test_plan_ranking_with_known_safety_values(kw, scores, expected_weights, safety, state):
    assert plan_ranking(weights(**kw), scores) == (expected_weights, safety, state)


# ── 입력 검증 ───────────────────────────────────────────────


@pytest.mark.parametrize("bad", [-1, 101, 1.5, "10", True, None])
def test_safety_weight_uses_the_same_range_rule_as_the_other_weights(bad):
    with pytest.raises(ValidationError):
        weights(cost=1, safety=bad)


def test_all_five_weights_zero_is_rejected_but_safety_alone_is_accepted():
    with pytest.raises(ValidationError):
        weights(safety=0)
    with pytest.raises(ValidationError):
        Weights.model_validate(ZERO)
    assert weights(safety=1).safety == 1
