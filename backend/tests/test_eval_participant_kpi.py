"""S8b 참가자 분석(계획서 3.3·4장): SUS, KPI 4, 만족도, KPI 3 판정, 순서 상쇄, 통근 외부 정답."""

import dataclasses
import json

import pytest

from sari.eval.kpi import bootstrap_ci
from sari.eval.participant_kpi import analyze, commute_check, sus_score
from sari.eval.participants import Participant

ODD_HIGH = (4, 2, 4, 2, 4, 2, 4, 2, 4, 2)


def _p(pid, order, a, b, sat_a, sat_b, sus, judged, home=None):
    gu, dong, station, minutes, bus = home or (None, None, None, None, False)
    return Participant(
        id=pid, order=order, a_minutes=a, b_minutes=b, a_choice_dong="갑동", b_choice_dong="을동",
        a_satisfaction=sat_a, b_satisfaction=sat_b, sus=sus, judged=judged, home_gu=gu,
        home_dong=dong, commute_station=station, commute_minutes=minutes, commute_bus=bus,
    )  # fmt: skip


# 손계산용 4명(순서 1~4 한 번씩)
PEOPLE = (
    _p("P01", 1, 20, 10, 3, 4, ODD_HIGH, (True, True, False, True),
       ("관악구", "청룡동", "서울대입구", 35.0, False)),
    _p("P02", 2, 30, 12, 2, 5, (3,) * 10, (True, False, False, True),
       ("동작구", "사당1동", "강남", 50.0, True)),
    _p("P03", 3, 25, 25, 4, 4, (5, 1) * 5, (True, True, True, True),
       ("종로구", "사직동", "광화문", 20.0, False)),
    _p("P04", 4, 15, 20, 3, 2, (1, 5) * 5, (False, True, True, True)),
)  # fmt: skip
MODEL = {"P01": 40.0, "P02": 38.0, "P03": 26.0}


def _analyze(people=PEOPLE, model=MODEL, **kw):
    kw = {"n_boot": 500, "seed": 20261019, "satisfaction_min": 3.5, "sus_min": 60.0} | kw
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


# ── 지표(손계산) ────────────────────────────────────────────


def test_kpi4_is_the_paired_existing_minus_service_time():
    kpi4 = _analyze()["kpi4"]

    assert (kpi4["n"], kpi4["mean"]) == (4, pytest.approx((10 + 18 + 0 - 5) / 4))
    # 같은 함수·같은 시드로 부트스트랩(시뮬레이션과 같은 방법)
    assert kpi4["ci"] == list(bootstrap_ci([10.0, 18.0, 0.0, -5.0], 500, 20261019))


def test_satisfaction_and_sus_means():
    a = _analyze()

    assert a["satisfaction"]["service"]["mean"] == pytest.approx(3.75)
    assert a["satisfaction"]["existing"]["mean"] == pytest.approx(3.0)
    assert a["satisfaction"]["diff"]["mean"] == pytest.approx(0.75)  # 서비스 − 기존
    assert a["sus"]["mean"] == pytest.approx((75 + 50 + 100 + 0) / 4)


def test_kpi3_judged_is_the_share_of_yes_per_condition():
    judged = _analyze()["kpi3_judged"]

    assert {c: judged[c]["mean"] for c in judged} == {
        "deposit": 0.75,
        "rent": 0.75,
        "commute": 0.5,
        "area": 1.0,
    }


def test_constant_values_have_a_degenerate_ci():
    people = tuple(dataclasses.replace(p, b_satisfaction=4) for p in PEOPLE)

    assert _analyze(people)["satisfaction"]["service"]["ci"] == [4.0, 4.0]


# ── 판정(계획서 4장) ─────────────────────────────────────────


def test_decisions_follow_the_preregistered_participant_rules():
    a = _analyze()
    d = a["decisions"]

    assert d["kpi4_improved"] == (a["kpi4"]["ci"][0] > 0)
    assert d["satisfaction_met"] is True  # 3.75 ≥ 3.5
    assert d["sus_met"] is False  # 56.25 < 60
    assert d["min_participants_met"] is False  # 4명 < 5명(D6)


def test_kpi4_is_improved_only_when_the_ci_lower_bound_is_above_zero():
    faster = tuple(dataclasses.replace(p, a_minutes=p.b_minutes + 5) for p in PEOPLE)
    tie = tuple(dataclasses.replace(p, a_minutes=p.b_minutes) for p in PEOPLE)

    assert _analyze(faster)["decisions"]["kpi4_improved"] is True
    assert _analyze(tie)["decisions"]["kpi4_improved"] is False  # 하한 0은 개선이 아니다


def test_kpi4_with_all_positive_differences_is_improved():
    # 차이 4, 5, 6, 7분: 어떤 재표본 평균도 4 이상이라 하한 > 0(손으로 확인 가능한 경우)
    people = tuple(
        dataclasses.replace(p, a_minutes=p.b_minutes + d)
        for p, d in zip(PEOPLE, (4, 5, 6, 7), strict=True)
    )
    kpi4 = _analyze(people)["kpi4"]

    assert kpi4["mean"] == pytest.approx(5.5)
    assert 4 <= kpi4["ci"][0] < 5.5 < kpi4["ci"][1] <= 7
    assert _analyze(people)["decisions"]["kpi4_improved"] is True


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
    # 순서별 KPI 4(설명용)와 서비스를 먼저 쓴 순서(2·4) 대 나중(1·3)
    assert orders["kpi4_by_order"] == {"1": 10.0, "2": 18.0, "3": 0.0, "4": -5.0}
    assert orders["kpi4_service_first"] == pytest.approx(6.5)
    assert orders["kpi4_service_second"] == pytest.approx(5.0)


def test_unbalanced_orders_and_off_rotation_participants_are_flagged():
    extra = dataclasses.replace(PEOPLE[0], id="P05", order=2)  # 번호대로면 순서 1

    orders = _analyze((*PEOPLE, extra))["orders"]

    assert orders["counts"]["2"] == 2
    assert orders["balanced"] is False
    assert orders["deviations"] == ["P05"]


def test_five_participants_in_rotation_match_the_rotation_counts():
    # 계획서 3.1대로 5명을 번호 순서로 돌리면 2/1/1/1이다. 불균형이지만 계획서대로다.
    extra = dataclasses.replace(PEOPLE[0], id="P05", order=1)

    orders = _analyze((*PEOPLE, extra))["orders"]

    assert orders["balanced"] is False
    assert orders["rotation_counts"] == {"1": 2, "2": 1, "3": 1, "4": 1}
    assert orders["counts"] == orders["rotation_counts"]


def test_an_order_with_no_participant_has_no_mean():
    orders = _analyze(PEOPLE[:2])["orders"]

    assert orders["kpi4_by_order"]["3"] is None
    assert orders["balanced"] is False


# ── 통근 외부 정답(오차 통계만) ─────────────────────────────


def test_commute_check_reports_bias_and_mae_split_by_bus_use():
    check = commute_check(PEOPLE, MODEL, min_group=1)

    # 오차 = 모델 − 자기 보고: P01 +5, P02 −12(버스), P03 +6. P04는 집 정보가 없다.
    assert check["n_reported"] == 3
    assert check["n_no_model"] == 0
    assert check["all"] == {"n": 3, "bias": pytest.approx(-1 / 3), "mae": pytest.approx(23 / 3)}
    assert check["subway_only"] == {"n": 2, "bias": 5.5, "mae": 5.5}
    assert check["bus"] == {"n": 1, "bias": -12.0, "mae": 12.0}


def test_groups_smaller_than_three_are_suppressed():
    # 한두 명 묶음의 평균은 그 사람의 값이 된다. 수는 싣고 통계는 비운다.
    check = commute_check(PEOPLE, MODEL)

    assert check["all"]["n"] == 3 and check["all"]["mae"] == pytest.approx(23 / 3)
    assert check["subway_only"] == {"n": 2, "bias": None, "mae": None}
    assert check["bus"] == {"n": 1, "bias": None, "mae": None}
    assert check["subgroups_suppressed"] is True


def _commuters(n_subway, n_bus):
    """지하철만 n_subway명, 버스 n_bus명. 오차(모델 − 자기 보고)는 1, 2, 3, …분."""
    people = [
        _p(f"P{i:02d}", 1, 20, 10, 3, 4, ODD_HIGH, (True,) * 4,
           ("관악구", "청룡동", "서울대입구", 30.0, i > n_subway))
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
    assert check["subgroups_suppressed"] is True


def test_subgroups_are_shown_when_both_have_three_or_more():
    people, model = _commuters(3, 3)

    check = commute_check(people, model)

    assert check["subway_only"]["bias"] == pytest.approx(2.0)  # 오차 1, 2, 3
    assert check["bus"]["mae"] == pytest.approx(5.0)  # 오차 4, 5, 6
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
        assert set(check[group]) == {"n", "bias", "mae"}
    text = json.dumps(check)
    assert "P01" not in text and "35" not in text


def test_commute_check_counts_participants_the_model_cannot_reach():
    check = commute_check(PEOPLE, {"P01": 40.0, "P02": None}, min_group=1)

    assert check["n_reported"] == 3
    assert check["n_no_model"] == 2  # P02 닿지 않음, P03 값 없음
    assert check["all"]["n"] == 1
    assert check["bus"] == {"n": 0, "bias": None, "mae": None}


# ── 재현성·입력 ─────────────────────────────────────────────


def test_same_seed_gives_the_same_analysis():
    assert _analyze() == _analyze()
    # 시드가 다르면 재표본이 달라진다(4명이라 KPI 4 구간 끝값은 우연히 같아 SUS로 본다)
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
        "min_participants": 5,
    }


def test_analysis_needs_participants():
    with pytest.raises(ValueError, match="참가자"):
        analyze((), {}, n_boot=100, seed=1, satisfaction_min=None, sus_min=None)
