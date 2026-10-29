"""S4 순수 함수: 하드 필터, 백분위, 가중합 순위, 빈 결과 사유, 템플릿 문장."""

import random
from datetime import date

import pytest

from sari import recommend
from sari.commute.calc import CommuteResult
from sari.commute.params import MAX_WALK_KM
from sari.recommend import (
    FACTORS,
    UNKNOWN_PERCENTILE,
    AreaFacts,
    RentFacts,
    SourceMeta,
    empty_reason,
    hard_filter,
    percentile_ranks,
    rank,
    reason_text,
)


def _facts(code, share=0.5, conv=60.0, amenity=50.0, transit=50.0, fallback="dong", n=100):
    rent = None if share is None else RentFacts(n, share, 55.0, 1000.0, conv, fallback)
    return AreaFacts(code, f"관악구 {code}", rent, amenity, transit, {"cafe": 3})


PERIOD = "2025-09~2026-08"


def _commute(minutes, walk=5.0, far=False, transfers=0, mode="subway"):
    return CommuteResult(minutes, transfers, "S1", walk, far, mode)


def test_percentile_ranks_are_mid_ranks_with_mean_50():
    # 중간 순위: 100 × (자기보다 작은 수 + 자기 이하인 수) / 2 / k. 동률은 같은 값, 평균은 50.
    assert percentile_ranks([10, 20, 20, 40]) == [12.5, 50.0, 50.0, 87.5]
    assert percentile_ranks([7]) == [50.0]
    assert percentile_ranks([3, 3, 3]) == [50.0, 50.0, 50.0]
    assert percentile_ranks([]) == []
    for values in ([1, 2], [5, 1, 9, 9, 2], list(range(7))):
        assert sum(percentile_ranks(values)) / len(values) == pytest.approx(UNKNOWN_PERCENTILE)


@pytest.mark.parametrize("known", [[10.0], [10.0, 90.0], [10.0, 40.0, 90.0]])
def test_worst_known_dong_never_scores_above_an_unknown_dong(known):
    # 꼭대기 순위(bisect_right)였을 때 아는 동이 하나뿐이면 최하 점수도 100으로 모름(50)을 이겼다.
    facts = {f"k{i}": _facts(f"k{i}", transit=v) for i, v in enumerate(known)}
    facts["u"] = _facts("u", transit=None)
    candidates, _ = hard_filter(facts, {k: _commute(10) for k in facts}, 120, 0.0)

    scores = {
        r.candidate.facts.adm_cd10: r.score
        for r in rank(candidates, {"cost": 0, "commute": 0, "station": 100, "amenity": 0})
    }

    assert scores["k0"] <= scores["u"] == UNKNOWN_PERCENTILE


@pytest.mark.parametrize(
    ("budget_ok", "commute_ok", "expected"),
    [
        (0, 5, "NO_AREA_IN_BUDGET"),
        (5, 0, "NO_AREA_IN_COMMUTE"),
        (0, 0, "NO_AREA_IN_BOTH"),
        (3, 4, "NO_AREA_IN_BOTH"),  # 둘 다 있지만 겹치지 않는다
    ],
)
def test_empty_reason(budget_ok, commute_ok, expected):
    assert empty_reason(budget_ok, commute_ok) == expected


def test_hard_filter_bounds_are_inclusive_and_missing_rent_fails_budget():
    facts = {
        "a": _facts("a", share=0.2),
        "b": _facts("b", share=0.19),
        "c": _facts("c", share=None),
        "d": _facts("d", share=0.9),
    }
    commutes = {"a": _commute(40), "b": _commute(10), "c": _commute(10), "d": _commute(40.4)}

    candidates, reason = hard_filter(facts, commutes, max_commute_min=40, min_share=0.2)

    assert [c.facts.adm_cd10 for c in candidates] == ["a"]
    assert reason is None


def test_hard_filter_skips_dongs_without_commute_and_reports_reason():
    facts = {"a": _facts("a", share=0.1), "b": _facts("b", share=0.9)}

    candidates, reason = hard_filter(facts, {"a": _commute(5)}, max_commute_min=30, min_share=0.2)

    assert candidates == []
    assert reason == "NO_AREA_IN_BOTH"


def _ranked_codes(facts, commutes, weights):
    candidates, _ = hard_filter(facts, commutes, max_commute_min=120, min_share=0.0)
    return [r.candidate.facts.adm_cd10 for r in rank(candidates, weights)]


def test_rank_orders_by_weighted_percentiles_and_scale_of_weights_does_not_matter():
    facts = {
        "cheap": _facts("cheap", share=0.9, conv=40),
        "near": _facts("near", share=0.3, conv=70),
    }
    commutes = {"cheap": _commute(40), "near": _commute(10)}

    by_cost = _ranked_codes(
        facts, commutes, {"cost": 80, "commute": 20, "station": 0, "amenity": 0}
    )
    scaled = _ranked_codes(facts, commutes, {"cost": 8, "commute": 2, "station": 0, "amenity": 0})
    by_commute = _ranked_codes(
        facts, commutes, {"cost": 20, "commute": 80, "station": 0, "amenity": 0}
    )

    assert by_cost == scaled == ["cheap", "near"]
    assert by_commute == ["near", "cheap"]


def test_rank_breakdown_and_score_are_0_to_100():
    facts = {"a": _facts("a", share=0.9, conv=40), "b": _facts("b", share=0.3, conv=70)}
    candidates, _ = hard_filter(facts, {"a": _commute(30), "b": _commute(10)}, 120, 0.0)

    top = rank(candidates, {"cost": 40, "commute": 20, "station": 20, "amenity": 20})[0]

    assert top.candidate.facts.adm_cd10 == "a"
    # 중간 순위(2개): 더 나은 쪽 75, 못한 쪽 25, 같으면 50.
    assert top.breakdown == {"cost": 75.0, "commute": 25.0, "station": 50.0, "amenity": 50.0}
    assert top.score == pytest.approx(55.0)  # (40×75 + 20×25 + 20×50 + 20×50) / 100


def test_cost_uses_budget_share_only_when_conversion_rate_is_missing():
    facts = {"a": _facts("a", share=0.5, conv=None), "b": _facts("b", share=0.6, conv=None)}
    candidates, _ = hard_filter(facts, {"a": _commute(10), "b": _commute(10)}, 120, 0.0)

    ranked = rank(candidates, {"cost": 100, "commute": 0, "station": 0, "amenity": 0})

    assert [(r.candidate.facts.adm_cd10, r.breakdown["cost"]) for r in ranked] == [
        ("b", 75.0),
        ("a", 25.0),
    ]


def test_rank_rejects_all_zero_weights():
    candidates, _ = hard_filter({"a": _facts("a")}, {"a": _commute(10)}, 120, 0.0)

    with pytest.raises(ValueError, match="중요도"):
        rank(candidates, dict.fromkeys(FACTORS, 0))


@pytest.mark.parametrize(
    ("rate_month", "period_end", "stale"),
    [
        (None, date(2026, 8, 31), True),  # 전환율이 아예 없다
        (date(2026, 7, 1), date(2026, 8, 31), False),
        (date(2026, 5, 1), date(2026, 8, 31), False),  # 3개월 차이까지는 최신으로 본다
        (date(2026, 4, 1), date(2026, 8, 31), True),
        (date(2026, 4, 1), None, False),  # 월세 기간이 없으면 비교할 기준이 없다
    ],
)
def test_conversion_rate_is_stale_after_three_months(rate_month, period_end, stale):
    meta = SourceMeta(None, period_end, None, None, rate_month, None if rate_month is None else 5.8)

    assert meta.rate_stale is stale


def test_unknown_scores_are_left_out_of_percentiles_and_count_as_neutral_50():
    # a는 dong_score가 없다(모름). 모름은 아는 동의 백분위에서 빠지고, 총점에는 고정 중간값 50으로
    # 들어간다. 분모는 언제나 중요도 전체 합이다(동마다 다시 나누지 않는다).
    facts = {
        "a": _facts("a", amenity=None, transit=None),
        "b": _facts("b", amenity=1, transit=1),
        "c": _facts("c", amenity=2, transit=2),
    }
    candidates, _ = hard_filter(facts, {k: _commute(10) for k in facts}, 120, 0.0)
    weights = {"cost": 10, "commute": 10, "station": 40, "amenity": 40}

    ranked = {r.candidate.facts.adm_cd10: r for r in rank(candidates, weights)}

    assert ranked["a"].breakdown == {"cost": 50.0, "commute": 50.0, "station": None,
                                     "amenity": None}  # fmt: skip
    # 모두 같은 cost·commute는 50. (10×50 + 10×50 + 40×50 + 40×50) / 100
    assert ranked["a"].score == pytest.approx(50.0)
    assert ranked["b"].breakdown["station"] == 25.0  # 아는 2개 중 중간 순위(모름은 빠진다)
    assert ranked["b"].score == pytest.approx(30.0)
    only_station = rank(candidates, {"cost": 0, "commute": 0, "station": 100, "amenity": 0})
    assert {r.candidate.facts.adm_cd10: r.score for r in only_station} == {
        "a": 50.0, "b": 25.0, "c": 75.0
    }  # fmt: skip


@pytest.mark.parametrize("station_weight", [99, 100])
def test_unknown_station_does_not_jump_to_the_top_when_station_matters_most(station_weight):
    # 다시 나누던 때: 중요도 99에서는 모르는 동이 1위(cost만 남음), 100에서는 0점 꼴찌였다.
    # 모르는 동 z는 코드가 가장 뒤라 동점 정렬(코드 순)로는 가운데에 올 수 없다.
    facts = {
        "z": _facts("z", share=0.9, transit=None),
        "b": _facts("b", share=0.3, transit=10),
        "c": _facts("c", share=0.5, transit=90),
    }
    candidates, _ = hard_filter(facts, {k: _commute(10) for k in facts}, 120, 0.0)
    weights = {"cost": 100 - station_weight, "commute": 0, "station": station_weight, "amenity": 0}

    ranked = rank(candidates, weights)
    scores = {r.candidate.facts.adm_cd10: r.score for r in ranked}

    # 교통 백분위: c 75, z 50(모름), b 25. 점수가 엄격히 c > z > b다(동점이 아니다).
    assert [r.candidate.facts.adm_cd10 for r in ranked] == ["c", "z", "b"]
    assert scores["c"] > scores["z"] > scores["b"]


def test_factor_unknown_for_every_candidate_is_null_not_100():
    facts = {"a": _facts("a", share=0.4, amenity=None, transit=None),
             "b": _facts("b", share=0.6, amenity=None, transit=None)}  # fmt: skip
    candidates, _ = hard_filter(facts, {"a": _commute(10), "b": _commute(10)}, 120, 0.0)

    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))

    assert all(r.breakdown["station"] is None and r.breakdown["amenity"] is None for r in ranked)
    # 모두 모르면 모두 50이라 순위에 영향이 없다: (62.5+50+50+50)/4, (37.5+50+50+50)/4
    assert [(r.candidate.facts.adm_cd10, r.score) for r in ranked] == [("b", 53.125), ("a", 46.875)]


def _random_case(rng):
    n = rng.randint(1, 30)
    facts, commutes = {}, {}
    for i in range(n):
        code = f"{i:02d}"
        facts[code] = _facts(
            code,
            share=rng.choice([0.2, 0.4, 0.6, rng.random()]),
            conv=rng.choice([50.0, 60.0, rng.uniform(30, 90)]),
            amenity=rng.choice([None, 50.0, rng.uniform(0, 100)]),
            transit=rng.choice([None, 50.0, rng.uniform(0, 100)]),
        )
        commutes[code] = _commute(rng.choice([20.0, rng.uniform(5, 60)]))
    weights = {f: rng.randint(0, 100) for f in FACTORS}
    if not any(weights.values()):
        weights["cost"] = 1
    return facts, commutes, weights


def _top5_mean(facts, commutes, weights, factor):
    candidates, _ = hard_filter(facts, commutes, 120, 0.0)
    top = rank(candidates, weights)[:5]
    # 모름은 총점에 들어간 값(UNKNOWN_PERCENTILE)으로 센다. 순위가 실제로 쓰는 값이다.
    used = [UNKNOWN_PERCENTILE if (v := r.breakdown[factor]) is None else v for r in top]
    return sum(used) / len(used)


@pytest.mark.parametrize("factor", ["cost", "commute", "station", "amenity"])
def test_property_raising_one_weight_never_lowers_its_top5_mean(factor):
    rng = random.Random(f"s4-{factor}")  # noqa: S311 - 재현 가능한 속성 테스트 입력
    for _ in range(3000):
        facts, commutes, weights = _random_case(rng)
        before = _top5_mean(facts, commutes, weights, factor)
        raised = {**weights, factor: min(100, weights[factor] + rng.randint(1, 60))}
        assert _top5_mean(facts, commutes, raised, factor) >= before - 1e-9


def test_reason_text_uses_only_computed_numbers():
    facts = {"a": _facts("a", share=0.42, fallback="dong")}
    candidates, _ = hard_filter(facts, {"a": _commute(33.6, walk=6.2, transfers=1)}, 120, 0.0)
    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))[0]

    text = reason_text(ranked, "서울대입구", PERIOD)

    assert "서울대입구역까지 걸어서 6분" in text
    assert "목적지까지 지하철로 34분(환승 1회)" in text
    assert "2025-09~2026-08 월세 계약 중 42%가 예산 안" in text
    assert "관악구 a의 월세 중앙값은 55만원" in text
    assert "최근 12개월" not in text
    assert "구 값" not in text and "버스" not in text


def test_reason_text_says_walking_when_walking_is_fastest():
    facts = {"a": _facts("a")}
    commute = _commute(12.4, walk=3, mode="walk_only")
    candidates, _ = hard_filter(facts, {"a": commute}, 120, 0.0)
    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))[0]

    text = reason_text(ranked, "서울대입구", PERIOD)

    assert "목적지까지 걸어서 12분" in text
    assert "지하철로" not in text and "환승" not in text


def test_reason_text_marks_fallback_and_far_station():
    facts = {"a": _facts("a", fallback="gu")}
    candidates, _ = hard_filter(facts, {"a": _commute(20, walk=19, far=True)}, 120, 0.0)
    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))[0]

    text = reason_text(ranked, "신림역", PERIOD)

    assert "신림역까지" in text and "신림역역" not in text
    assert "구 전체 값" in text
    # 시세와 예산 안 비율 모두 구 값이라, 이 동의 값처럼 쓰지 않는다.
    assert "관악구 a의" not in text
    assert "구 전체 월세 중앙값은 55만원" in text
    assert "구 전체 월세 계약 중 50%가 예산 안" in text
    assert "버스 이용 시 달라질 수 있습니다" in text
    assert f"역이 {MAX_WALK_KM:g}km 넘게" in text


def test_reason_text_far_station_distance_follows_the_commute_parameter(monkeypatch):
    monkeypatch.setattr(recommend, "MAX_WALK_KM", 1.5)
    facts = {"a": _facts("a")}
    candidates, _ = hard_filter(facts, {"a": _commute(20, walk=25, far=True)}, 120, 0.0)
    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))[0]

    assert "역이 1.5km 넘게" in reason_text(ranked, "신림", PERIOD)


@pytest.mark.parametrize(
    ("amenity", "transit", "expected"),
    [
        (50.0, None, "교통 점수 자료가 없어 총점에서 중간값(50)으로 계산했습니다."),
        (None, 50.0, "생활편의 점수 자료가 없어 총점에서 중간값(50)으로 계산했습니다."),
        (None, None, "교통·생활편의 점수 자료가 없어 총점에서 중간값(50)으로 계산했습니다."),
        (50.0, 50.0, None),
    ],
)
def test_reason_text_says_when_a_score_was_imputed(amenity, transit, expected):
    facts = {"a": _facts("a", amenity=amenity, transit=transit)}
    candidates, _ = hard_filter(facts, {"a": _commute(20)}, 120, 0.0)
    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))[0]

    text = reason_text(ranked, "신림", PERIOD)

    if expected is None:
        assert "중간값(50)" not in text
    else:
        assert text.count("중간값(50)") == 1 and expected in text


def test_reason_text_names_seoul_scope_for_seoul_fallback():
    facts = {"a": _facts("a", share=0.3, fallback="seoul")}
    candidates, _ = hard_filter(facts, {"a": _commute(20)}, 120, 0.0)
    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))[0]

    text = reason_text(ranked, "신림", PERIOD)

    assert "서울 전체 월세 중앙값은 55만원" in text
    assert "서울 전체 월세 계약 중 30%가 예산 안" in text
    assert "관악구 a의" not in text
