"""S4 POST /v1/recommendations/areas: 계약, 페르소나 하드 필터, 빈 결과, 입력 검증, 보안."""

import copy
import dataclasses
import json
import logging
import math
import statistics
import time
from typing import get_args

import psycopg
import pytest
import s4_fixtures as fx
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from sari.api import areas
from sari.api.areas import CommuteData, CommuteStore, get_commute_store, split_minutes
from sari.api.errors import MAX_BODY_BYTES
from sari.api.main import app, handler
from sari.api.openapi import OPENAPI_PATH, render
from sari.api.schemas import AreaEnvelope, ErrorEnvelope, LineId
from sari.commute import build
from sari.commute.build import file_sha256, write_dong_walk
from sari.commute.calc import commute_minutes
from sari.commute.sources import FRONTEND_LINE_IDS
from sari.data.amenity import CATEGORIES
from sari.db.migrate import ensure_login_role
from sari.recommend import FACTORS, connect_read_only, fetch_area_facts

URL = "/v1/recommendations/areas"
GRAPH = fx.build_graph()
COMMUTE = CommuteData(GRAPH, fx.build_dong_walk(GRAPH))
HOUSING = {"apartment": "아파트", "officetel": "오피스텔", "rowhouse": "연립다세대",
           "detached": "단독다가구"}  # fmt: skip
RATE = {"le33": fx.CONVERSION["le30"], "33to60": fx.CONVERSION["30to60"]}
DAEHAK = {"lat": 37.4700, "lng": 126.9370}  # 1km 안에 역이 없는 목적지(대학동 대표점)
NOWON = {"lat": 37.6542, "lng": 127.0568}  # 합성 그래프의 어느 역·동에서도 멀다


@pytest.fixture
def client():
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(COMMUTE)
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture(scope="module")
def seeded_dsn():
    """모듈에서 한 번만 시드한다(읽기만 하는 테스트들)."""
    from conftest import _create_database, _drop_database

    from sari.db.migrate import apply_migrations

    dsn = _create_database()
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        fx.seed(conn)
    yield dsn
    _drop_database(dsn)


@pytest.fixture
def api(client, seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    return client


def _contract(res):
    """응답이 계약(docs/api/openapi.json을 만든 모델)과 필드·값까지 정확히 같은지 본다."""
    body = res.json()
    model = AreaEnvelope if res.status_code == 200 else ErrorEnvelope
    assert model.model_validate(body).model_dump(mode="json") == body
    return res


def _post(client, body):
    return _contract(client.post(URL, json=body))


# ── 계약 ───────────────────────────────────────────────────


def test_committed_openapi_matches_code():
    assert OPENAPI_PATH.read_text(encoding="utf-8") == render(), (
        "docs/api/openapi.json이 코드와 다르다: uv run python -m sari.api.openapi"
    )


def test_contract_spells_out_error_codes_and_non_null_fields():
    schemas = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))["components"]["schemas"]

    assert set(schemas["ErrorBody"]["properties"]["code"]["enum"]) == {
        "VALIDATION_ERROR", "NOT_FOUND", "METHOD_NOT_ALLOWED", "HTTP_ERROR", "DB_UNAVAILABLE",
        "COMMUTE_DATA_UNAVAILABLE", "RENT_DATA_UNAVAILABLE", "INTERNAL_ERROR",
    }  # fmt: skip
    assert "fields" in schemas["ErrorBody"]["required"]
    assert schemas["AreaMeta"]["properties"]["rent_period"]["type"] == "string"
    assert schemas["Sources"]["properties"]["rent"]["type"] == "string"
    assert {"commute", "empty_reason"} <= set(schemas["AreaMeta"]["required"])
    assert set(schemas["CommuteMeta"]["properties"]) == {
        "mode",
        "dest_far_from_station",
        "walk_only",
        "unreachable",
    }
    assert schemas["Commute"]["properties"]["mode"]["enum"] == ["subway", "walk_only"]
    assert "legs" in schemas["Commute"]["required"]
    assert {"WalkLeg", "RideLeg", "TransferLeg"} <= set(schemas)
    assert set(schemas["RideLeg"]["properties"]["line"]["enum"]) == FRONTEND_LINE_IDS


def test_line_id_enum_is_the_s2b_frontend_line_id_set():
    # 계약의 노선 열거값과 그래프 빌드가 쓰는 프런트 노선 id가 어긋나지 않게 묶는다.
    assert set(get_args(LineId)) == FRONTEND_LINE_IDS


@pytest.mark.parametrize(
    ("parts", "total", "expected"),
    [
        ([3.4, 1.4, 1.4, 2.8], 9, [4, 1, 1, 3]),  # 각자 반올림하면 합이 8이다
        ([12.4], 12, [12]),
        ([0.3, 0.3, 0.3], 1, [1, 0, 0]),
        ([5.5, 5.5], 11, [6, 5]),
    ],
)
def test_split_minutes_keeps_the_displayed_total(parts, total, expected):
    assert split_minutes(parts, total) == expected


def _check_legs(area):
    """경로 legs: 정수 분의 합 = commute.minutes, 노선은 프런트 id, 환승 leg 수 = transfers."""
    commute = area["commute"]
    legs = commute["legs"]
    assert sum(leg["minutes"] for leg in legs) == commute["minutes"]
    assert {leg["line"] for leg in legs if leg["mode"] == "ride"} <= FRONTEND_LINE_IDS
    if commute["mode"] == "walk_only":
        assert legs == [
            {"mode": "walk", "minutes": commute["minutes"], "to_station": None,
             "from_station": None}
        ]  # fmt: skip
        return
    assert legs[0]["mode"] == "walk" and legs[0]["to_station"]
    assert legs[-1]["mode"] == "walk" and legs[-1]["from_station"]
    assert any(leg["mode"] == "ride" for leg in legs)
    assert sum(leg["mode"] == "transfer" for leg in legs) == commute["transfers"]


def test_success_envelope_shape(api):
    res = _post(api, fx.P1)

    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"success", "data", "error", "meta"}
    assert body["success"] is True and body["error"] is None
    area = body["data"]["areas"][0]
    assert set(area) == {"rank", "adm_cd10", "name", "score", "breakdown", "rent", "commute",
                         "nearest_station", "amenity", "reason", "safety"}  # fmt: skip
    assert set(area["breakdown"]) == {*FACTORS, "safety"}
    assert area["rent"]["source"] == "median"
    assert set(area["commute"]) == {"minutes", "transfers", "mode", "legs"}
    assert set(area["nearest_station"]) == {"id", "name", "lines", "walk_min", "far_from_station"}
    assert area["reason"]["source"] == "template" and area["reason"]["text"]
    meta = body["meta"]
    assert meta["rent_period"] == "2025-09~2026-08"
    assert meta["sources"]["conversion_rate"] == {"as_of": "2026-07", "stale": False,
                                                  "rate_pct": 5.8}  # fmt: skip
    assert meta["sources"]["rent"] and meta["sources"]["scores"]
    assert meta["empty_reason"] is None
    assert meta["commute"]["mode"] == "subway" and meta["commute"]["dest_far_from_station"] is False
    walk_only = sum(a["commute"]["mode"] == "walk_only" for a in body["data"]["areas"])
    assert meta["commute"]["walk_only"] == walk_only
    assert meta["candidates"] >= len(body["data"]["areas"])
    assert [a["rank"] for a in body["data"]["areas"]] == list(
        range(1, len(body["data"]["areas"]) + 1)
    )


# ── 페르소나: 하드 필터 100% ───────────────────────────────


def _expected_rent(adm_cd10, req):
    """대체 수준·표본 수·예산 안 비율·중앙값을 계약 목록에서 직접 센다(SQL과 독립)."""
    types = {HOUSING[t] for t in req["housing_types"]}
    usable = [
        c
        for c in fx.CONTRACTS
        if c.rent_man > 0
        and fx.date(2025, 9, 1) <= c.contract_date <= fx.date(2026, 8, 31)
        and c.band == req["area_band"]
        and c.housing_type in types
    ]
    levels = [
        ("dong", [c for c in usable if c.beop_cd10 == fx.BY_CODE[adm_cd10].beop_cd10]),
        ("gu", [c for c in usable if c.beop_cd10[:5] == adm_cd10[:5]]),
        ("seoul", usable),
    ]
    level, rows = next((lv, rs) for lv, rs in levels if len(rs) >= 30 or lv == "seoul")
    fit = [c for c in rows if c.deposit_man <= req["budget"]["max_deposit"]
           and c.rent_man <= req["budget"]["max_rent"]]  # fmt: skip
    rate = RATE[req["area_band"]]
    median_rent = statistics.median(c.rent_man for c in rows)
    median_deposit = statistics.median(c.deposit_man for c in rows)
    return {
        "fallback": level,
        "n": len(rows),
        "budget_fit_share": len(fit) / len(rows),
        "median_rent": median_rent,
        "median_deposit": median_deposit,
        # 전환율로 환산한 중앙값: 월세 중앙값 + 보증금 중앙값 × 전환율 / 1200(사전 계산 표 기준)
        "median_converted_rent": median_rent + median_deposit * rate / 1200,
    }


@pytest.mark.parametrize("name", ["P1", "P2", "P3"])
def test_persona_results_all_satisfy_hard_filters(api, name):
    req = fx.PERSONAS[name]
    dest = req["destination"]
    commutes = commute_minutes(GRAPH, dest["lat"], dest["lng"], COMMUTE.dongs).dongs

    body = _post(api, req).json()
    areas = body["data"]["areas"]

    assert areas, f"{name}: 결과가 비었다"
    for a in areas:
        expected = _expected_rent(a["adm_cd10"], req)
        assert a["rent"]["fallback"] == expected["fallback"]
        assert a["rent"]["n"] == expected["n"]
        for key in ("budget_fit_share",):
            assert a["rent"][key] == pytest.approx(expected[key], abs=1e-4)
        for key in ("median_rent", "median_deposit", "median_converted_rent"):
            assert a["rent"][key] == pytest.approx(expected[key], abs=0.051)  # 소수 첫째 자리
        assert expected["budget_fit_share"] >= 0.2
        assert commutes[a["adm_cd10"]].minutes <= req["max_commute_min"]
        assert a["commute"]["mode"] == commutes[a["adm_cd10"]].mode
        _check_legs(a)
    assert any(a["commute"]["mode"] == "subway" for a in areas)  # 지하철 경로 legs도 검사된다
    # 걸러진 동이 정말 조건을 못 맞추는지(빠뜨리지 않았는지)도 본다.
    returned = {a["adm_cd10"] for a in areas}
    passing = {
        code
        for code in fx.BY_CODE
        if _expected_rent(code, req)["budget_fit_share"] >= 0.2
        and commutes[code].minutes <= req["max_commute_min"]
    }
    assert body["meta"]["candidates"] == len(passing)
    assert returned <= passing


def test_p2_uses_the_conversion_rate_of_its_area_band(api):
    meta = _post(api, fx.P2).json()["meta"]

    assert meta["sources"]["conversion_rate"] == {"as_of": "2026-07", "stale": False,
                                                  "rate_pct": 5.2}  # fmt: skip


def test_persona_p1_marks_thin_sample_and_far_station(api):
    req = {**fx.P1, "limit": 20}
    areas = {a["adm_cd10"]: a for a in _post(api, req).json()["data"]["areas"]}

    daehak = areas["1162073500"]
    assert daehak["rent"]["fallback"] == "gu"
    assert daehak["nearest_station"]["far_from_station"] is True
    assert "버스 이용 시 달라질 수 있습니다" in daehak["reason"]["text"]
    cheongryong = areas["1162059500"]
    assert cheongryong["nearest_station"] == {
        "id": "SNU", "name": "서울대입구", "lines": ["2"],
        "walk_min": cheongryong["nearest_station"]["walk_min"], "far_from_station": False,
    }  # fmt: skip
    assert cheongryong["name"] == "관악구 청룡동"
    assert cheongryong["amenity"] == {"convenience_store": 12, "cafe": 20}


def test_destination_without_nearby_station_is_visible(api):
    # 목적지 1km 안에 역이 없으면 모든 동이 도보만으로 계산된다. 결과와 meta가 그렇게 밝힌다.
    body = _post(api, {**fx.P1, "destination": DAEHAK, "limit": 20}).json()
    areas = body["data"]["areas"]

    assert areas
    assert {a["commute"]["mode"] for a in areas} == {"walk_only"}
    # 픽스처 12개 동 중 8개는 도보 상한을 넘어 빠진다(S2b 배치 값과도 맞춰 본다).
    assert body["meta"]["commute"] == {
        "mode": "subway", "dest_far_from_station": True, "walk_only": len(areas),
        "unreachable": 8,
    }  # fmt: skip
    assert commute_minutes(GRAPH, DAEHAK["lat"], DAEHAK["lng"], COMMUTE.dongs).unreachable == 8
    assert 8 + len(areas) <= len(fx.DONGS) == 12
    assert all("목적지까지 걸어서" in a["reason"]["text"] for a in areas)
    for a in areas:  # 도보만이면 walk leg 하나
        _check_legs(a)
        assert len(a["commute"]["legs"]) == 1


def test_unreachable_dongs_are_dropped_and_counted_in_meta(api, monkeypatch):
    # S2b는 지하철로 닿지 않고 도보도 상한을 넘는 동을 mode=unreachable(minutes=inf)로 낸다.
    # hard_filter가 빼므로 응답 mode는 subway|walk_only 그대로이고, 뺀 수는 meta에 싣는다.
    cut = "1162059500"  # 청룡동. P1 결과에 들어가는 동

    def with_unreachable(*args):
        batch = commute_minutes(*args)
        gone = dataclasses.replace(batch.dongs[cut], minutes=math.inf, mode="unreachable")
        return dataclasses.replace(batch, dongs={**batch.dongs, cut: gone}, unreachable=1)

    assert cut in {
        a["adm_cd10"] for a in _post(api, {**fx.P1, "limit": 20}).json()["data"]["areas"]
    }
    monkeypatch.setattr(areas, "commute_minutes", with_unreachable)

    body = _post(api, {**fx.P1, "limit": 20}).json()

    assert cut not in {a["adm_cd10"] for a in body["data"]["areas"]}
    assert body["meta"]["commute"]["unreachable"] == 1


def test_housing_type_subset_counts_only_those_contracts(api):
    # 오피스텔만 고르면 동 표본이 30건 아래로 줄어 구(동이 하나뿐인 구는 서울) 값으로 대체된다.
    req = {**fx.P1, "limit": 20, "housing_types": ["officetel"]}

    areas = _post(api, req).json()["data"]["areas"]

    assert areas
    for a in areas:
        expected = _expected_rent(a["adm_cd10"], req)
        assert (a["rent"]["fallback"], a["rent"]["n"]) == (expected["fallback"], expected["n"])
        assert a["rent"]["budget_fit_share"] == pytest.approx(
            expected["budget_fit_share"], abs=1e-4
        )
    assert {a["rent"]["fallback"] for a in areas} == {"gu", "seoul"}


@pytest.mark.parametrize("factor", FACTORS)
@pytest.mark.parametrize("name", ["P1", "P2", "P3"])
def test_raising_a_weight_never_lowers_top5_mean_of_that_factor(api, name, factor):
    def top5_mean(weights):
        areas = _post(api, {**fx.PERSONAS[name], "weights": weights}).json()["data"]["areas"][:5]
        # 모름(null)은 총점에 들어간 값 50으로 센다.
        used = [50.0 if (v := a["breakdown"][factor]) is None else v for a in areas]
        return sum(used) / len(used)

    base = fx.PERSONAS[name]["weights"]
    raised = {**base, factor: min(100, base[factor] + 40)}
    # breakdown은 소수 첫째 자리로 반올림해 보여 주므로 그만큼 허용한다.
    assert top5_mean(raised) >= top5_mean(base) - 0.05


def test_limit_caps_results(api):
    assert len(_post(api, {**fx.P1, "limit": 2}).json()["data"]["areas"]) == 2


# ── 월세 SQL: 표본 경계, S1b rent_stats와 같은 값 ─────────────


def test_min_sample_boundary_keeps_30_at_dong_and_moves_29_to_gu(seeded_dsn):
    with psycopg.connect(seeded_dsn) as conn:
        facts, _ = fetch_area_facts(conn, "le33", list(HOUSING.values()), 1000, 60)

    nakseongdae, sajik = facts["1162058500"].rent, facts["1111053000"].rent
    assert nakseongdae is not None and sajik is not None
    assert (nakseongdae.fallback, nakseongdae.n) == ("dong", 30)
    assert (sajik.fallback, sajik.n) == ("gu", 29 + 40)


@pytest.mark.parametrize("band", ["le33", "33to60", "gt60"])
@pytest.mark.parametrize(
    ("types", "mask"),
    [(list(HOUSING.values()), 15), (["오피스텔"], 2), (["아파트", "단독다가구"], 9)],
)
def test_medians_match_s1b_rent_stats_for_the_type_subset(seeded_dsn, band, types, mask):
    with psycopg.connect(seeded_dsn) as conn:
        stats = {
            code: (fallback, n, float(rent), float(deposit))
            for code, fallback, n, rent, deposit in conn.execute(
                "SELECT adm_cd10, fallback, n, rent_p50, deposit_p50 FROM rent_stats"
                " WHERE type_mask = %s AND area_band = %s",
                (mask, band),
            )
        }
        facts, _ = fetch_area_facts(conn, band, types, 1000, 60)

    got = {
        code: (f.rent.fallback, f.rent.n, f.rent.median_rent, f.rent.median_deposit)
        for code, f in facts.items()
        if f.rent is not None
    }
    assert got == stats


def test_medians_come_from_the_precomputed_table(migrated_db):
    # 요청마다 계약을 다시 집계하지 않는다(1M건에서 p95 800ms 초과). 표 값을 바꾸면 응답도 바뀐다.
    with psycopg.connect(migrated_db) as conn:
        fx.seed(conn)
        conn.execute(
            "UPDATE rent_stats SET rent_p50 = 999, deposit_p50 = 9999"
            " WHERE adm_cd10 = '1162059500' AND type_mask = 15 AND area_band = 'le33'"
        )
        facts, _ = fetch_area_facts(conn, "le33", list(HOUSING.values()), 1000, 60)

    rent = facts["1162059500"].rent
    assert rent is not None
    assert (rent.median_rent, rent.median_deposit) == (999, 9999)
    assert rent.median_converted_rent == pytest.approx(999 + 9999 * 5.8 / 1200)


def test_unknown_scores_and_counts_are_null_not_500_or_100(client, migrated_db, monkeypatch):
    # S3는 데이터가 없는 카테고리 개수를 null로, 계산 못 한 점수를 NULL로 둔다(모름).
    with psycopg.connect(migrated_db) as conn:
        fx.seed(conn)
        conn.execute(
            "UPDATE dong_score SET amenity_score = NULL,"
            """ amenity_counts = '{"convenience_store": null, "cafe": 20}'"""
        )
    monkeypatch.setenv("DATABASE_URL", migrated_db)

    res = _post(client, {**fx.P1, "limit": 20})

    assert res.status_code == 200
    body = res.json()
    areas = body["data"]["areas"]
    assert areas
    # 모든 후보의 생활편의 점수를 모르면 백분위는 100이 아니라 null이다.
    assert {a["breakdown"]["amenity"] for a in areas} == {None}
    no_row = {d.adm_cd10 for d in fx.DONGS if d.amenity is None}  # dong_score 행이 없다
    for a in areas:
        expected = (
            dict.fromkeys(CATEGORIES) if a["adm_cd10"] in no_row
            else {"convenience_store": None, "cafe": 20}
        )  # fmt: skip
        assert a["amenity"] == expected
    assert body["meta"]["scores_missing"] == len(areas)


def test_dong_without_score_row_gets_all_six_categories_as_null(seeded_dsn):
    # 소공동은 dong_score 행이 없다. 빈 {}가 아니라 6개 카테고리 모두 null(모름)이다.
    with psycopg.connect(seeded_dsn) as conn:
        facts, _ = fetch_area_facts(conn, "le33", list(HOUSING.values()), 100_000, 1_000)

    assert facts["1114052000"].amenity_counts == dict.fromkeys(CATEGORIES)
    assert facts["1162059500"].amenity_counts == {"convenience_store": 12, "cafe": 20}


def test_scores_missing_counts_returned_areas_with_any_unknown_score(api):
    body = _post(api, {**fx.P1, "limit": 20}).json()

    # S10b: breakdown.safety는 늘 있고 아직 null이다. scores_missing은 교통·생활편의만 센다.
    unknown = [
        a
        for a in body["data"]["areas"]
        if a["breakdown"]["station"] is None or a["breakdown"]["amenity"] is None
    ]
    assert body["meta"]["scores_missing"] == len(unknown)


# ── 빈 결과·데이터 없음 ─────────────────────────────────────


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"budget": {"max_deposit": 0, "max_rent": 1}}, "NO_AREA_IN_BUDGET"),
        ({"destination": NOWON, "max_commute_min": 10}, "NO_AREA_IN_COMMUTE"),
        (
            {
                "destination": NOWON,
                "max_commute_min": 10,
                "budget": {"max_deposit": 0, "max_rent": 1},
            },
            "NO_AREA_IN_BOTH",
        ),
    ],
)
def test_empty_result_is_200_with_reason_code(api, change, reason):
    res = _post(api, {**fx.P1, **change})

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"] == {"areas": []}
    assert body["meta"]["empty_reason"] == reason
    assert body["meta"]["candidates"] == 0
    # 목적지 근처에 역이 없어서 비었는지도 meta로 드러난다.
    far = change.get("destination") == NOWON
    assert body["meta"]["commute"]["dest_far_from_station"] is far


def test_missing_rent_data_is_503_not_an_empty_budget_result(client, migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", migrated_db)

    res = _post(client, fx.P1)

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "RENT_DATA_UNAVAILABLE"
    assert int(res.headers["retry-after"]) > 0


# ── 입력 검증: 20가지 모두 봉투 422, 500 없음 ────────────────


def _with(path, value):
    body = copy.deepcopy(fx.P1)
    *parents, last = path.split(".")
    target = body
    for p in parents:
        target = target[p]
    if value is _DROP:
        del target[last]
    else:
        target[last] = value
    return body


_DROP = object()
INVALID = [
    ("destination.lat", 35.1, "destination.lat"),  # 부산
    ("destination.lng", 127.5, "destination.lng"),
    ("destination.lat", "37.5", "destination.lat"),  # 문자열 숫자
    ("destination.lat", None, "destination.lat"),
    ("destination", _DROP, "destination"),
    ("budget.max_rent", -1, "budget.max_rent"),
    ("budget.max_rent", 60.5, "budget.max_rent"),
    ("budget.max_deposit", 10**9, "budget.max_deposit"),
    ("budget.max_rent", True, "budget.max_rent"),
    ("max_commute_min", 0, "max_commute_min"),
    ("max_commute_min", 1000, "max_commute_min"),
    ("mode", "bus", "mode"),  # D4: 지하철만
    ("weights", {"cost": 0, "commute": 0, "station": 0, "amenity": 0}, "weights"),
    ("weights.cost", -5, "weights.cost"),
    ("weights.cost", 101, "weights.cost"),
    ("area_band", "33_60", "area_band"),
    ("housing_types", [], "housing_types"),
    ("housing_types", ["officetel", "officetel"], "housing_types"),
    ("housing_types", ["castle"], "housing_types.0"),
    ("limit", 21, "limit"),
    ("extra_field", 1, "extra_field"),  # 모르는 필드
    ("weights.safety", 101, "weights.safety"),  # S10b: 0~100이면 받는다
    ("weights.bogus", 10, "weights.bogus"),  # 모르는 중요도 항목
]


@pytest.mark.parametrize(("path", "value", "field"), INVALID)
def test_invalid_input_returns_enveloped_422(client, path, value, field):
    res = _post(client, _with(path, value))

    assert res.status_code == 422
    body = res.json()
    assert body["success"] is False and body["data"] is None and body["meta"] is None
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert field in body["error"]["fields"]
    assert "detail" not in body


@pytest.mark.parametrize(
    "raw",
    [b"{not json", b"[]", b"null", b'{"destination": {"lat": NaN, "lng": 126.95}}'],
)
def test_malformed_body_returns_enveloped_422(client, raw):
    res = _contract(client.post(URL, content=raw, headers={"content-type": "application/json"}))

    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_broken_json_points_at_the_body():
    res = _contract(
        TestClient(app).post(
            URL, content=b"{not json", headers={"content-type": "application/json"}
        )
    )

    assert res.json()["error"]["fields"] == ["body"]


def test_validation_fields_are_capped(client):
    body = {**fx.P1, **{f"unknown_{i}": i for i in range(50)}}

    res = _post(client, body)

    assert res.status_code == 422
    assert 0 < len(res.json()["error"]["fields"]) <= 20


def test_invalid_input_never_opens_a_db_connection(client, monkeypatch):
    def no_db():
        raise AssertionError("검증 전에 DB에 접속했다")

    monkeypatch.setattr(areas, "connect_read_only", no_db)

    assert _post(client, _with("limit", 21)).status_code == 422


def test_unknown_route_and_method_are_enveloped(client):
    missing = _contract(client.get("/v1/nope"))
    wrong = _contract(client.get(URL))

    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"
    assert wrong.status_code == 405 and wrong.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert wrong.headers["allow"] == "POST"


OVERSIZED = b'{"pad": "' + b"x" * 6_000_000 + b'"}'  # 6MB: 모르는 키 수만 개로 메모리를 태우는 본문


def test_oversized_body_gets_413_before_parsing(client):
    start = time.perf_counter()
    res = _contract(
        client.post(URL, content=OVERSIZED, headers={"content-type": "application/json"})
    )

    assert res.status_code == 413
    assert res.json()["error"]["code"] == "HTTP_ERROR"
    assert time.perf_counter() - start < 1.0


def test_oversized_body_through_the_lambda_handler_gets_413():
    event = {**_lambda_event({}), "body": OVERSIZED.decode()}

    res = handler(event, None)

    assert res["statusCode"] == 413
    assert ErrorEnvelope.model_validate(json.loads(res["body"])).error.code == "HTTP_ERROR"


def test_body_at_the_cap_is_still_parsed(client):
    prefix = json.dumps({**fx.P1, "pad": ""})[:-2].encode()  # ..."pad": "  다음에 채운다
    body = prefix + b"x" * (MAX_BODY_BYTES - len(prefix) - 2) + b'"}'
    assert len(body) == MAX_BODY_BYTES

    res = _contract(client.post(URL, content=body, headers={"content-type": "application/json"}))

    assert res.status_code == 422  # 크기는 통과하고, 모르는 필드 pad로 검증에서 걸린다
    assert res.json()["error"]["fields"] == ["pad"]


def test_contract_documents_413(client):
    responses = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))["paths"][URL]["post"]
    assert "413" in responses["responses"]


def test_trailing_slash_is_not_redirected(client):
    res = _contract(client.post(URL + "/", json=fx.P1, follow_redirects=False))

    assert res.status_code == 404


# ── 오류 경로는 내부를 드러내지 않는다 ───────────────────────


def test_db_down_returns_503_envelope_without_details(client, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:secret@127.0.0.1:1/none")

    res = _post(client, fx.P1)

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "DB_UNAVAILABLE"
    assert int(res.headers["retry-after"]) > 0
    assert "secret" not in res.text and "127.0.0.1" not in res.text


def test_db_error_logs_only_the_sqlstate(api, caplog, monkeypatch):
    def cancel(*args, **kwargs):
        raise psycopg.errors.QueryCanceled("canceling statement near 37.48123")

    monkeypatch.setattr(areas, "fetch_area_facts", cancel)
    caplog.set_level(logging.INFO)

    res = _post(api, fx.P1)

    assert res.status_code == 503 and res.json()["error"]["code"] == "DB_UNAVAILABLE"
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "57014" in text and "37.48" not in text
    assert not [r for r in caplog.records if r.exc_info]


def test_unexpected_error_returns_500_envelope_without_details(api, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("internal detail /srv/secret")

    monkeypatch.setattr(areas, "fetch_area_facts", boom)

    res = _post(api, fx.P1)

    assert res.status_code == 500
    assert res.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "secret" not in res.text


def _lambda_event(body: dict) -> dict:
    return {
        "version": "2.0",
        "routeKey": f"POST {URL}",
        "rawPath": URL,
        "rawQueryString": "",
        "headers": {"host": "example.com", "content-type": "application/json"},
        "requestContext": {
            "http": {"method": "POST", "path": URL, "sourceIp": "1.1.1.1"},
            "stage": "$default",
        },
        "body": json.dumps(body),
        "isBase64Encoded": False,
    }


def test_error_outside_the_route_is_enveloped_and_not_logged_with_details(caplog):
    # 의존성에서 터진 예외: Starlette가 응답 뒤 다시 던지면 Mangum이 메시지·트레이스백을 남긴다.
    def broken_store():
        raise RuntimeError("목적지 37.48123,126.95271")

    app.dependency_overrides[get_commute_store] = broken_store
    caplog.set_level(logging.DEBUG)
    try:
        res = handler(_lambda_event(fx.P1), None)
    finally:
        app.dependency_overrides.clear()

    assert res["statusCode"] == 500
    body = json.loads(res["body"])
    assert ErrorEnvelope.model_validate(body).error.code == "INTERNAL_ERROR"
    assert not [r for r in caplog.records if r.exc_info]
    assert "37.48" not in "\n".join(r.getMessage() for r in caplog.records)


# ── 콜드 스타트 통근 데이터 로드 ─────────────────────────────


def _write_commute_files(tmp_path, *, points=None, sha=None, line_ids=None):
    """line_ids: 그래프 파일에서 노선 id를 바꿔 쓴다(예: 프런트 id가 아닌 "5호선")."""
    line_ids = line_ids or {}
    graph_path = tmp_path / "commute_graph_v1.json"
    graph = {
        "version": 1,
        "lines": [
            {"id": line_ids.get(k, k), "name": k, "headway_min": v} for k, v in fx.HEADWAYS.items()
        ],
        "stations": [
            {"id": i, "name": n, "lat": la, "lng": lo, "lines": [line_ids.get(x, x) for x in ls]}
            for i, n, la, lo, ls in fx.STATIONS
        ],  # fmt: skip
        "edges": [
            {"from": a, "to": b, "line": line_ids.get(ln, ln), "minutes": m, "km": km}
            for a, b, ln, m, km in fx.EDGES
        ],  # fmt: skip
    }
    graph_path.write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
    walk_path = tmp_path / "dong_station_walk_v1.json"
    points = points or {d.adm_cd10: (d.lat, d.lng) for d in fx.DONGS}
    write_dong_walk(walk_path, points, GRAPH, sha or file_sha256(graph_path))
    return graph_path, walk_path


@pytest.fixture
def cold(monkeypatch, seeded_dsn):
    """환경변수 또는 기존 기본 경로에서 처음 읽는 CommuteStore로 요청한다."""
    store = CommuteStore()
    app.dependency_overrides[get_commute_store] = lambda: store
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)

    def use(graph_path, walk_path, *, legacy=False):
        if legacy:
            monkeypatch.delenv("SARI_COMMUTE_GRAPH", raising=False)
            monkeypatch.delenv("SARI_DONG_WALK", raising=False)
            monkeypatch.setattr(build, "LEGACY_OUT", graph_path)
            monkeypatch.setattr(
                build, "DEFAULT_OUT", graph_path.parent / "missing" / graph_path.name
            )
        else:
            monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(graph_path))
            monkeypatch.setenv("SARI_DONG_WALK", str(walk_path))
        return _post(TestClient(app), fx.P1)

    yield use
    app.dependency_overrides.clear()


@pytest.mark.parametrize("legacy", [False, True])
def test_commute_files_load_at_cold_start(cold, tmp_path, legacy):
    res = cold(*_write_commute_files(tmp_path), legacy=legacy)

    assert res.status_code == 200 and res.json()["data"]["areas"]


def test_missing_commute_files_return_503(cold, tmp_path):
    res = cold(tmp_path / "none.json", tmp_path / "none_walk.json")

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "COMMUTE_DATA_UNAVAILABLE"


def test_commute_files_from_different_builds_are_rejected(cold, tmp_path):
    res = cold(*_write_commute_files(tmp_path, sha="0" * 64))

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "COMMUTE_DATA_UNAVAILABLE"


def test_walk_file_built_for_moved_rep_points_is_rejected(cold, tmp_path):
    points = {d.adm_cd10: (d.lat, d.lng) for d in fx.DONGS}
    points["1162059500"] = (37.4800, 126.9500)  # 청룡동 대표점을 옮긴 뒤의 파일

    res = cold(*_write_commute_files(tmp_path, points=points))

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "COMMUTE_DATA_UNAVAILABLE"


def test_graph_with_a_non_frontend_line_id_is_rejected(cold, tmp_path):
    # 빌드는 매핑 안 된 노선을 보고만 한다. 계약상 ride.line은 열거값이라 콜드 스타트에서 막는다.
    res = cold(*_write_commute_files(tmp_path, line_ids={"5": "5호선"}))

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "COMMUTE_DATA_UNAVAILABLE"


def test_cold_start_against_an_empty_db_returns_503(cold, migrated_db, monkeypatch, tmp_path):
    files = _write_commute_files(tmp_path)
    monkeypatch.setenv("DATABASE_URL", migrated_db)  # 마이그레이션만 한 DB: adm_dong이 비었다

    res = cold(*files)

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "COMMUTE_DATA_UNAVAILABLE"


def test_walk_file_with_wrong_shape_returns_503(cold, tmp_path):
    graph_path, walk_path = _write_commute_files(tmp_path)
    walk_path.write_text("[]", encoding="utf-8")

    res = cold(graph_path, walk_path)

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "COMMUTE_DATA_UNAVAILABLE"


def test_dongs_missing_from_commute_data_are_logged(api, caplog):
    partial = CommuteData(GRAPH, {k: v for k, v in COMMUTE.dongs.items() if k != "1114052000"})
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(partial)
    caplog.set_level(logging.WARNING)

    res = _post(api, fx.P1)

    assert res.status_code == 200
    assert any("통근 데이터에 없는 행정동 1개" in r.getMessage() for r in caplog.records)


# ── 읽기 전용 DB 사용자 ───────────────────────────────────


def test_api_cold_starts_and_answers_as_read_only_user(cold, seeded_dsn, monkeypatch, tmp_path):
    with psycopg.connect(seeded_dsn, autocommit=True) as conn:
        ensure_login_role(conn, "sari_api", "sari_read", "test-only-password")
    api_dsn = make_conninfo(seeded_dsn, user="sari_api", password="test-only-password")
    monkeypatch.setenv("DATABASE_URL", api_dsn)

    assert cold(*_write_commute_files(tmp_path)).status_code == 200


def test_request_connection_is_read_only(seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)  # 관리자 계정이어도 쓰기는 막힌다

    with connect_read_only() as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("DELETE FROM rent_stats")


def test_request_connection_has_a_statement_timeout(seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)

    with connect_read_only() as conn:
        row = conn.execute("SHOW statement_timeout").fetchone()

    assert row == ("5s",)


# ── 로그: 지연시간과 결과 수만, 목적지는 남기지 않는다 ─────────


def test_request_logs_are_emitted_at_info_level():
    # Lambda 루트 로거는 WARNING이라 sari 로거를 INFO로 두지 않으면 지연시간 로그가 사라진다.
    assert logging.getLogger("sari.api.areas").isEnabledFor(logging.INFO)


def test_logs_never_contain_destination(api, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    body = {**fx.P1, "destination": {"lat": 37.48123, "lng": 126.95271}}

    _post(api, body)
    _post(api, {**body, "limit": 99})  # 422
    monkeypatch.setattr(areas, "fetch_area_facts", lambda *a, **k: 1 / 0)
    _post(api, body)  # 500

    text = "\n".join(f"{r.getMessage()} {r.exc_text or ''} {r.args!r}" for r in caplog.records)
    assert "37.48" not in text and "126.95" not in text
    ok = [
        r for r in caplog.records if r.name == "sari.api.areas" and "latency_ms" in r.getMessage()
    ]
    assert ok and "results=" in ok[0].getMessage()
