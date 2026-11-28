"""S8b 참가자 분석(계획서 3.3·4장): SUS, K1 탐색 시간, K2 과제 성공률, 만족도, 순서 상쇄,
K5 통근 외부 정답."""

import dataclasses
import json
import random
import statistics

import pytest

from sari.eval import protocol
from sari.eval.kpi import bootstrap_ci
from sari.eval.participant_kpi import analyze, commute_check, sus_score
from sari.eval.participants import Participant, task_of
from sari.eval.synthetic import (
    synthetic_model_minutes,
    synthetic_participants,
    synthetic_validity,
)

ODD_HIGH = (4, 2, 4, 2, 4, 2, 4, 2, 4, 2)
T, F = True, False
CANDS = (("관악구", "청룡동"), ("관악구", "서원동"), ("동작구", "사당1동"))


def _p(pid, order, a, b, sat_a, sat_b, sus, a_self=(T, T, T), b_self=(T, T, T), home=None):
    gu, dong, station, minutes, bus = home or (None, None, None, None, False)
    a_cands = tuple(None if j is None else c for c, j in zip(CANDS, a_self, strict=True))
    return Participant(
        id=pid, order=order, a_minutes=a, b_minutes=b, a_completed=None not in a_self,
        b_completed=True, a_candidates=a_cands, b_candidates=CANDS, a_self=a_self, b_self=b_self,
        a_satisfaction=sat_a, b_satisfaction=sat_b, sus=sus, home_gu=gu, home_dong=dong,
        commute_station=station, commute_minutes=minutes, commute_bus=bus,
        a_apps=2, b_apps=1, b_empty=False, b_relax_path=None, b_recovered=None,
    )  # fmt: skip


# 손계산용 4명(순서 1~4 한 번씩). P01은 기존 방식 과제를 15분 안에 못 끝냈다(2곳만 고름).
PEOPLE = (
    _p("P01", 1, 15, 6, 3, 4, ODD_HIGH, a_self=(T, T, None),
       home=("관악구", "청룡동", "서울대입구", 35.0, False)),
    _p("P02", 2, 12, 3, 2, 5, (3,) * 10, home=("동작구", "사당1동", "강남", 50.0, True)),
    _p("P03", 3, 10, 10, 4, 4, (5, 1) * 5, a_self=(F, F, F),
       home=("종로구", "사직동", "광화문", 20.0, False)),
    _p("P04", 4, 8, 12, 3, 2, (1, 5) * 5),
)  # fmt: skip
MODEL = {"P01": 40.0, "P02": 38.0, "P03": 26.0}
# 판정 스크립트(예산 중앙값·통근 모델)가 정한 후보별 유효 여부. 빈 칸은 None.
VALID = {
    "P01": {"a": (T, F, None), "b": (T, T, T)},
    "P02": {"a": (T, T, T), "b": (T, T, F)},
    "P03": {"a": (F, F, F), "b": (T, T, T)},
    "P04": {"a": (T, T, T), "b": (T, T, T)},
}
VALID_DONGS = {"T1": 7, "T2": 9}


def _analyze(people=PEOPLE, model=MODEL, **kw):
    kw = {
        "validity": VALID,
        "valid_dongs": VALID_DONGS,
        "n_boot": 500,
        "seed": 20261019,
        "satisfaction_min": 3.5,
        "sus_min": 60.0,
    } | kw
    return analyze(people, model, **kw)


# ── SUS(표준 채점) ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("responses", "expected"),
    [
        ((3,) * 10, 50.0),  # (2×5 + 2×5) × 2.5
        ((5, 1) * 5, 100.0),
        ((1, 5) * 5, 0.0),
        (ODD_HIGH, 75.0),  # (3×5 + 3×5) × 2.5
        ((5, 2, 4, 1, 3, 3, 4, 2, 5, 1), 80.0),  # 홀수 4+3+2+3+4=16, 짝수 3+4+2+3+4=16
    ],
)
def test_sus_uses_the_standard_scoring(responses, expected):
    assert sus_score(responses) == expected


def test_sus_needs_ten_answers_between_1_and_5():
    with pytest.raises(ValueError, match="10"):
        sus_score((3,) * 9)
    with pytest.raises(ValueError, match="1~5"):
        sus_score((3,) * 9 + (6,))


# ── K1 탐색 시간(#56 5행: 참가자별 단축률의 중앙값) ─────────────


def test_k1_is_the_median_of_per_participant_reductions():
    k1 = _analyze()["k1"]

    # 1 − 서비스 ÷ 기존: 1 − 6/15 = 0.6, 0.75, 0, −0.5 → 중앙값 (0 + 0.6) / 2
    reduction = k1["reduction"]
    assert (reduction["n"], reduction["median"]) == (4, pytest.approx(0.3))
    # 부트스트랩 95% 구간(부록)은 평균이 아니라 중앙값을 재표본한다
    expected = bootstrap_ci([0.6, 0.75, 0.0, -0.5], 500, 20261019, statistic=statistics.median)
    assert reduction["ci"] == list(expected)
    assert k1["minutes"] == {"a": 11.0, "b": 8.0}  # 도구별 시간 중앙값(미완료는 15분)


def test_completion_rate_is_reported_per_tool():
    completed = _analyze()["k1"]["completed"]

    assert (completed["a"]["mean"], completed["b"]["mean"]) == (0.75, 1.0)


def test_k1_is_met_when_the_median_reduction_reaches_50_percent():
    assert _analyze()["decisions"]["k1_met"] is False  # 0.3 < 0.5
    half = tuple(dataclasses.replace(p, a_minutes=10.0, b_minutes=5.0) for p in PEOPLE)
    assert _analyze(half)["decisions"]["k1_met"] is True  # 경계값 0.5는 충족


@pytest.mark.parametrize(("service", "met"), [(5.01, False), (5.0, True)])
def test_k1_median_reduction_of_0_499_misses_and_0_5_meets_the_target(service, met):
    # 모든 참가자의 단축률이 같으면 중앙값도 그 값: 1 − 5.01 ÷ 10 = 0.499, 1 − 5 ÷ 10 = 0.5
    people = tuple(dataclasses.replace(p, a_minutes=10.0, b_minutes=service) for p in PEOPLE)

    k1 = _analyze(people)

    assert k1["k1"]["reduction"]["median"] == pytest.approx(1 - service / 10)
    assert k1["decisions"]["k1_met"] is met


# ── K3 사용한 앱 수·K9 빈 결과 회복률(#57 council 결정) ───────


def _with(people, **fields):
    """참가자마다 필드를 바꾼다. 값이 시퀀스면 참가자 순서대로 하나씩."""
    return tuple(
        dataclasses.replace(p, **{k: v[i] if isinstance(v, list) else v for k, v in fields.items()})
        for i, p in enumerate(people)
    )


def test_k3_reports_both_medians_and_the_share_of_service_tasks_with_one_app():
    people = _with(PEOPLE, a_apps=[2, 3, 4, 2], b_apps=[1, 1, 2, 1])

    k3 = _analyze(people)["k3"]

    assert (k3["n"], k3["a_median"], k3["b_median"]) == (4, 2.5, 1.0)
    assert k3["b_one_share"] == 0.75


@pytest.mark.parametrize(
    ("b_apps", "met"),
    [([1, 1, 1, 1], True), ([1, 1, 2, 2], False), ([1, 2, 2, 3], False), ([1, 1, 1, 9], True)],
)
def test_k3_is_met_when_the_median_service_apps_is_at_most_one(b_apps, met):
    # 중앙값 판정: [1,1,2,2]의 중앙값은 1.5라 미충족, 극단값 하나는 중앙값을 못 움직인다
    assert _analyze(_with(PEOPLE, b_apps=b_apps))["decisions"]["k3_met"] is met


def _empty(people, paths, recovered):
    """참가자 앞쪽부터 빈 결과를 겪게 한다(paths·recovered는 같은 길이)."""
    n = len(paths)
    rest = len(people) - n
    return _with(
        people,
        b_empty=[True] * n + [False] * rest,
        b_relax_path=[*paths, *[None] * rest],
        b_recovered=[*recovered, *[None] * rest],
    )


def test_k9_counts_only_tasks_with_an_empty_result_and_splits_chip_from_manual():
    people = _empty(PEOPLE, ["chip", "chip", "manual", "manual"], [True, True, True, False])

    k9 = _analyze(people)["k9"]

    assert (k9["n_empty"], k9["n_recovered"], k9["rate"]) == (4, 3, 0.75)
    assert k9["by_path"] == {
        "chip": {"n": 2, "recovered": 2},
        "manual": {"n": 2, "recovered": 1},
        "none": {"n": 0, "recovered": 0},
    }


def test_k9_has_no_denominator_when_no_service_task_hit_an_empty_result():
    a = _analyze()

    assert (a["k9"]["n_empty"], a["k9"]["rate"]) == (0, None)
    assert a["k9"]["by_path"] == {
        "chip": {"n": 0, "recovered": 0},
        "manual": {"n": 0, "recovered": 0},
        "none": {"n": 0, "recovered": 0},
    }
    assert a["decisions"]["k9_met"] is None


def test_k9_gives_no_verdict_under_the_minimum_denominator_but_still_reports_k_of_n():
    people = _with(PEOPLE, b_empty=True, b_relax_path="chip", b_recovered=True)  # n = 4 < 5

    a = _analyze(people)

    assert (a["k9"]["n_empty"], a["k9"]["n_recovered"], a["k9"]["rate"]) == (4, 4, 1.0)
    assert a["decisions"]["k9_met"] is None


@pytest.mark.parametrize(("recovered", "met"), [(4, True), (3, False)])
def test_k9_verdict_is_rate_at_least_80_percent_from_five_empty_results(recovered, met):
    people = tuple(dataclasses.replace(PEOPLE[i % 4], id=f"P{i + 1:02d}") for i in range(5))
    people = _empty(people, ["manual"] * 5, [True] * recovered + [False] * (5 - recovered))

    a = _analyze(people, validity=None, valid_dongs=None)

    assert a["k9"]["rate"] == recovered / 5
    assert a["decisions"]["k9_met"] is met


def test_k9_counts_an_empty_result_without_relaxation_in_the_denominator_as_not_recovered():
    people = tuple(dataclasses.replace(PEOPLE[i % 4], id=f"P{i + 1:02d}") for i in range(5))
    people = _empty(people, ["chip", "chip", "manual", "manual", "none"], [True] * 4 + [False])

    k9 = _analyze(people, validity=None, valid_dongs=None)

    assert (k9["k9"]["n_empty"], k9["k9"]["n_recovered"], k9["k9"]["rate"]) == (5, 4, 0.8)
    assert k9["k9"]["by_path"]["none"] == {"n": 1, "recovered": 0}
    assert k9["decisions"]["k9_met"] is True


def test_k3_k9_targets_are_recorded_in_the_settings():
    st = _analyze()["settings"]

    assert (st["k3_target"], st["k9_target"], st["min_k9_n"]) == (1, 0.8, 5)


# ── K2 과제 성공률(#56 2·3행) ───────────────────────────────


def test_tasks_follow_the_order_rotation():
    assert [task_of(o, "a") for o in (1, 2, 3, 4)] == ["T1", "T2", "T2", "T1"]
    assert [task_of(o, "b") for o in (1, 2, 3, 4)] == ["T2", "T1", "T1", "T2"]


def test_k2_counts_valid_candidates_out_of_three_and_blank_slots_fail():
    k2 = _analyze()["k2"]

    # 기존 방식: P01 1/3(빈 칸은 실패), P02 1, P03 0, P04 1 / 서비스: 1, 2/3, 1, 1
    assert k2["script"]["a"]["mean"] == pytest.approx(7 / 12)
    assert k2["script"]["b"]["mean"] == pytest.approx(11 / 12)
    # 참가자 판정도 같은 분모(3)로 따로 낸다
    assert k2["self"]["a"]["mean"] == pytest.approx(2 / 3)
    assert k2["self"]["b"]["mean"] == pytest.approx(1.0)
    # 두 판정이 다른 비율: 고른 칸 23개 가운데 2개(P01 기존 2번째, P02 서비스 3번째)
    assert k2["disagree"] == {"n": 23, "share": pytest.approx(2 / 23)}
    assert (k2["valid_dongs"], k2["excluded_tasks"]) == (VALID_DONGS, [])


def test_k2_is_met_when_the_service_rate_is_at_least_90_percent_and_beats_the_old_way():
    assert _analyze()["decisions"]["k2_met"] is True  # 11/12 ≥ 0.9, 11/12 > 7/12
    worse = VALID | {"P02": {"a": (T, T, T), "b": (F, F, F)}}
    assert _analyze(validity=worse)["decisions"]["k2_met"] is False  # 서비스 3/4 < 0.9


def test_k2_is_not_met_when_the_service_only_ties_the_old_way():
    every = {pid: {"a": (T, T, T), "b": (T, T, T)} for pid in VALID}
    people = tuple(dataclasses.replace(p, a_completed=True, a_candidates=CANDS) for p in PEOPLE)

    assert _analyze(people, validity=every)["decisions"]["k2_met"] is False  # 1.0 = 1.0


def test_tasks_with_fewer_than_five_valid_dongs_are_left_out_of_k2():
    k2 = _analyze(valid_dongs={"T1": 4, "T2": 9})["k2"]

    # T1 과제(P01·P04의 기존 방식, P02·P03의 서비스)를 뺀다
    assert k2["excluded_tasks"] == ["T1"]
    assert (k2["script"]["a"]["n"], k2["script"]["a"]["mean"]) == (2, 0.5)
    assert (k2["script"]["b"]["n"], k2["script"]["b"]["mean"]) == (2, 1.0)
    assert k2["self"]["a"]["n"] == 2


def test_without_the_script_judgement_k2_is_pending_but_self_judgement_is_reported():
    a = _analyze(validity=None, valid_dongs=None)

    assert a["k2"]["script"] == {"a": None, "b": None}
    assert a["k2"]["disagree"] == {"n": 0, "share": None}
    assert a["k2"]["self"]["b"]["mean"] == pytest.approx(1.0)
    assert a["decisions"]["k2_met"] is None


# ── 만족도·SUS ──────────────────────────────────────────────


def test_satisfaction_and_sus_means():
    a = _analyze()

    assert a["satisfaction"]["service"]["mean"] == pytest.approx(3.75)
    assert a["satisfaction"]["existing"]["mean"] == pytest.approx(3.0)
    assert a["satisfaction"]["diff"]["mean"] == pytest.approx(0.75)  # 서비스 − 기존
    assert a["sus"]["mean"] == pytest.approx((75 + 50 + 100 + 0) / 4)


def test_constant_values_have_a_degenerate_ci():
    people = tuple(dataclasses.replace(p, b_satisfaction=4) for p in PEOPLE)

    assert _analyze(people)["satisfaction"]["service"]["ci"] == [4.0, 4.0]


# ── 판정(계획서 4장) ─────────────────────────────────────────


def test_decisions_follow_the_preregistered_participant_rules():
    d = _analyze()["decisions"]

    assert d["satisfaction_met"] is True  # 3.75 ≥ 3.5
    assert d["sus_met"] is False  # 56.25 < 60
    assert d["min_participants_met"] is False  # 4명 < 8명(PRD 11장 8~12명)


def test_undecided_thresholds_give_no_decision():
    d = _analyze(satisfaction_min=None, sus_min=None)["decisions"]

    assert d["satisfaction_met"] is None and d["sus_met"] is None


def test_thresholds_are_inclusive():
    d = _analyze(satisfaction_min=3.75, sus_min=56.25)["decisions"]

    assert d["satisfaction_met"] is True and d["sus_met"] is True


# ── 순서 상쇄 ───────────────────────────────────────────────


def test_orders_are_counted_and_balance_is_reported():
    orders = _analyze()["orders"]

    assert orders["counts"] == {"1": 1, "2": 1, "3": 1, "4": 1}
    assert orders["balanced"] is True
    assert orders["deviations"] == []
    # 순서별 K1 단축률 중앙값(설명용)과 서비스를 먼저 쓴 순서(2·4) 대 나중(1·3)
    assert orders["k1_by_order"] == {"1": 0.6, "2": 0.75, "3": 0.0, "4": -0.5}
    assert orders["k1_service_first"] == pytest.approx(0.125)
    assert orders["k1_service_second"] == pytest.approx(0.3)


def test_unbalanced_orders_and_off_rotation_participants_are_flagged():
    extra = dataclasses.replace(PEOPLE[0], id="P05", order=2)  # 번호대로면 순서 1

    orders = _analyze((*PEOPLE, extra), validity=None, valid_dongs=None)["orders"]

    assert orders["counts"]["2"] == 2
    assert orders["balanced"] is False
    assert orders["deviations"] == ["P05"]


def test_five_participants_in_rotation_match_the_rotation_counts():
    # 계획서 3.1대로 5명을 번호 순서로 돌리면 2/1/1/1이다. 불균형이지만 계획서대로다.
    extra = dataclasses.replace(PEOPLE[0], id="P05", order=1)

    orders = _analyze((*PEOPLE, extra), validity=None, valid_dongs=None)["orders"]

    assert orders["balanced"] is False
    assert orders["rotation_counts"] == {"1": 2, "2": 1, "3": 1, "4": 1}
    assert orders["counts"] == orders["rotation_counts"]


def test_an_order_with_no_participant_has_no_median():
    orders = _analyze(PEOPLE[:2])["orders"]

    assert orders["k1_by_order"]["3"] is None
    assert orders["balanced"] is False


def test_script_judgement_must_cover_every_participant():
    # 판정 스크립트가 빠뜨린 참가자를 조용히 실패로 세지 않는다
    with pytest.raises(ValueError, match="P04"):
        _analyze(validity={k: v for k, v in VALID.items() if k != "P04"})


# ── K5 통근 외부 정답(오차 통계만) ──────────────────────────


def test_commute_check_reports_bias_mae_and_the_share_within_5_minutes_by_bus_use():
    check = commute_check(PEOPLE, MODEL, min_group=1)

    # 오차 = 모델 − 자기 보고: P01 +5, P02 −12(버스), P03 +6. P04는 집 정보가 없다.
    # ±5분 이내 비율(PRD K5)은 경계값 5분을 포함한다.
    assert check["n_reported"] == 3
    assert check["n_no_model"] == 0
    assert check["all"] == {
        "n": 3, "bias": pytest.approx(-1 / 3), "mae": pytest.approx(23 / 3),
        "within": pytest.approx(1 / 3),
    }  # fmt: skip
    assert check["subway_only"] == {"n": 2, "bias": 5.5, "mae": 5.5, "within": 0.5}
    assert check["bus"] == {"n": 1, "bias": -12.0, "mae": 12.0, "within": 0.0}


def test_groups_smaller_than_three_are_suppressed():
    # 한두 명 묶음의 평균은 그 사람의 값이 된다. 수는 싣고 통계는 비운다.
    check = commute_check(PEOPLE, MODEL)

    assert check["all"]["n"] == 3 and check["all"]["mae"] == pytest.approx(23 / 3)
    assert check["subway_only"] == {"n": 2, "bias": None, "mae": None, "within": None}
    assert check["bus"] == {"n": 1, "bias": None, "mae": None, "within": None}
    assert check["subgroups_suppressed"] is True


def _commuters(n_subway, n_bus):
    """지하철만 n_subway명, 버스 n_bus명. 오차(모델 − 자기 보고)는 1, 2, 3, …분."""
    people = [
        _p(f"P{i:02d}", 1, 15, 10, 3, 4, ODD_HIGH,
           home=("관악구", "청룡동", "서울대입구", 30.0, i > n_subway))
        for i in range(1, n_subway + n_bus + 1)
    ]  # fmt: skip
    return people, {p.id: 30.0 + i for i, p in enumerate(people, start=1)}


@pytest.mark.parametrize(("n_subway", "n_bus"), [(3, 1), (7, 1), (1, 3), (6, 2)])
def test_a_small_subgroup_cannot_be_recovered_by_subtraction(n_subway, n_bus):
    # 전체와 큰 묶음이 공개되면 n_all·bias_all − n_big·bias_big로 작은 묶음이 복원된다.
    # 그래서 작은 묶음이 하나라도 있으면 두 하위 묶음을 모두 숨긴다(전체만 남긴다).
    people, model = _commuters(n_subway, n_bus)

    check = commute_check(people, model)

    assert check["all"]["n"] == n_subway + n_bus and check["all"]["bias"] is not None
    for group in ("subway_only", "bus"):
        assert check[group]["bias"] is None and check[group]["mae"] is None
        assert check[group]["within"] is None
    assert check["subgroups_suppressed"] is True


def test_subgroups_are_shown_when_both_have_three_or_more():
    people, model = _commuters(3, 3)

    check = commute_check(people, model)

    assert check["subway_only"]["bias"] == pytest.approx(2.0)  # 오차 1, 2, 3
    assert check["bus"]["mae"] == pytest.approx(5.0)  # 오차 4, 5, 6
    assert check["bus"]["within"] == pytest.approx(2 / 3)  # 4, 5는 ±5분 이내
    assert check["subgroups_suppressed"] is False


def test_an_empty_subgroup_does_not_hide_the_other():
    # 버스 0명이면 지하철 묶음 = 전체라 새로 드러나는 값이 없다
    people, model = _commuters(4, 0)

    check = commute_check(people, model)

    assert check["subway_only"]["bias"] == check["all"]["bias"]
    assert check["subgroups_suppressed"] is False


def test_commute_check_keeps_no_individual_values():
    check = commute_check(PEOPLE, MODEL)

    assert set(check) == {
        "n_reported", "n_no_model", "all", "subway_only", "bus", "subgroups_suppressed",
    }  # fmt: skip
    for group in ("all", "subway_only", "bus"):
        assert set(check[group]) == {"n", "bias", "mae", "within"}
    text = json.dumps(check)
    assert "P01" not in text and "35" not in text


def test_commute_check_counts_participants_the_model_cannot_reach():
    check = commute_check(PEOPLE, {"P01": 40.0, "P02": None}, min_group=1)

    assert check["n_reported"] == 3
    assert check["n_no_model"] == 2  # P02 닿지 않음, P03 값 없음
    assert check["all"]["n"] == 1
    assert check["bus"] == {"n": 0, "bias": None, "mae": None, "within": None}


# ── 재현성·입력 ─────────────────────────────────────────────


def test_same_seed_gives_the_same_analysis():
    assert _analyze() == _analyze()
    # 시드가 다르면 재표본이 달라진다(4명이라 구간 끝값이 우연히 같을 수 있어 SUS로 본다)
    assert _analyze()["sus"]["ci"] != _analyze(seed=1)["sus"]["ci"]


def test_analysis_is_json_serializable_and_echoes_settings():
    a = _analyze()

    json.dumps(a, allow_nan=False)
    assert a["n"] == 4
    assert a["settings"] == {
        "n_boot": 500,
        "boot_seed": 20261019,
        "satisfaction_min": 3.5,
        "sus_min": 60.0,
        "min_participants": 8,
        "task_limit_min": 15.0,
        "k1_target": 0.5,
        "k2_target": 0.9,
        "k3_target": 1,
        "k9_target": 0.8,
        "min_k9_n": 5,
        "min_valid_dongs": 5,
        "k2_rent_period": None,
    }
    period = ["2025-09-01", "2026-08-31"]
    assert _analyze(rent_period=period)["settings"]["k2_rent_period"] == period


def test_reordering_the_csv_rows_gives_identical_intervals():
    # 재표본은 값의 순서에 달려 있다. 참가자 번호 순으로 정렬해 원자료 행 순서와 무관하게 한다.
    people = synthetic_participants(3)
    shuffled = list(people)
    random.Random(1).shuffle(shuffled)  # noqa: S311 - 재현 가능한 섞기

    def run(rows):
        return analyze(
            rows, synthetic_model_minutes(people, 3), validity=synthetic_validity(people, 3),
            valid_dongs={"T1": 9, "T2": 9}, n_boot=300, seed=1, satisfaction_min=3.5,
            sus_min=68.0,
        )  # fmt: skip

    assert shuffled != list(people)
    assert run(shuffled) == run(people)


def test_pre_registered_participant_thresholds():
    assert protocol.MIN_PARTICIPANTS == 8  # PRD 11장 8~12명
    assert protocol.SUS_MIN == 68.0  # PRD 8장 K4: SUS 평균 68점 이상


def test_analysis_needs_participants():
    with pytest.raises(ValueError, match="참가자"):
        analyze(
            (), {}, validity=None, valid_dongs=None, n_boot=100, seed=1,
            satisfaction_min=None, sus_min=None,
        )  # fmt: skip


# ── 경계값(리뷰 지적) ────────────────────────────────────────


def test_a_task_with_exactly_five_valid_dongs_stays_in_k2():
    assert _analyze(valid_dongs={"T1": 5, "T2": 9})["k2"]["excluded_tasks"] == []


def test_when_every_task_is_left_out_k2_has_no_decision():
    a = _analyze(valid_dongs={"T1": 4, "T2": 4})

    assert a["k2"]["excluded_tasks"] == ["T1", "T2"]
    assert a["decisions"]["k2_met"] is None


def test_k2_boundary_is_exactly_90_percent_even_with_float_error():
    from sari.eval.participant_kpi import _k2_met

    def met(service):
        return _k2_met({"script": {"b": {"mean": service}, "a": {"mean": 0.5}}})

    assert met(0.9) is True
    assert met(0.9 - 1e-12) is True  # 부동소수 오차 수준은 같은 값으로 본다
    assert met(0.899) is False


def test_k1_boundary_is_exactly_50_percent_even_with_float_error():
    from sari.eval.participant_kpi import _at_least

    assert _at_least(1 - 0.7 / 1.4, 0.5) is True
    assert _at_least(0.5 - 1e-12, 0.5) is True  # 부동소수 오차 수준은 같은 값으로 본다
    assert _at_least(0.499, 0.5) is False
