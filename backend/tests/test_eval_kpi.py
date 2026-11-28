"""S8a KPI 계산·지배 비율·부트스트랩·기준선(손계산 사례)과 사전 등록 값 점검."""

import statistics

import pytest

from sari.commute.calc import CommuteResult
from sari.eval import protocol
from sari.eval.baselines import (
    AUX_BASELINES,
    BASELINES,
    COMMUTE_PROXY_KMH,
    cheapest_near_gu,
    cheapest_on_line,
    cheapest_within_commute_radius,
    commute_sorted,
    in_budget,
    nearest_in_budget,
    rent_sorted,
)
from sari.eval.fare import FareConfig
from sari.eval.kpi import (
    Outcome,
    PersonaResult,
    bootstrap_ci,
    conditions_met,
    dominates,
    monthly_cost,
    outcome,
    summarize,
)
from sari.eval.personas import Persona
from sari.eval.protocol import Settings
from sari.recommend import MIN_BUDGET_SHARE, AreaFacts, RentFacts

P = Persona("tuning-000", "GN", "강남", 37.4979, 127.0276, 1000, 60, 40, "le33")
FARE = FareConfig(1000, 10.0, ((50.0, 5.0, 100), (None, 8.0, 100)))
S = Settings(
    rate_pct={"le33": 6.0, "33to60": 5.0, "gt60": 4.0},
    rate_month="2026-07",
    legal_cap_pct=4.5,
    max_commute_choices=(40,),
    kpi1_margin_man=5.0,
    fare=FARE,
    n_boot=500,
)
ALL = (True, True, True, True)


def _rent(rent=50.0, deposit=1000.0, fallback="dong"):
    return RentFacts(100, 0.5, rent, deposit, None, fallback)


def _commute(minutes=30.0, station="SNU", mode="subway"):
    return CommuteResult(minutes, 0, station, 5.0, False, mode)


# ── KPI 1·2·조건 충족률 ────────────────────────────────────────────────


def test_monthly_cost_is_rent_plus_converted_deposit_plus_22_round_trips():
    # 50 + 1000 × 6% / 12 + 1,550원 × 2 × 22일 = 50 + 5 + 6.82(만원)
    assert monthly_cost(_rent(50, 1000), 6.0, 1550) == pytest.approx(61.82)


@pytest.mark.parametrize(
    ("rent", "commute", "expected"),
    [
        (_rent(60, 1000), _commute(40), ALL),  # 경계값은 충족
        (_rent(60, 1001), _commute(40), (False, True, True, True)),
        (_rent(61, 1000), _commute(40), (True, False, True, True)),
        (_rent(60, 1000), _commute(40.5), (True, True, False, True)),
        (_rent(60, 1000, fallback="gu"), _commute(40), (True, True, True, False)),
    ],
)
def test_conditions_are_judged_on_dong_medians_commute_and_dong_level_supply(
    rent, commute, expected
):
    assert conditions_met(rent, commute, P) == expected


def test_outcome_adds_the_shortest_km_fare_for_subway_commutes():
    # SNU에서 목적지 역까지 12km → 1,000 + 100(5km까지마다) = 1,100원, 월 1,100 × 44 = 4.84만원
    o = outcome("A", P, _rent(50, 1000), _commute(30, "SNU"), {"SNU": 12.0}, S)

    assert (o.adm_cd10, o.fare_km, o.fare_won, o.minutes) == ("A", 12.0, 1100, 30.0)
    assert o.cost == pytest.approx(50 + 5 + 4.84)
    assert o.cost_cap == pytest.approx(50 + 1000 * 4.5 / 1200 + 4.84)
    assert o.met == ALL and o.conditions == 1.0


def test_walk_only_commute_pays_no_fare():
    o = outcome("A", P, _rent(50, 1000), _commute(12, "SNU", "walk_only"), {}, S)

    assert (o.fare_km, o.fare_won) == (0.0, 0)
    assert o.cost == pytest.approx(55.0)


def test_unreachable_boarding_station_fails_loudly():
    with pytest.raises(ValueError, match="운임 거리"):
        outcome("A", P, _rent(), _commute(30, "ZZ"), {"SNU": 1.0}, S)


# ── 지배 비율: 빈 추천은 실패 ───────────────────────────────


def _o(cost, minutes, met=ALL, cap=None):
    return Outcome("X", cost, cost if cap is None else cap, minutes, met, 0.0, 0)


def test_dominance_rules_including_empty_picks():
    assert dominates(None, _o(50, 30)) is False  # 엔진이 비면 실패
    assert dominates(None, None) is False
    assert dominates(_o(50, 30), None) is True  # 기준선이 비면 엔진이 지지 않는다
    assert dominates(_o(50, 30), _o(50, 30)) is True  # 같으면 나쁘지 않다
    assert dominates(_o(49, 31), _o(50, 30)) is False  # 하나라도 나쁘면 아니다
    assert dominates(_o(50, 30, (False, True, True, True)), _o(50, 30)) is False
    # KPI 3 헤드라인은 통근 조건을 빼고 센다(통근 조건은 엔진 자신의 필터라 엔진이 늘 맞춘다).
    # 통근은 KPI 2가 따로 비교한다.
    assert dominates(_o(50, 30, (True, True, False, True)), _o(50, 30)) is True


def test_dominance_uses_the_sensitivity_cost_when_asked():
    engine, baseline = _o(51, 30, cap=49), _o(50, 30, cap=50)

    assert dominates(engine, baseline) is False
    assert dominates(engine, baseline, cap=True) is True


# ── 부트스트랩 95% 신뢰구간 ─────────────────────────────────


def test_bootstrap_ci_of_two_points_spans_both():
    # 재표본 평균은 0(1/4)·0.5(1/2)·1(1/4)이라 2.5%·97.5% 분위수는 0과 1이다.
    assert bootstrap_ci([0.0, 1.0], n_boot=2000, seed=1) == (0.0, 1.0)


def test_bootstrap_ci_of_a_constant_is_that_constant():
    assert bootstrap_ci([3.0, 3.0, 3.0], n_boot=100, seed=1) == (3.0, 3.0)


def test_bootstrap_ci_is_reproducible_and_brackets_the_mean():
    values = [float(v) for v in (1, 4, 2, 8, 5, 7, 3, 6)]

    lo, hi = bootstrap_ci(values, n_boot=1000, seed=7)

    assert (lo, hi) == bootstrap_ci(values, n_boot=1000, seed=7)
    assert lo < sum(values) / len(values) < hi


def test_bootstrap_ci_without_values_is_none_and_tiny_resample_counts_are_rejected():
    assert bootstrap_ci([], n_boot=100, seed=1) is None
    with pytest.raises(ValueError, match="n_boot"):
        bootstrap_ci([1.0], n_boot=1, seed=1)


# ── 요약: 손계산 4명 ────────────────────────────────────────


def _results():
    r = [
        {"engine": _o(50, 30), "B1": _o(55, 35), "B2": _o(52, 40, (True, True, False, True)),
         "B3": _o(60, 30), "B4": _o(50, 30), "B5": _o(45, 50), "B6": _o(55, 15)},
        {"engine": _o(60, 20), "B1": _o(55, 35), "B2": _o(70, 40), "B3": None, "B4": None,
         "B5": _o(45, 50), "B6": None},
        {"engine": None, "B1": _o(55, 35), "B2": _o(52, 40), "B3": _o(60, 30), "B4": _o(50, 30),
         "B5": _o(45, 50), "B6": _o(55, 15)},
        {"engine": _o(50, 30), "B1": None, "B2": _o(50, 30), "B3": _o(49, 30), "B4": _o(50, 30),
         "B5": None, "B6": _o(55, 15)},
    ]  # fmt: skip
    return [PersonaResult(P, arms) for arms in r]


def test_summary_counts_empty_engine_picks_as_failures_in_the_denominator():
    summary = summarize(_results(), S)
    rone = summary["rone"]

    assert summary["n_personas"] == 4
    assert summary["engine_empty"] == 1
    # 기준선이 빈 수는 판정 옆에 둔다(기준선이 비면 엔진이 지지 않은 것으로 세기 때문).
    assert summary["decisions"]["baseline_empty"] == {"B1": 1, "B2": 0, "B3": 1, "B4": 1}
    dominance = {b: rone[b]["dominance"] for b in ("B1", "B2", "B3", "B4", "all")}
    assert {b: (d["n"], d["mean"]) for b, d in dominance.items()} == {
        "B1": (4, 0.5),
        "B2": (4, 0.75),
        "B3": (4, 0.5),
        "B4": (4, 0.75),
        "all": (4, 0.25),
    }


def test_sensitivity_drops_personas_whose_baseline_is_empty():
    # 기준선이 빈 페르소나를 빼면 "엔진이 지지 않음"(1)·조건 충족률 차이(+1)가 평균에서 빠진다.
    nonempty = summarize(_results(), S)["baseline_nonempty"]

    b1 = nonempty["B1"]  # 4번째 페르소나(B1 빈 결과)를 뺀다: 지배 1, 0, 0 · 조건 충족률 0, 0, -1
    assert (b1["dominance"]["n"], b1["dominance"]["mean"]) == (3, pytest.approx(1 / 3))
    assert (b1["cond_rate"]["n"], b1["cond_rate"]["mean"]) == (3, pytest.approx(-1 / 3))
    assert nonempty["B2"]["dominance"]["n"] == 4


def test_summary_differences_use_pairs_with_both_picks_except_the_condition_rate():
    rone = summarize(_results(), S)["rone"]

    assert (rone["B1"]["kpi1"]["n"], rone["B1"]["kpi1"]["mean"]) == (2, 0.0)  # -5, +5
    assert (rone["B1"]["kpi2"]["n"], rone["B1"]["kpi2"]["mean"]) == (2, -10.0)  # -5, -15
    assert (rone["B1"]["cond_rate"]["n"], rone["B1"]["cond_rate"]["mean"]) == (4, 0.0)  # 0,0,-1,+1
    # 조건 충족률 헤드라인은 통근 조건을 뺀 3개. 첫 페르소나의 B2는 통근만 못 맞춰 차이는 0이다.
    assert rone["B2"]["cond_rate"]["mean"] == pytest.approx((0 + 0 - 1 + 0) / 4)
    assert rone["B2"]["cond_rate_with_commute"]["mean"] == pytest.approx((0.25 + 0 - 1 + 0) / 4)
    cheapest = rone["cheapest"]["kpi1"]  # 0(B4 50), +5(55), +1(49)
    assert (cheapest["n"], cheapest["mean"]) == (3, pytest.approx(2.0))
    lo, hi = cheapest["ci"]
    assert lo <= cheapest["mean"] <= hi


def test_decisions_follow_the_preregistered_rules():
    summary = summarize(_results(), S)
    rone, decisions = summary["rone"], summary["decisions"]

    assert decisions["kpi1_within_margin"] == (rone["cheapest"]["kpi1"]["ci"][1] <= 5.0)
    for b in ("B1", "B2", "B3", "B4"):
        assert decisions["kpi2_improved"][b] == (rone[b]["kpi2"]["ci"][1] < 0)
        assert decisions["cond_rate_improved"][b] == (rone[b]["cond_rate"]["ci"][0] > 0)
    # KPI 1·2 판정은 추천이 나온 페르소나만 보므로 빈 추천 비율을 판정 옆에 함께 싣는다.
    assert decisions["engine_empty_share"] == 0.25
    assert summary["settings"]["weights"] == protocol.ENGINE_WEIGHTS
    # 계획서 2.2가 조정하라고 한 엔진 값을 결과물에서 감사할 수 있게 남긴다.
    assert summary["settings"]["min_budget_share"] == MIN_BUDGET_SHARE
    assert summary["settings"]["commute_proxy_kmh"] == COMMUTE_PROXY_KMH


def test_no_pairs_gives_no_ci_and_no_decision():
    only_empty = [PersonaResult(P, dict.fromkeys(("engine", *BASELINES, *AUX_BASELINES)))]

    summary = summarize(only_empty, S)

    assert summary["rone"]["B1"]["kpi1"] == {"n": 0, "mean": None, "ci": None}
    assert summary["rone"]["B1"]["dominance"]["mean"] == 0.0
    assert summary["decisions"]["kpi1_within_margin"] is None


def test_summary_needs_at_least_one_persona():
    with pytest.raises(ValueError, match="페르소나"):
        summarize([], S)


# ── 보조 기준선 ⑤⑥과 상위 5 보조표(판정 없음, #56 6a) ────────────


def test_auxiliary_baselines_do_not_change_the_headline():
    # 헤드라인(계획서 2.3~2.6)은 기준선 ①~④만 본다. ⑤⑥이 무엇을 고르든 헤드라인 값은 같다.
    base = summarize(_results(), S)
    moved = [PersonaResult(r.persona, {**r.arms, "B5": _o(1, 1), "B6": None}) for r in _results()]
    other = summarize(moved, S)

    assert BASELINES == ("B1", "B2", "B3", "B4") and AUX_BASELINES == ("B5", "B6")
    for key in ("rone", "legal_cap", "baseline_nonempty", "decisions"):
        assert other[key] == base[key]
    assert set(base["rone"]) == {*BASELINES, "all", "cheapest"}
    assert set(base["decisions"]["baseline_empty"]) == set(BASELINES)


def test_auxiliary_baselines_are_summarized_without_a_decision():
    aux = summarize(_results(), S)["aux_baselines"]

    assert set(aux) == {"B5", "B6"}
    b5, b6 = aux["B5"], aux["B6"]
    # ⑤: 엔진 50·60 vs 45 → 차이 +5, +15. 지배는 ⑤가 빈 4번째 페르소나만 1.
    assert (b5["kpi1"]["n"], b5["kpi1"]["mean"]) == (2, 10.0)
    assert (b5["dominance"]["n"], b5["dominance"]["mean"]) == (4, 0.25)
    assert b5["empty"] == 1
    # ⑥: 엔진 30·30분 vs 15분 → +15, +15. 지배는 ⑥이 빈 2번째 페르소나만 1.
    assert (b6["kpi2"]["n"], b6["kpi2"]["mean"]) == (2, 15.0)
    assert (b6["dominance"]["mean"], b6["empty"]) == (0.25, 1)
    assert set(b5) == {
        "dominance", "kpi1", "kpi2", "cond_rate", "cond_rate_with_commute", "empty",
    }  # fmt: skip


def test_top5_table_averages_each_list_per_persona_then_across_personas():
    arms = _results()[0].arms
    r1 = PersonaResult(
        P,
        arms,
        top={
            "engine": (_o(50, 30), _o(60, 20)),
            "rent": tuple(_o(40 + i, 50) for i in range(5)),
            "commute": (),
        },
    )
    r2 = PersonaResult(
        P, arms, top={"engine": (_o(70, 10),), "rent": (_o(40, 60),), "commute": (_o(80, 10),)}
    )

    top = summarize([r1, r2], S)["top5"]

    assert set(top) == {"engine", "rent", "commute"}
    # 페르소나마다 목록 평균(엔진 55·70, 25·10분)을 낸 뒤 페르소나 평균
    assert (top["engine"]["kpi1"]["mean"], top["engine"]["kpi2"]["mean"]) == (62.5, 17.5)
    assert (top["rent"]["kpi1"]["mean"], top["rent"]["kpi2"]["mean"]) == (41.0, 55.0)
    assert (top["commute"]["kpi1"]["n"], top["commute"]["kpi1"]["mean"]) == (1, 80.0)
    # 5개보다 짧은 목록과 빈 목록 수를 함께 싣는다
    assert (top["engine"]["short"], top["engine"]["empty"]) == (2, 0)
    assert (top["rent"]["short"], top["commute"]["empty"]) == (1, 1)


def test_results_without_top_lists_give_an_empty_top5_table():
    top = summarize(_results(), S)["top5"]

    assert top["engine"]["kpi1"] == {"n": 0, "mean": None, "ci": None}
    assert top["engine"]["empty"] == 4


# ── 기준선: 사람이 쓰는 정보만 ──────────────────────────────


def _facts(code, rent=50.0, deposit=1000.0, priced=True):
    return AreaFacts(code, code, _rent(rent, deposit) if priced else None, 50.0, 50.0, {})


def test_in_budget_uses_both_medians_inclusively():
    assert in_budget(_rent(60, 1000), P) is True
    assert in_budget(_rent(60.5, 1000), P) is False
    assert in_budget(_rent(50, 1000.5), P) is False
    assert in_budget(None, P) is False


def test_b1_picks_the_straight_line_nearest_dong_in_budget():
    facts = {
        "near_pricey": _facts("near_pricey", rent=70),
        "near": _facts("near"),
        "far": _facts("far", rent=30),
        "unpriced": _facts("unpriced", priced=False),
    }
    points = {
        "near_pricey": (37.4980, 127.0277),
        "near": (37.5000, 127.0300),
        "far": (37.5500, 127.0300),
        "unpriced": (37.4979, 127.0276),
    }

    assert nearest_in_budget(P, facts, points) == "near"
    assert nearest_in_budget(P, {"near_pricey": facts["near_pricey"]}, points) is None


def test_b1_breaks_distance_ties_by_rent_then_deposit_then_code():
    same = (37.5000, 127.0300)
    facts = {
        "a_pricey": _facts("a_pricey", rent=55),
        "b_cheap_deposit_high": _facts("b_cheap_deposit_high", rent=50, deposit=900),
        "c_cheap": _facts("c_cheap", rent=50, deposit=800),
    }

    assert nearest_in_budget(P, facts, dict.fromkeys(facts, same)) == "c_cheap"


def test_b2_picks_the_lowest_median_rent_in_the_destination_and_adjacent_gus():
    facts = {
        "1168000001": _facts("1168000001", rent=70),  # 예산 밖이어도 후보다
        "1168000002": _facts("1168000002", rent=65, deposit=3000),
        "1168000003": _facts("1168000003", rent=65, deposit=2000),  # 같은 월세면 보증금이 낮은 쪽
        "1168000004": _facts("1168000004", priced=False),
        "1165000001": _facts("1165000001", rent=40),  # 인접 구 밖
    }

    assert cheapest_near_gu(facts, {"11680"}) == "1168000003"
    assert cheapest_near_gu(facts, {"11710"}) is None


def test_b3_picks_the_cheapest_dong_in_budget_with_a_station_on_the_line():
    facts = {
        "on_line": _facts("on_line", rent=55),
        "on_line_pricey_deposit": _facts("on_line_pricey_deposit", rent=45, deposit=2000),
        "off_line": _facts("off_line", rent=30),
    }

    assert cheapest_on_line(P, facts, {"on_line", "on_line_pricey_deposit", "gone"}) == "on_line"
    assert cheapest_on_line(P, facts, set()) is None


def test_b4_picks_the_cheapest_dong_in_budget_within_the_straight_line_commute_radius():
    # P는 최대 40분 → 직선 반경 40 × 15 / 60 = 10km. 엔진의 통근 모델은 쓰지 않는다.
    assert COMMUTE_PROXY_KMH == 15
    facts = {
        "near": _facts("near", rent=55),
        "inside_cheap": _facts("inside_cheap", rent=40),
        "inside_pricey": _facts("inside_pricey", rent=70),  # 예산 밖
        "outside_cheap": _facts("outside_cheap", rent=20),
    }
    points = {
        "near": (37.4990, 127.0280),
        "inside_cheap": (37.5700, 127.0276),  # 북쪽 약 8.0km
        "inside_pricey": (37.4979, 127.0300),
        "outside_cheap": (37.5979, 127.0276),  # 북쪽 약 11.1km
    }

    assert cheapest_within_commute_radius(P, facts, points) == "inside_cheap"
    assert (
        cheapest_within_commute_radius(P, {"outside_cheap": facts["outside_cheap"]}, points) is None
    )


def test_b5_b6_order_in_budget_dongs_with_a_commute_by_rent_or_by_commute():
    # ⑤⑥은 PRD 11장의 "월세가 낮은 순"·"통근시간이 짧은 순". 예산 안(중앙값)이고 통근 값이 있는
    # 동만 본다. 최대 통근은 보지 않는다(55분 > P의 40분인 동도 들어간다).
    facts = {
        "cheap_far": _facts("cheap_far", rent=40),
        "mid_near": _facts("mid_near", rent=50),
        "tie": _facts("tie", rent=50, deposit=900),
        "pricey": _facts("pricey", rent=70),  # 예산 밖
        "no_commute": _facts("no_commute", rent=30),
        "unpriced": _facts("unpriced", priced=False),
    }
    minutes = {"cheap_far": 55.0, "mid_near": 12.0, "tie": 12.0, "pricey": 5.0, "unpriced": 1.0}

    assert rent_sorted(P, facts, minutes) == ["cheap_far", "tie", "mid_near"]
    # 통근이 같으면 월세 → 보증금 → 코드 순
    assert commute_sorted(P, facts, minutes) == ["tie", "mid_near", "cheap_far"]
    assert rent_sorted(P, facts, {}) == [] and commute_sorted(P, facts, {}) == []


def test_b6_breaks_commute_ties_by_rent_then_deposit_then_code():
    # 통근이 같은 동들: 월세가 낮은 쪽이 먼저(보증금·코드가 더 앞서도). 월세도 같으면 보증금,
    # 그것도 같으면 코드. 맨 앞(⑥ = 1위)이 이 순서의 첫 동이다.
    facts = {
        "z_cheap_rent": _facts("z_cheap_rent", rent=40, deposit=1000),
        "b_dear_deposit": _facts("b_dear_deposit", rent=50, deposit=1000),
        "c_low_deposit": _facts("c_low_deposit", rent=50, deposit=500),
        "a_same_as_b": _facts("a_same_as_b", rent=50, deposit=1000),
    }
    minutes = dict.fromkeys(facts, 20.0)

    ranked = commute_sorted(P, facts, minutes)

    assert ranked == ["z_cheap_rent", "c_low_deposit", "a_same_as_b", "b_dear_deposit"]
    assert ranked[0] == "z_cheap_rent"


# ── 사전 등록 값 ─────────────────────────────────────────────


def test_participant_task_values_are_preregistered():
    # #56 결정 1·3·5행과 PRD 8장 K1·K2 목표, PRD 11장 상위 5
    assert protocol.TASK_LIMIT_MIN == 15.0
    assert (protocol.N_CANDIDATES, protocol.MIN_VALID_DONGS, protocol.TOP_N) == (3, 5, 5)
    assert (protocol.K1_TARGET, protocol.K2_TARGET) == (0.5, 0.9)
    # 과제 조건은 계획서 3.1. 목적지 역은 아직 팀이 정하지 않았다(7장 TODO)
    assert protocol.TASKS == {
        "T1": protocol.Task(None, 1000, 60, 40, "le33"),
        "T2": protocol.Task(None, 3000, 80, 45, "33to60"),
    }


def test_bootstrap_ci_can_resample_the_median():
    # {0, 0, 10}의 재표본 중앙값은 0(20/27) 또는 10(7/27)이다.
    ci = bootstrap_ci([0.0, 0.0, 10.0], n_boot=2000, seed=1, statistic=statistics.median)

    assert ci == (0.0, 10.0)


def test_settings_refuse_to_run_while_placeholders_are_empty(monkeypatch):
    monkeypatch.setattr(protocol, "RONE_RATE_PCT", None)
    monkeypatch.setattr(protocol, "KPI1_MARGIN_MAN", None)

    with pytest.raises(ValueError, match="RONE_RATE_PCT.*KPI1_MARGIN_MAN"):
        protocol.settings()


def _fill(monkeypatch, **overrides):
    values = {
        "RONE_RATE_PCT": {"le33": 6.0, "33to60": 5.0, "gt60": 4.0},
        "RONE_RATE_MONTH": "2026-07",
        "BOK_BASE_RATE_PCT": 2.5,
        "MAX_COMMUTE_CHOICES": (40, 50),
        "HELDOUT_SEED_SHA256": "0" * 64,
        "KPI1_MARGIN_MAN": 5.0,
        **overrides,
    }
    for name, value in values.items():
        monkeypatch.setattr(protocol, name, value)


def test_settings_take_the_legal_cap_as_bok_base_rate_plus_2pp(monkeypatch):
    _fill(monkeypatch)

    s = protocol.settings()

    assert s.legal_cap_pct == 4.5
    assert (s.weights, s.fare, s.n_personas) == (
        protocol.ENGINE_WEIGHTS,
        protocol.FARE,
        protocol.N_PERSONAS,
    )


@pytest.mark.parametrize("digest", ["0" * 63, "A" * 64, " " + "0" * 64])
def test_settings_need_a_lowercase_hex_sha256_commitment(monkeypatch, digest):
    # 대문자·공백이 섞이면 조정용 거부 비교가 조용히 꺼진다.
    _fill(monkeypatch, HELDOUT_SEED_SHA256=digest)

    with pytest.raises(ValueError, match="sha256"):
        protocol.settings()


def test_settings_need_a_rate_for_every_area_band(monkeypatch):
    _fill(monkeypatch, RONE_RATE_PCT={"le33": 6.0})

    with pytest.raises(ValueError, match="면적 구간"):
        protocol.settings()


def test_engine_weights_are_one_fixed_vector_for_every_persona():
    assert protocol.ENGINE_WEIGHTS == {"cost": 40, "commute": 35, "station": 15, "amenity": 10}
    assert protocol.COMMUTE_DAYS == 22
