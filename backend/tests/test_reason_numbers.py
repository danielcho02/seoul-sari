"""PRD 5.5(가): 이유 문장의 수치는 같은 응답의 이름 있는 필드 값이다.

실제 reason_text를 api의 응답 조립(_area, _building, _dong)을 거쳐 부르고, 문장에서 뽑은 수치를
(필드 이름 → 그 필드를 문장 형식으로 쓴 값)과 맞춘다. 숫자 묶음끼리는 비교하지 않는다.
허용하는 상수는 MAX_WALK_KM·UNKNOWN_PERCENTILE·"최근 12개월"과 통계 기간 문자열뿐이다. DB 없이 돈다.
"""

import re
from datetime import date
from types import SimpleNamespace

import pytest
from test_recommend import PERIOD, _commute, _facts

from sari.api.areas import CommuteData, _area
from sari.api.buildings import _building, _dong
from sari.api.predictions import Prediction, RentPredictions, s7a_key
from sari.api.schemas import BuildingRequest
from sari.commute.calc import CommuteResult, DongWalk
from sari.commute.graph import Station
from sari.commute.params import MAX_WALK_KM
from sari.recommend import FACTORS, UNKNOWN_PERCENTILE, fmt_num, hard_filter, rank
from sari.recommend_buildings import (
    BandStats,
    BuildingRow,
    Candidate,
    FunnelCounts,
    RankedBuilding,
    Scores,
)
from sari.recommend_buildings import DongRent as DongRentFacts

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
STATION = Station("S1", "서울대입구", 37.48, 126.95, ("2",), 3.0)
GRAPH = SimpleNamespace(stations={"S1": STATION})
# S2b route_legs: 도보 6.2 + 탑승 14.4 + 환승 3 + 탑승 6 + 도보 4 = 33.6분(환승 1회)
RAW_LEGS = [
    {"mode": "walk", "minutes": 6.2, "to_station": "S1"},
    {
        "mode": "ride",
        "line": "2",
        "from_station": "S1",
        "to_station": "S2",
        "stops": 3,
        "minutes": 14.4,
    },
    {"mode": "transfer", "station": "S2", "minutes": 3.0},
    {
        "mode": "ride",
        "line": "2",
        "from_station": "S2",
        "to_station": "S3",
        "stops": 2,
        "minutes": 6.0,
    },
    {"mode": "walk", "minutes": 4.0, "from_station": "S3"},
]


def numbers(text: str, allowed: list[str]) -> list[str]:
    """문장 속 수치를 순서대로. 통계 기간은 먼저 걷어낸다. 허용 상수는 allowed에서 한 번씩 뺀다."""
    found = NUMBER.findall(text.replace(PERIOD, ""))
    for constant in allowed:
        found.remove(constant)
    return found


def captured(text: str, patterns: dict[str, str]) -> list[tuple[str, str]]:
    """필드 이름 → 문장 속 그 자리의 수치. 패턴의 묶음 순서가 필드 이름 순서다."""
    out = []
    for names, pattern in patterns.items():
        match = re.search(pattern, text)
        assert match, f"문장에 {names} 자리가 없다: {pattern}"
        out += list(zip(names.split(","), match.groups(), strict=True))
    return out


# ── 지역 추천 ──────────────────────────────────────────────

AREA_PATTERNS = {
    "rent.median_rent,rent.median_deposit,rent.budget_fit_share": (
        r"월세 중앙값은 ([\d,.]+)만원\(보증금 ([\d,.]+)만원\)이고.* (\d+)%가 예산 안"
    ),
    "nearest_station.walk_min,commute.minutes,commute.transfers": (
        r"까지 걸어서 (\d+)분, 목적지까지 지하철로 (\d+)분\(환승 (\d+)회\)"
    ),
}


def _area_case(**facts_kwargs):
    far = facts_kwargs.pop("far", False)
    facts = {"a": _facts("a", share=0.42, **facts_kwargs)}
    commutes = {"a": _commute(33.6, walk=6.2, transfers=1, far=far)}
    candidates, _ = hard_filter(facts, commutes, 120, 0.0)
    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))[0]
    return _area(1, ranked, GRAPH, RAW_LEGS, PERIOD)


@pytest.mark.parametrize(
    ("facts_kwargs", "allowed"),
    [
        ({}, []),
        # 구 대체 + 먼 역 + 점수 없음: 허용 상수(1km, 중간값 50)가 문장에 들어오는 경우
        (
            {"fallback": "gu", "far": True, "amenity": None, "transit": None},
            [f"{MAX_WALK_KM:g}", f"{UNKNOWN_PERCENTILE:g}"],
        ),
    ],
    ids=["dong", "gu-far-unknown"],
)
def test_area_reason_numbers_come_from_fields(facts_kwargs, allowed):
    area = _area_case(**facts_kwargs)

    expected = [
        ("rent.median_rent", fmt_num(area.rent.median_rent)),
        ("rent.median_deposit", fmt_num(area.rent.median_deposit)),
        ("rent.budget_fit_share", str(round(area.rent.budget_fit_share * 100))),
        ("nearest_station.walk_min", str(area.nearest_station.walk_min)),
        ("commute.minutes", str(area.commute.minutes)),
        ("commute.transfers", str(area.commute.transfers)),
    ]
    assert captured(area.reason.text, AREA_PATTERNS) == expected
    # 문장에 이 필드들과 허용 상수 말고 다른 수치는 없다
    assert numbers(area.reason.text, allowed) == [v for _, v in expected]


@pytest.mark.parametrize(("share", "percent"), [(0.425, "42"), (0.435, "44"), (0.46, "46")])
def test_area_reason_rounds_the_budget_share_half_to_even(share, percent):
    # 프런트 budgetPercent(lib/format.ts)와 같은 값. 파이썬 round는 .5를 짝수로 보낸다.
    facts = {"a": _facts("a", share=share)}
    candidates, _ = hard_filter(facts, {"a": _commute(20)}, 120, 0.0)
    area = _area(1, rank(candidates, dict.fromkeys(FACTORS, 25))[0], GRAPH, RAW_LEGS[:1], PERIOD)

    assert f"{percent}%가 예산 안" in area.reason.text
    assert area.rent.budget_fit_share == share


# ── 건물 추천 ──────────────────────────────────────────────

# S7a 예상 월세 (보증금, 월세). 보증금 상한 3,500이면 이유 문장은 3,000 단계를 쓴다.
STEPS = ((500.0, 61.7), (1000.0, 56.8), (3000.0, 44.9), (5000.0, 35.2))
MAX_DEPOSIT = 3500
ADM = "1162059500"
BUILDING_PATTERNS = {
    "recent.n,recent.median_rent,recent.median_deposit": (
        r"월세 신규 계약 (\d+)건의 중앙값은 월세 ([\d,.]+)만원\(보증금 ([\d,.]+)만원\)"
    ),
    "recent.n,dong.rent.median_rent,dong.rent.median_deposit,dong.rent.n": (
        r"표본이 (\d+)건뿐이라 동 시세\(월세 중앙값 ([\d,.]+)만원, 보증금 ([\d,.]+)만원, (\d+)건\)"
    ),
    "expected.step.deposit,expected.step.rent": (
        r"보증금 ([\d,.]+)만원이면 예상 월세는 ([\d,.]+)만원입니다"
    ),
    "station.walk_min,commute.minutes,commute.transfers": (
        r"까지 걸어서 (\d+)분, 목적지까지 지하철로 (\d+)분\(환승 (\d+)회\)"
    ),
}


def _building_case(*, far=False, known_scores=True):
    # 좌표 없는 오피스텔(동 기준) 하나. 표본 6건이라 동 시세를 나란히 적는다.
    stats = BandStats(53.5, 55.0, 58.5, 1000.0, 6, date(2026, 8, 3), 2016, 29.8)
    row = BuildingRow(
        adm_cd10=ADM,
        key="k1",
        name="청룡 오피스텔",
        housing_type="오피스텔",
        address="서울특별시 관악구 봉천동 12-3",
        beop_cd10="1162010100",
        san=False,
        main_no=12,
        sub_no=3,
        point=None,
        stats=stats,
        walk=None,
        stale_walk=False,
        scores=None,
    )
    commute = CommuteResult(33.6, 1, "S1", 6.2, far, "subway")
    scores = Scores(60.0, 70.0, {"cafe": 3})
    candidate = Candidate(row, stats, commute, "dong", scores, "dong")
    breakdown = {"cost": 40.0, "commute": 55.0, "station": 70.0, "amenity": 60.0}
    if not known_scores:
        breakdown |= {"station": None, "amenity": None}
    ranked = RankedBuilding(candidate, breakdown, 52.0)
    req = BuildingRequest.model_validate(
        {
            "destination": {"lat": 37.4812, "lng": 126.9527},
            "budget": {"max_deposit": MAX_DEPOSIT, "max_rent": 80},
            "max_commute_min": 60,
            "weights": {"cost": 40, "commute": 35, "station": 15, "amenity": 10},
            "area_band": "le33",
            "adm_cd10s": [ADM],
        }
    )
    key = s7a_key(row.beop_cd10, row.san, row.main_no, row.sub_no, row.housing_type)
    predictions = RentPredictions(
        "2026-08-31", "2026-08-31", {(key, "le33"): Prediction("model", STEPS)}
    )
    dong_rent = DongRentFacts(52.0, 1000.0, 812, "dong")
    walk = DongWalk(37.48, 126.95, (("S1", 6.2),), 0.55)
    data = CommuteData(GRAPH, {ADM: walk}, None)
    building = _building(1, ranked, req, data, dong_rent, predictions)
    dong = _dong(
        SimpleNamespace(adm_cd10=ADM, name="관악구 청룡동", rent=dong_rent),
        FunnelCounts(9, 9, 9, 9, 9),
        [building],
        commute,
        True,
    )
    return building, dong


@pytest.mark.parametrize(
    ("kwargs", "allowed"),
    [
        ({}, ["12"]),
        # "최근 12개월"은 템플릿 글자다. 먼 역·점수 없음이면 허용 상수 둘이 더 들어온다.
        (
            {"far": True, "known_scores": False},
            ["12", f"{MAX_WALK_KM:g}", f"{UNKNOWN_PERCENTILE:g}"],
        ),
    ],
    ids=["near", "far-unknown"],
)
def test_building_reason_numbers_come_from_fields(kwargs, allowed):
    b, dong = _building_case(**kwargs)

    # 이유 문장은 보증금 상한 이하 가장 높은 단계를 쓴다(응답 expected.steps 중 한 단계)
    step = [s for s in b.expected.steps if s.deposit <= MAX_DEPOSIT][-1]
    expected = [
        ("recent.n", str(b.recent.n)),
        ("recent.median_rent", fmt_num(b.recent.median_rent)),
        ("recent.median_deposit", fmt_num(b.recent.median_deposit)),
        ("recent.n", str(b.recent.n)),
        ("dong.rent.median_rent", fmt_num(dong.rent.median_rent)),
        ("dong.rent.median_deposit", fmt_num(dong.rent.median_deposit)),
        ("dong.rent.n", str(dong.rent.n)),
        ("expected.step.deposit", fmt_num(step.deposit)),
        ("expected.step.rent", fmt_num(step.rent)),
        ("station.walk_min", str(b.station.walk_min)),
        ("commute.minutes", str(b.commute.minutes)),
        ("commute.transfers", str(b.commute.transfers)),
    ]
    assert captured(b.reason.text, BUILDING_PATTERNS) == expected
    assert numbers(b.reason.text, allowed) == [v for _, v in expected]
    assert (
        "동 대표점 기준" in b.reason.text
    )  # 좌표 없는 건물은 문장이 기준을 밝힌다(화면 꼬리표 '동 기준'과 짝)


def _panel_step(steps, recent_median_deposit):
    # frontend/src/lib/buildings.ts expectedStep과 같다(최근 보증금 중앙값에 가장 가까운 단계).
    # prdAcceptance.test.tsx가 그 동작을 묶는다.
    return min(steps, key=lambda s: abs(s.deposit - recent_median_deposit))


@pytest.mark.xfail(
    strict=True,
    reason="#59 발견: 이유 문장은 보증금 상한 이하 가장 높은 단계(3,000만원)를, "
    "패널의 '예상 월세'는 최근 보증금 중앙값에 가장 가까운 단계(1,000만원)를 보인다. "
    "어느 쪽 기준에 맞출지 정해야 한다(백엔드 동작 변경이라 이 PR에서 고치지 않음).",
)
def test_building_reason_expected_rent_is_the_panel_expected_rent():
    b, _ = _building_case()
    spoken = re.search(r"보증금 ([\d,.]+)만원이면 예상 월세는 ([\d,.]+)만원입니다", b.reason.text)
    shown = _panel_step(b.expected.steps, b.recent.median_deposit)

    assert spoken
    assert (spoken[1], spoken[2]) == (fmt_num(shown.deposit), fmt_num(shown.rent))
