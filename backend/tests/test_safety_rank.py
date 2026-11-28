"""S10b 순위 규칙(#93, plan "지역·건물 추천 공통 순위 규칙"): 안심 중요도를 가중합에 넣는다.

DB 없이 두 순위 함수(rank·rank_buildings)를 같은 입력으로 돌려 두 API의 규칙이 같은지 본다.
API 응답과 상태 필드는 test_safety_contract.py가 본다.
"""

import random
from dataclasses import dataclass
from datetime import date

import pytest

from sari.api.safety_ranking import DEFAULT_WEIGHTS, plan_ranking
from sari.api.schemas import Weights
from sari.commute.calc import CommuteResult
from sari.recommend import FACTORS, UNKNOWN_PERCENTILE, AreaFacts, Candidate, RentFacts, rank
from sari.recommend_buildings import BandStats, BuildingRow, Scores, rank_buildings
from sari.recommend_buildings import Candidate as BuildingCandidate

ZERO = {"cost": 0, "commute": 0, "station": 0, "amenity": 0}
UNIT = 100 / 12  # plan의 재현 예는 백분위를 12분의 몇으로 적는다


@dataclass(frozen=True)
class Row:
    """후보 한 곳. level이 클수록 주거비가 낮고(좋고), minutes가 작을수록 통근이 짧다."""

    id: str
    level: float
    minutes: float
    safety: float | None = None
    transit: float | None = None
    amenity: float | None = None


def _commute(minutes: float) -> CommuteResult:
    return CommuteResult(minutes, 0, "S1", 5.0, False, "subway")


def _area(r: Row) -> Candidate:
    rent = RentFacts(100, r.level / 20, 55.0, 1000.0, None, "dong")  # 전환율 없음 → 예산 안 비율만
    facts = AreaFacts(r.id, r.id, rent, r.amenity, r.transit, {})
    return Candidate(facts, rent, _commute(r.minutes), r.safety)


def _building(r: Row, adm: str = "1162059500") -> BuildingCandidate:
    rent = 100 - 5 * r.level  # 환산월세가 낮을수록 좋다
    stats = BandStats(rent, rent, rent, 500.0, 500.0, 8, date(2026, 8, 1), 2015, 25.0)
    row = BuildingRow(adm, r.id, r.id, "아파트", "주소", "1162010100", False, 1, 0, None,
                      stats, None, False, None)  # fmt: skip
    scores = None if r.transit is None and r.amenity is None else Scores(r.amenity, r.transit, {})
    return BuildingCandidate(row, stats, _commute(r.minutes), "dong", scores, "dong", r.safety)


def run_areas(rows, weights):
    cands = [_area(r) for r in rows]
    four, safety, state = plan_ranking(
        Weights.model_validate(weights), [c.safety_score for c in cands]
    )
    return rank(cands, four, safety), state, lambda r: r.candidate.facts.adm_cd10


def run_buildings(rows, weights):
    cands = [_building(r) for r in rows]
    four, safety, state = plan_ranking(
        Weights.model_validate(weights), [c.safety_score for c in cands]
    )
    return rank_buildings(cands, four, None, safety), state, lambda r: r.candidate.row.key


RUNNERS = pytest.mark.parametrize("run", [run_areas, run_buildings], ids=["areas", "buildings"])


def ids(ranked, ident) -> list[str]:
    return [ident(r) for r in ranked]


# ── plan의 고정 재현 예 ─────────────────────────────────────

# 주거비 백분위 [1,3,5,7,9,11], 통근 [9,11,3,5,1,7], 안심 [NULL,NULL,6,10,NULL,2] (각 ×100/12)
# 통근은 분이 짧을수록 높다. 안심은 값이 있는 C·D·F 셋의 중간 순위 백분위(원점수 60·100·20).
EXAMPLE = [
    Row("A", 1, 20, None),
    Row("B", 2, 10, None),
    Row("C", 3, 50, 60),
    Row("D", 4, 40, 100),
    Row("E", 5, 60, None),
    Row("F", 6, 30, 20),
]
COST = {"A": 1, "B": 3, "C": 5, "D": 7, "E": 9, "F": 11}


def example_weights(cost):
    return {**ZERO, "cost": cost, "commute": 30, "safety": 90}


@RUNNERS
def test_example_percentiles_scores_and_orders(run):
    ranked, state, ident = run(EXAMPLE, example_weights(10))
    by_id = {ident(r): r for r in ranked}

    assert state == "partial"
    assert {k: round(r.breakdown["cost"] / UNIT, 6) for k, r in by_id.items()} == COST
    assert {k: round(r.breakdown["commute"] / UNIT, 6) for k, r in by_id.items()} == {
        "A": 9, "B": 11, "C": 3, "D": 5, "E": 1, "F": 7,
    }  # fmt: skip
    safety = {k: None if r.safety is None else round(r.safety / UNIT, 6) for k, r in by_id.items()}
    assert safety == {"A": None, "B": None, "C": 6, "D": 10, "E": None, "F": 2}
    # 안심 값이 있는 C·D·F는 다섯 중요도(분모 130), 없는 A·B·E는 네 중요도만 합 100으로(분모 40)
    expected = {
        "A": (10 * 1 + 30 * 9) / 40, "B": (10 * 3 + 30 * 11) / 40, "E": (10 * 9 + 30 * 1) / 40,
        "C": (10 * 5 + 30 * 3 + 90 * 6) / 130, "D": (10 * 7 + 30 * 5 + 90 * 10) / 130,
        "F": (10 * 11 + 30 * 7 + 90 * 2) / 130,
    }  # fmt: skip
    for k, v in expected.items():
        assert by_id[k].score == pytest.approx(v * UNIT)
    assert ids(ranked, ident) == ["B", "D", "A", "C", "F", "E"]


@RUNNERS
def test_example_raising_cost_weight_reorders_and_lowers_top5_cost_mean(run):
    low, _, ident = run(EXAMPLE, example_weights(10))
    high, state, _ = run(EXAMPLE, example_weights(25))

    assert state == "partial"
    assert ids(low, ident) == ["B", "D", "A", "C", "F", "E"]
    assert ids(high, ident) == ["D", "B", "A", "C", "E", "F"]
    mean = lambda ranked: sum(r.breakdown["cost"] for r in ranked[:5]) / 5  # noqa: E731
    assert mean(low) == pytest.approx(45.0)
    assert mean(high) == pytest.approx(41.6667, abs=1e-4)
    # 안심 값이 없는 A·B·E는 분모가 달라 단조성이 깨진다(plan이 보장하지 않는다고 적은 경우)
    expected = {
        "A": (25 * 1 + 30 * 9) / 55, "B": (25 * 3 + 30 * 11) / 55, "E": (25 * 9 + 30 * 1) / 55,
        "C": (25 * 5 + 30 * 3 + 90 * 6) / 145, "D": (25 * 7 + 30 * 5 + 90 * 10) / 145,
        "F": (25 * 11 + 30 * 7 + 90 * 2) / 145,
    }  # fmt: skip
    assert {ident(r): r.score for r in high} == pytest.approx(
        {k: v * UNIT for k, v in expected.items()}
    )


# ── 상태·점수 규칙: 전원 있음 / 일부 NULL / 전원 NULL × (네 중요도 합 > 0 / 안심만) ──────

BASE = [Row("a", 1, 30), Row("b", 2, 20), Row("c", 3, 10), Row("d", 4, 40)]
PRESENT = [30.0, 0.0, 80.0, 55.0]  # 0점도 유효한 값이다
SAFETY_PATTERNS = {
    "all": PRESENT,
    "partial": [30.0, None, 80.0, None],
    "none": [None, None, None, None],
}
MIXED = {"cost": 40, "commute": 35, "station": 0, "amenity": 0, "safety": 40}
ONLY = {**ZERO, "safety": 100}


def with_safety(pattern):
    return [
        Row(r.id, r.level, r.minutes, s)
        for r, s in zip(BASE, SAFETY_PATTERNS[pattern], strict=True)
    ]


def four_score(r, w):
    used = {f: UNKNOWN_PERCENTILE if r.breakdown[f] is None else r.breakdown[f] for f in FACTORS}
    return sum(w[f] * used[f] for f in FACTORS) / sum(w[f] for f in FACTORS)


def five_score(r, w, safety_weight):
    four = sum(w[f] * r.breakdown[f] for f in ("cost", "commute"))  # 다른 항목은 가중치 0
    return (four + safety_weight * r.safety) / (sum(w[f] for f in FACTORS) + safety_weight)


@RUNNERS
@pytest.mark.parametrize(
    ("pattern", "state"), [("all", "applied"), ("partial", "partial"), ("none", "unavailable")]
)
def test_mixed_weights_use_five_weights_only_where_safety_is_known(run, pattern, state):
    ranked, got, ident = run(with_safety(pattern), MIXED)

    assert got == state
    for r in ranked:
        if r.safety is None:  # 그 후보에 한해 네 중요도를 합 100으로 다시 정규화한 것과 같다
            assert r.score == pytest.approx(four_score(r, MIXED))
        else:
            assert r.score == pytest.approx(five_score(r, MIXED, 40))
    assert [r.score for r in ranked] == sorted((r.score for r in ranked), reverse=True)


def old_scores(run, rows, weights):
    """안심 값을 모두 떼고 안심 중요도 0으로 돌린 순위(이 단계 전 동작)의 후보별 점수."""
    bare = [Row(r.id, r.level, r.minutes, None, r.transit, r.amenity) for r in rows]
    ranked, state, ident = run(bare, {**weights, "safety": 0})
    assert state is None
    return {ident(r): r.score for r in ranked}


@RUNNERS
def test_all_null_with_mixed_weights_equals_the_pre_safety_ranking(run):
    ranked, _, ident = run(with_safety("none"), MIXED)

    assert {ident(r): r.score for r in ranked} == old_scores(run, BASE, MIXED)


@RUNNERS
def test_safety_only_all_present_sorts_by_safety_percentile_and_counts_zero(run):
    ranked, state, ident = run(with_safety("all"), ONLY)

    assert state == "applied"
    assert ids(ranked, ident) == ["c", "d", "a", "b"]  # 원점수 80·55·30·0
    assert [r.score for r in ranked] == [r.safety for r in ranked] == [87.5, 62.5, 37.5, 12.5]


@RUNNERS
@pytest.mark.parametrize(
    ("pattern", "state"),
    [("partial", "fallback_partial"), ("none", "fallback_unavailable")],
)
def test_safety_only_with_missing_values_uses_default_weights_for_everyone(run, pattern, state):
    ranked, got, ident = run(with_safety(pattern), ONLY)

    assert got == state
    for r in ranked:  # 값이 있는 후보도 안심을 쓰지 않고 한 목록을 기본 중요도로 센다
        assert r.score == pytest.approx(four_score(r, DEFAULT_WEIGHTS))
    expected = {"partial": [25.0, None, 75.0, None], "none": [None] * 4}[pattern]
    assert [
        r.safety for r in sorted(ranked, key=lambda r: ident(r))
    ] == expected  # 계산된 백분위·NULL


@RUNNERS
def test_zero_weight_keeps_old_scores_bit_for_bit_even_when_values_exist(run):
    rows = with_safety("all")
    ranked, state, ident = run(rows, {**MIXED, "safety": 0})

    assert state is None
    assert {ident(r): r.score for r in ranked} == old_scores(run, rows, MIXED)  # 정확히 같다
    assert all(r.safety is not None for r in ranked)  # 계산한 백분위는 그대로 보여 준다


@RUNNERS
def test_ties_break_by_code_after_total_score(run):
    rows = [Row(i, 3, 10, 50.0) for i in ("c", "a", "b")]

    ranked, _, ident = run(rows, MIXED)

    assert ids(ranked, ident) == ["a", "b", "c"]


# 수학적으로 같은 총점이 요인 조합에 따라 float 오차로 갈리면 코드 순 동률 규칙이 깨진다(Codex).
# 백분위 100×[1/6,3/6,5/6]: 주거비 A<B<C, 안심 A>C>B → A=B=350/9(float로는 1ulp 차), C가 더 높다.
TIE_FP = [Row("A", 1, 10, 90.0), Row("B", 2, 10, 10.0), Row("C", 3, 10, 50.0)]
# 주거비 오름차순·안심 내림차순이라 두 백분위 합이 늘 100 → 50:50이면 여섯 후보 모두 정확히 50.
TIE_ALL = [Row(c, i + 1, 10, 60.0 - 10 * i) for i, c in enumerate("ABCDEF")]


def _straddle_rows():
    """96곳. 백분위 분자(중간 순위 2i+1): P는 주거비 1·통근 95, Q는 주거비 183·통근 21."""
    cost_idx = {"P": 0, "Q": 91}
    commute_idx = {"P": 47, "Q": 10}
    others = [f"a{i:02d}" for i in range(94)]
    free_cost = [i for i in range(96) if i not in cost_idx.values()]
    free_commute = [i for i in range(96) if i not in commute_idx.values()]
    for c, ci, mi in zip(others, free_cost, free_commute, strict=True):
        cost_idx[c], commute_idx[c] = ci, mi
    # 37·1+91·95 = 37·183+91·21 = 8682라 점수는 정확히 같지만 float은 반올림 격자 양쪽에 걸친다.
    return [Row(c, cost_idx[c] / 20, 200 - commute_idx[c]) for c in cost_idx]


STRADDLE = {**ZERO, "cost": 37, "commute": 91}


@RUNNERS
@pytest.mark.parametrize(
    ("rows", "weights", "expected"),
    [
        (TIE_FP, {**ZERO, "cost": 2, "safety": 1}, ["C", "A", "B"]),
        (TIE_ALL, {**ZERO, "cost": 50, "safety": 50}, list("ABCDEF")),
    ],
    ids=["float-error", "all-equal"],
)
def test_float_error_does_not_skip_code_tiebreak(run, rows, weights, expected):
    ranked, _, ident = run(rows, weights)

    assert ids(ranked, ident) == expected


@RUNNERS
def test_equal_scores_straddling_a_rounding_half_point_still_tie_by_code(run):
    ranked, _, ident = run(_straddle_rows(), STRADDLE)

    order = ids(ranked, ident)
    assert order.index("P") == order.index("Q") - 1  # 점수가 같고 P가 코드가 앞선다


D1, D2 = "1162059500", "1162058500"


@pytest.mark.parametrize(
    ("second_value", "expected"),
    [
        # 같은 건물·같은 값은 한 번만 센다: 풀 [20, 50, 80]
        (50.0, {("y", D1): 100 / 6, ("x", D1): 50.0, ("x", D2): 50.0, ("z", D1): 500 / 6}),
        # 공유 법정동 건물에 동별로 다른 값이 붙으면 각각 센다: 풀 [20, 50, 70, 80]
        (70.0, {("y", D1): 12.5, ("x", D1): 37.5, ("x", D2): 62.5, ("z", D1): 87.5}),
    ],
)
def test_building_safety_percentile_counts_a_shared_building_once_per_value(second_value, expected):
    rows = [  # 건물 x가 두 동에 나온다(shared_beop)
        (Row("x", 1, 10, 50.0), D1),
        (Row("x", 1, 10, second_value), D2),
        (Row("y", 1, 10, 20.0), D1),
        (Row("z", 1, 10, 80.0), D1),
    ]

    ranked = rank_buildings([_building(r, adm) for r, adm in rows], ZERO, None, 100)

    got = {(r.candidate.row.key, r.candidate.row.adm_cd10): r.safety for r in ranked}
    assert got == pytest.approx(expected)


@RUNNERS
def test_no_candidates_gives_no_state_and_no_results(run):
    ranked, state, _ = run([], MIXED)

    assert ranked == [] and state is None


# ── 다섯 항목 단조성(안심 값이 모두 있는 고정 후보 집합) ─────────────


def _random_rows(rng):
    return [
        Row(
            f"{i:02d}",
            rng.choice([1, 3, rng.uniform(0, 10)]),
            rng.choice([20.0, rng.uniform(5, 60)]),
            rng.choice([0.0, 50.0, rng.uniform(0, 100)]),
            rng.choice([None, 50.0, rng.uniform(0, 100)]),
            rng.choice([None, 50.0, rng.uniform(0, 100)]),
        )
        for i in range(rng.randint(1, 30))
    ]


def _top5_mean(run, rows, weights, factor):
    ranked, state, _ = run(rows, weights)
    assert state == "applied"
    top = ranked[:5]
    used = [r.safety if factor == "safety" else r.breakdown[factor] for r in top]
    return sum(UNKNOWN_PERCENTILE if v is None else v for v in used) / len(used)


@RUNNERS
@pytest.mark.parametrize("factor", [*FACTORS, "safety"])
def test_property_raising_one_of_five_weights_never_lowers_its_top5_mean(run, factor):
    rng = random.Random(f"s10b-{factor}")  # noqa: S311 - 재현 가능한 속성 테스트 입력
    for _ in range(600):
        rows = _random_rows(rng)
        weights = {f: rng.randint(0, 100) for f in (*FACTORS, "safety")}
        weights["safety"] = max(weights["safety"], 1)
        before = _top5_mean(run, rows, weights, factor)
        raised = {**weights, factor: min(100, weights[factor] + rng.randint(1, 60))}
        assert _top5_mean(run, rows, raised, factor) >= before - 1e-9
