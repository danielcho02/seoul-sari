"""추천 회귀 진단, 여섯 기준선 및 실행 설정을 점검한다."""

import pytest

from sari.commute.calc import CommuteResult
from sari.eval import protocol
from sari.eval.baselines import (
    COMMUTE_PROXY_KMH,
    cheapest_near_gu,
    cheapest_on_line,
    cheapest_within_commute_radius,
    commute_sorted,
    in_budget,
    nearest_in_budget,
    rent_sorted,
)
from sari.eval.diagnostics import conditions_met, outcome
from sari.eval.fare import FareConfig
from sari.eval.personas import Persona
from sari.eval.protocol import Settings
from sari.recommend import AreaFacts, RentFacts

P = Persona("tuning-000", "GN", "강남", 37.4979, 127.0276, 1000, 60, 40, "le33")
FARE = FareConfig(1000, 10.0, ((50.0, 5.0, 100), (None, 8.0, 100)))
S = Settings(
    rate_pct={"le33": 6.0, "33to60": 5.0, "gt60": 4.0},
    rate_month="2026-07",
    max_commute_choices=(40,),
    fare=FARE,
)
ALL = (True, True, True, True)


def _rent(rent=50.0, deposit=1000.0, fallback="dong"):
    return RentFacts(100, 0.5, rent, deposit, None, fallback)


def _commute(minutes=30.0, station="SNU", mode="subway"):
    return CommuteResult(minutes, 0, station, 5.0, False, mode)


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
    # SNU에서 목적지 역까지 12km → 1,000 + 100(5km까지마다) = 1,100원
    o = outcome("A", P, _rent(50, 1000), _commute(30, "SNU"), {"SNU": 12.0}, S)

    assert (o.adm_cd10, o.fare_km, o.fare_won, o.minutes) == ("A", 12.0, 1100, 30.0)
    assert o.met == ALL
    assert (o.median_rent, o.median_deposit, o.budget_fit_share) == (50, 1000, 0.5)


def test_walk_only_commute_pays_no_fare():
    o = outcome("A", P, _rent(50, 1000), _commute(12, "SNU", "walk_only"), {}, S)

    assert (o.fare_km, o.fare_won) == (0.0, 0)


def test_unreachable_commute_is_rejected_even_without_a_fare_distance():
    with pytest.raises(ValueError, match="통근시간"):
        outcome("A", P, _rent(), _commute(float("inf"), "ZZ", "unreachable"), {}, S)


def test_invalid_reported_fare_distance_is_rejected():
    with pytest.raises(ValueError, match="운임 거리"):
        outcome("A", P, _rent(), _commute(), {"SNU": -1.0}, S)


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


def test_settings_refuse_to_run_while_placeholders_are_empty(monkeypatch):
    monkeypatch.setattr(protocol, "RONE_RATE_PCT", None)

    with pytest.raises(ValueError, match="RONE_RATE_PCT"):
        protocol.settings()


def _fill(monkeypatch, **overrides):
    values = {
        "RONE_RATE_PCT": {"le33": 6.0, "33to60": 5.0, "gt60": 4.0},
        "RONE_RATE_MONTH": "2026-07",
        "MAX_COMMUTE_CHOICES": (40, 50),
        "HELDOUT_SEED_SHA256": "0" * 64,
        **overrides,
    }
    for name, value in values.items():
        monkeypatch.setattr(protocol, name, value)


def test_settings_keep_engine_and_graph_configuration(monkeypatch):
    _fill(monkeypatch)

    s = protocol.settings()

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
