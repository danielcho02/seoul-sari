"""PRD 5.5(가): 이유 문장의 수치는 같은 응답의 이름 있는 필드 값이다.

실제 reason_text를 api의 응답 조립(_area, _building, _dong)을 거쳐 부르고, 문장에서 뽑은 수치를
(필드 이름 → 그 필드를 문장 형식으로 쓴 값)과 맞춘다. 숫자 묶음끼리는 비교하지 않는다.
허용하는 상수는 MAX_WALK_KM·UNKNOWN_PERCENTILE·"최근 12개월"과 통계 기간 문자열뿐이고, 값이 아니라
그 문장 조각으로 걷어낸다(표본 수 12건과 섞이지 않게). 동·역 이름 속 숫자(사당2동, 을지로3가)는
이름의 일부라 규칙 (가)의 대상이 아니므로 수치를 뽑기 전에 이름을 먼저 걷어낸다. DB 없이 돈다.

건물 이유는 학습 모델·기준선에 보여 줄 단계(expected.shown)가 있을 때만 예상 월세를 덧붙인다.
"""

import re
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest
from test_recommend import PERIOD, _commute, _facts

from sari.api.areas import CommuteData, _area
from sari.api.buildings import _building, _dong
from sari.api.predictions import Prediction, RentPredictions, s7a_key
from sari.api.schemas import BuildingRequest
from sari.commute.calc import DongWalk
from sari.commute.graph import Station
from sari.commute.params import MAX_WALK_KM
from sari.recommend import FACTORS, UNKNOWN_PERCENTILE, fmt_num, hard_filter, rank
from sari.recommend_buildings import (
    SMALL_SAMPLE,
    BandStats,
    BuildingRow,
    Candidate,
    FunnelCounts,
    RankedBuilding,
    Scores,
)
from sari.recommend_buildings import DongRent as DongRentFacts

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
STATION_NAME = "서울대입구"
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

# 문장 속 허용 상수. 수치가 아니라 문장 조각이라 같은 값의 다른 수치와 섞이지 않는다.
MONTHS = "최근 12개월"
FAR = f"{MAX_WALK_KM:g}km 넘게"
UNKNOWN = f"중간값({UNKNOWN_PERCENTILE:g})"

# 지하철을 타는 문장과 걸어서만 가는 문장. 걸어서만 가면 환승 자리가 없다.
TRIP_PATTERNS = {
    "subway": r"까지 걸어서 (\d+)분, 목적지까지 지하철로 (\d+)분\(환승 (\d+)회\)",
    "walk_only": r"까지 걸어서 (\d+)분, 목적지까지 걸어서 (\d+)분 걸립니다",
}


def _graph(station_name: str = STATION_NAME):
    station = Station("S1", station_name, 37.48, 126.95, ("2",), 3.0)
    return SimpleNamespace(stations={"S1": station})


def numbers(text: str, constants: list[str], names: tuple[str, ...] = ()) -> list[str]:
    """문장 속 수치를 순서대로. 허용 상수 문장은 있어야 하며 이름·통계 기간과 함께 먼저 걷어낸다."""
    for constant in constants:
        assert constant in text, f"허용 상수 문장이 없다: {constant}"
        text = text.replace(constant, "", 1)
    for name in names:  # 이름 속 숫자는 규칙 (가)의 대상이 아니다
        text = text.replace(name, "")
    return NUMBER.findall(text.replace(PERIOD, ""))


def captured(text: str, patterns: dict[str, str]) -> list[tuple[str, str]]:
    """필드 이름 → 문장 속 그 자리의 수치. 패턴의 묶음 순서가 필드 이름 순서다."""
    out = []
    for names, pattern in patterns.items():
        match = re.search(pattern, text)
        assert match, f"문장에 {names} 자리가 없다: {pattern}"
        out += list(zip(names.split(","), match.groups(), strict=True))
    return out


def _trip(station_field: str, station, commute):
    """도착 문장의 (패턴, 기대 값). 응답의 통근 수단이 문장 형식을 고른다."""
    fields = [
        (f"{station_field}.walk_min", str(station.walk_min)),
        ("commute.minutes", str(commute.minutes)),
    ]
    if commute.mode == "subway":
        fields.append(("commute.transfers", str(commute.transfers)))
    return {",".join(name for name, _ in fields): TRIP_PATTERNS[commute.mode]}, fields


def _commute_of(mode: str, far: bool):
    if mode == "walk_only":
        return _commute(12.4, walk=6.2, transfers=0, far=far, mode=mode)
    return _commute(33.6, walk=6.2, transfers=1, far=far, mode=mode)


# ── 지역 추천 ──────────────────────────────────────────────

AREA_RENT_PATTERNS = {
    "rent.median_rent,rent.median_deposit,rent.budget_fit_share": (
        r"월세 중앙값은 ([\d,.]+)만원\(보증금 ([\d,.]+)만원\)이고.* (\d+)%가 예산 안"
    ),
}


def _area_case(
    *, far=False, mode="subway", station_name=STATION_NAME, dong_name=None, **facts_kwargs
):
    facts = {"a": _facts("a", share=0.42, **facts_kwargs)}
    if dong_name:
        facts["a"] = replace(facts["a"], name=dong_name)
    commutes = {"a": _commute_of(mode, far)}
    candidates, _ = hard_filter(facts, commutes, 120, 0.0)
    ranked = rank(candidates, dict.fromkeys(FACTORS, 25))[0]
    legs = RAW_LEGS[:1] if mode == "walk_only" else RAW_LEGS
    return _area(1, ranked, _graph(station_name), legs, PERIOD)


@pytest.mark.parametrize(
    ("facts_kwargs", "constants"),
    [
        ({}, []),
        # 구 대체 + 먼 역 + 점수 없음: 허용 상수(1km, 중간값 50)가 문장에 들어오는 경우
        (
            {"fallback": "gu", "far": True, "amenity": None, "transit": None},
            [FAR, UNKNOWN],
        ),
        ({"fallback": "seoul"}, []),
        ({"mode": "walk_only"}, []),
        ({"dong_name": "동작구 사당2동"}, []),
        ({"station_name": "을지로3가"}, []),
    ],
    ids=["dong", "gu-far-unknown", "seoul", "walk-only", "digit-in-dong-name", "digit-in-station"],
)
def test_area_reason_numbers_come_from_fields(facts_kwargs, constants):
    area = _area_case(**facts_kwargs)
    assert area.commute.mode == facts_kwargs.get("mode", "subway")
    trip_patterns, trip_expected = _trip("nearest_station", area.nearest_station, area.commute)

    expected = [
        ("rent.median_rent", fmt_num(area.rent.median_rent)),
        ("rent.median_deposit", fmt_num(area.rent.median_deposit)),
        ("rent.budget_fit_share", str(round(area.rent.budget_fit_share * 100))),
        *trip_expected,
    ]
    assert captured(area.reason.text, AREA_RENT_PATTERNS | trip_patterns) == expected
    # 문장에 이 필드들과 허용 상수 말고 다른 수치는 없다
    names = (area.name, area.nearest_station.name)
    assert numbers(area.reason.text, constants, names) == [v for _, v in expected]


@pytest.mark.parametrize(("share", "percent"), [(0.425, "42"), (0.435, "44"), (0.46, "46")])
def test_area_reason_rounds_the_budget_share_half_to_even(share, percent):
    # 프런트 budgetPercent(lib/format.ts)와 같은 값. 파이썬 round는 .5를 짝수로 보낸다.
    facts = {"a": _facts("a", share=share)}
    candidates, _ = hard_filter(facts, {"a": _commute(20)}, 120, 0.0)
    area = _area(1, rank(candidates, dict.fromkeys(FACTORS, 25))[0], _graph(), RAW_LEGS[:1], PERIOD)

    assert f"{percent}%가 예산 안" in area.reason.text
    assert area.rent.budget_fit_share == share


# ── 건물 추천 ──────────────────────────────────────────────

# S7a 예상 월세 (보증금, 월세). 보증금 상한 3,500·p75 4,000이면 이유 문장은 3,000 단계를 쓴다.
STEPS = ((500.0, 61.7), (1000.0, 56.8), (3000.0, 44.9), (5000.0, 35.2))
MAX_DEPOSIT = 3500
ADM = "1162059500"
POINT = (37.4801, 126.9512)
BUILDING_HEAD_PATTERNS = {
    "recent.n,recent.median_rent,recent.median_deposit": (
        r"월세 신규 계약 (\d+)건의 중앙값은 월세 ([\d,.]+)만원\(보증금 ([\d,.]+)만원\)"
    ),
}
BUILDING_EXPECTED_PATTERNS = {
    "expected.shown.deposit,expected.shown.rent": (
        r"보증금 ([\d,.]+)만원이면 예상 월세는 ([\d,.]+)만원입니다"
    ),
}
# 표본이 SMALL_SAMPLE건보다 적을 때만 붙는 문장. 동 시세가 있으면 나란히 적는다.
WITH_DONG_RENT = (
    "recent.n,dong.rent.median_rent,dong.rent.median_deposit,dong.rent.n",
    r"표본이 (\d+)건뿐이라 동 시세\(월세 중앙값 ([\d,.]+)만원, 보증금 ([\d,.]+)만원, (\d+)건\)",
)
WITHOUT_DONG_RENT = ("recent.n", r"표본이 (\d+)건뿐이라 중앙값이 흔들릴 수 있습니다")
# 건물의 기준(화면 꼬리표 '동 기준'과 짝)
NO_COORDS_NOTE = "저장된 좌표가 없어 역 거리와 통근시간은 동 대표점 기준입니다"
STALE_WALK_NOTE = "동 대표점 기준입니다(건물 도보 자료를 다시 계산하는 중)"


def _building_case(
    *,
    far=False,
    known_scores=True,
    mode="subway",
    n=6,
    dong_rent=True,
    coords="none",
    station_name=STATION_NAME,
    max_deposit=MAX_DEPOSIT,
    prediction_source="model",
    steps=STEPS,
    deposit_p50=300.0,
    deposit_p75=4000.0,
):
    """오피스텔 하나. coords: none = 좌표 없음(동 기준), stale = 좌표만 있고 도보 없음(동 기준),
    building = 좌표와 도보가 있어 건물 기준. 기본은 표본 6건이라 동 시세를 나란히 적는다."""
    stats = BandStats(53.5, 55.0, 58.5, deposit_p50, deposit_p75, n, date(2026, 8, 3), 2016, 29.8)
    walk = DongWalk(37.48, 126.95, (("S1", 6.2),), 0.55)
    basis = "building" if coords == "building" else "dong"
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
        point=None if coords == "none" else POINT,
        stats=stats,
        walk=walk if coords == "building" else None,
        stale_walk=coords == "stale",
        scores=None,
    )
    commute = _commute_of(mode, far)
    scores = Scores(60.0, 70.0, {"cafe": 3})
    candidate = Candidate(row, stats, commute, basis, scores, basis)
    breakdown = {"cost": 40.0, "commute": 55.0, "station": 70.0, "amenity": 60.0}
    if not known_scores:
        breakdown |= {"station": None, "amenity": None}
    ranked = RankedBuilding(candidate, breakdown, 52.0)
    req = BuildingRequest.model_validate(
        {
            "destination": {"lat": 37.4812, "lng": 126.9527},
            "budget": {"max_deposit": max_deposit, "max_rent": 80},
            "max_commute_min": 60,
            "weights": {"cost": 40, "commute": 35, "station": 15, "amenity": 10},
            "area_band": "le33",
            "adm_cd10s": [ADM],
        }
    )
    key = s7a_key(row.beop_cd10, row.san, row.main_no, row.sub_no, row.housing_type)
    predictions = None
    if prediction_source is not None:
        predictions = RentPredictions(
            "2026-08-31", "2026-08-31", {(key, "le33"): Prediction(prediction_source, steps)}
        )
    dong_facts = DongRentFacts(52.0, 1000.0, 812, "dong") if dong_rent else None
    data = CommuteData(_graph(station_name), {ADM: walk}, None)
    building = _building(1, ranked, req, data, dong_facts, predictions)
    dong = _dong(
        SimpleNamespace(adm_cd10=ADM, name="관악구 청룡동", rent=dong_facts),
        FunnelCounts(9, 9, 9, 9, 9),
        [building],
        commute,
        True,
    )
    return building, dong


def _small_sample_sentence(b, dong):
    """표본이 적을 때만 붙는 문장의 (패턴, 기대 값). 표본이 충분하면 문장이 없다."""
    if not b.recent.small_sample:
        return {}, []
    if dong.rent is None:
        names, pattern = WITHOUT_DONG_RENT
        return {names: pattern}, [("recent.n", str(b.recent.n))]
    names, pattern = WITH_DONG_RENT
    return {names: pattern}, [
        ("recent.n", str(b.recent.n)),
        ("dong.rent.median_rent", fmt_num(dong.rent.median_rent)),
        ("dong.rent.median_deposit", fmt_num(dong.rent.median_deposit)),
        ("dong.rent.n", str(dong.rent.n)),
    ]


@pytest.mark.parametrize(
    ("kwargs", "constants", "note"),
    [
        ({}, [MONTHS], NO_COORDS_NOTE),
        # "최근 12개월"은 템플릿 글자다. 먼 역·점수 없음이면 허용 상수 둘이 더 들어온다.
        ({"far": True, "known_scores": False}, [MONTHS, FAR, UNKNOWN], NO_COORDS_NOTE),
        ({"mode": "walk_only"}, [MONTHS], NO_COORDS_NOTE),
        # 표본이 SMALL_SAMPLE건이면 이미 충분해서 동 시세 문장이 없다(경계)
        ({"n": SMALL_SAMPLE}, [MONTHS], NO_COORDS_NOTE),
        ({"dong_rent": False}, [MONTHS], NO_COORDS_NOTE),
        ({"coords": "stale"}, [MONTHS], STALE_WALK_NOTE),
        ({"coords": "building"}, [MONTHS], None),
        ({"station_name": "을지로3가"}, [MONTHS], NO_COORDS_NOTE),
    ],
    ids=[
        "near",
        "far-unknown",
        "walk-only",
        "sample-at-threshold",
        "small-sample-no-dong-rent",
        "coords-stale-walk",
        "coords-building-basis",
        "digit-in-station",
    ],
)
def test_building_reason_numbers_come_from_fields(kwargs, constants, note):
    b, dong = _building_case(**kwargs)
    text = b.reason.text
    assert b.commute.mode == kwargs.get("mode", "subway")
    sample_patterns, sample_expected = _small_sample_sentence(b, dong)
    trip_patterns, trip_expected = _trip("station", b.station, b.commute)

    # 이유 문장은 응답 expected.shown 단계를 쓴다
    step = b.expected.shown
    assert step is not None
    expected = [
        ("recent.n", str(b.recent.n)),
        ("recent.median_rent", fmt_num(b.recent.median_rent)),
        ("recent.median_deposit", fmt_num(b.recent.median_deposit)),
        *sample_expected,
        ("expected.shown.deposit", fmt_num(step.deposit)),
        ("expected.shown.rent", fmt_num(step.rent)),
        *trip_expected,
    ]
    patterns = BUILDING_HEAD_PATTERNS | sample_patterns | BUILDING_EXPECTED_PATTERNS | trip_patterns
    assert captured(text, patterns) == expected
    assert numbers(text, constants, (b.station.name,)) == [v for _, v in expected]
    assert ("표본이" in text) == b.recent.small_sample
    if note:
        assert note in text
    else:  # 좌표와 도보가 있는 건물은 기준을 따로 밝히지 않는다
        assert "동 대표점" not in text


@pytest.mark.parametrize("source", ["model", "baseline"])
def test_building_reason_expected_rent_is_the_shown_step(source):
    b, _ = _building_case(prediction_source=source)
    spoken = re.search(r"보증금 ([\d,.]+)만원이면 예상 월세는 ([\d,.]+)만원입니다", b.reason.text)
    shown = b.expected.shown

    assert spoken
    assert shown is not None
    assert (spoken[1], spoken[2]) == (fmt_num(shown.deposit), fmt_num(shown.rent))


# #95: limit = min(보증금 상한, 건물 보증금 p75(표본 5건 미만이면 p50)) 이하 가장 높은 단계.
# 그런 단계가 없으면 가장 낮은 단계(상한 이하일 때), 상한이 모든 단계보다 낮으면 없음.
ALL_STEPS = ((500.0, 61.7), (1000.0, 56.8), (2000.0, 50.1), (3000.0, 44.9), (5000.0, 35.2))


@pytest.mark.parametrize("source", ["model", "baseline"])
@pytest.mark.parametrize(
    ("cap", "n", "p50", "p75", "deposit"),
    [
        (5000, 6, 300.0, 800.0, 500.0),
        (3500, 6, 300.0, 2400.0, 2000.0),
        (3500, 6, 300.0, 4000.0, 3000.0),
        (1000, 6, 200.0, 300.0, 500.0),  # 상한 이하 단계는 있는데 p75 아래 단계가 없다
        (3500, 6, 300.0, 2000.0, 2000.0),  # p75 = 단계("limit 이하"는 포함)
        (3000, 6, 300.0, 4000.0, 3000.0),  # 상한 = 단계
        (500, 6, 200.0, 300.0, 500.0),  # 상한 = 500(규칙 3의 max_deposit ≥ 500)
        (3500, 4, 1200.0, 4000.0, 1000.0),  # 표본 5건 미만이면 p75 대신 p50
        (3500, 5, 1200.0, 4000.0, 3000.0),
        (400, 6, 300.0, 4000.0, None),  # 상한이 가장 낮은 단계보다 낮다
    ],
)
def test_shown_step_is_capped_by_the_building_deposit_quantile(source, cap, n, p50, p75, deposit):
    b, _ = _building_case(
        max_deposit=cap,
        n=n,
        deposit_p50=p50,
        deposit_p75=p75,
        prediction_source=source,
        steps=ALL_STEPS,
    )
    assert [(s.deposit, s.rent) for s in b.expected.steps] == list(ALL_STEPS)
    if deposit is None:
        assert b.expected.shown is None
        assert "예상 월세" not in b.reason.text
        return
    rent = dict(ALL_STEPS)[deposit]
    assert b.expected.shown is not None
    assert (b.expected.shown.deposit, b.expected.shown.rent) == (deposit, rent)
    sentence = f"보증금 {fmt_num(deposit)}만원이면 예상 월세는 {fmt_num(rent)}만원입니다"
    assert sentence in b.reason.text


@pytest.mark.parametrize("source", ["model", "baseline"])
@pytest.mark.parametrize(
    ("cap", "step", "sentence"),
    [
        (1000, (500, 65), "보증금 500만원이면 예상 월세는 65만원입니다"),
        (1001, (1000.25, 60), "보증금 1,000.3만원이면 예상 월세는 60만원입니다"),
    ],
)
def test_raw_deposit_cap_and_duplicate_steps(source, cap, step, sentence):
    steps = ((500, 65), (1000.04, 59.8), (1000.25, 55), (1000.25, 60))
    b, _ = _building_case(max_deposit=cap, prediction_source=source, steps=steps)
    assert [(s.deposit, s.rent) for s in b.expected.steps] == list(steps)
    shown = b.expected.shown
    assert shown is not None and (shown.deposit, shown.rent) == step
    assert sentence in b.reason.text


@pytest.mark.parametrize("source", ["model", "baseline"])
def test_building_reason_omits_expected_rent_below_first_step(source):
    cap = 499
    b, _ = _building_case(max_deposit=cap, prediction_source=source)
    assert b.recent.median_deposit <= cap < min(step.deposit for step in b.expected.steps)
    assert b.expected.source == source
    assert b.expected.shown is None
    assert "예상 월세" not in b.reason.text


def test_recent_median_step_is_available_without_an_expected_rent_sentence():
    b, _ = _building_case(prediction_source=None)
    assert b.expected.source == "recent_median"
    (step,) = b.expected.steps
    assert (step.deposit, step.rent) == (b.recent.median_deposit, b.recent.median_rent)
    assert b.expected.shown == step
    assert "예상 월세" not in b.reason.text


def test_recent_median_step_above_the_deposit_cap_is_not_shown():
    # 깔때기(in_budget)는 이 상태를 막지만 #95 규칙의 경계라 직접 고정한다.
    b, _ = _building_case(prediction_source=None, max_deposit=200, deposit_p50=300.0)
    assert b.expected.source == "recent_median"
    (step,) = b.expected.steps
    assert step.deposit == 300.0
    assert b.expected.shown is None
    assert "예상 월세" not in b.reason.text
