"""S6b POST /v1/recommendations/buildings: 계약, 하드 필터, 통근 기준, 모자란 동 이유, 표본 수,
예상 월세(S7a), 입력 검증 422, 읽기 전용·인덱스, 로그.
"""

import copy
import logging
import socket

import psycopg
import pytest
import s4_fixtures as fx
import s6b_fixtures as bx
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from sari.api import buildings as api_buildings
from sari.api.areas import CommuteData, CommuteStore, get_commute_store
from sari.api.buildings import PredictionStore, get_prediction_store
from sari.api.main import app
from sari.api.openapi import OPENAPI_PATH
from sari.api.predictions import (
    COLUMNS,
    PREDICTIONS_FILE,
    load_predictions,
    parse_predictions,
    s7a_key,
)
from sari.api.schemas import AreaRequest, BuildingEnvelope, BuildingRequest, ErrorEnvelope
from sari.commute.calc import commute_minutes, dong_station_walk
from sari.db.migrate import ensure_login_role
from sari.recommend_buildings import (
    BUILDING_SQL,
    MIN_CANDIDATES,
    SMALL_SAMPLE,
    FunnelCounts,
    shortage_reason,
)

URL = "/v1/recommendations/buildings"
AREAS_URL = "/v1/recommendations/areas"
GRAPH = fx.build_graph()
COMMUTE = CommuteData(GRAPH, fx.build_dong_walk(GRAPH), bx.GRAPH_SHA)
TYPES = {"apartment": "아파트", "officetel": "오피스텔", "rowhouse": "연립다세대"}
NAMES = {v: k for k, v in TYPES.items()}


def body(persona="P1", dongs=(bx.CHEONGRYONG,), **changes):
    out = {**copy.deepcopy(fx.PERSONAS[persona]), "adm_cd10s": list(dongs)}
    out.update(changes)
    return out


@pytest.fixture(scope="module")
def seeded_dsn():
    from conftest import _create_database, _drop_database

    from sari.db.migrate import apply_migrations

    dsn = _create_database()
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        fx.seed(conn)
        bx.seed_buildings(conn)
    yield dsn
    _drop_database(dsn)


@pytest.fixture
def client():
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(COMMUTE)
    app.dependency_overrides[get_prediction_store] = lambda: PredictionStore()
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def api(client, seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.delenv("SARI_RENT_MODEL_DIR", raising=False)
    return client


def _contract(res):
    data = res.json()
    model = BuildingEnvelope if res.status_code == 200 else ErrorEnvelope
    assert model.model_validate(data).model_dump(mode="json") == data
    return res


def _post(client, payload):
    return _contract(client.post(URL, json=payload))


def _dong(res, code):
    return next(d for d in res.json()["data"]["dongs"] if d["adm_cd10"] == code)


def _building(res, code, key):
    return next(b for b in _dong(res, code)["buildings"] if b["building_id"] == key)


# ── 계약 ───────────────────────────────────────────────────


def test_request_reuses_the_s4_validator():
    # 복사가 아니라 상속: S4 검증 규칙이 바뀌면 S6b도 같이 바뀐다.
    assert issubclass(BuildingRequest, AreaRequest)
    assert set(AreaRequest.model_fields) < set(BuildingRequest.model_fields)
    assert BuildingRequest.model_config == AreaRequest.model_config


def test_contract_has_the_buildings_route_with_enveloped_errors():
    import json

    spec = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
    post = spec["paths"][URL]["post"]
    schemas = spec["components"]["schemas"]

    assert post["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/BuildingRequest"
    )
    assert {"200", "413", "422", "500", "503"} <= set(post["responses"])
    assert post["responses"]["422"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/ErrorEnvelope"
    )
    assert schemas["BuildingCommute"]["properties"]["basis"]["enum"] == ["building", "dong"]
    assert schemas["Expected"]["properties"]["source"]["enum"] == [
        "model", "baseline", "recent_median",
    ]  # fmt: skip
    assert schemas["BuildingRequest"]["properties"]["adm_cd10s"]["maxItems"] == 10


def test_success_envelope_shape(api):
    res = _post(api, body())

    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True and data["error"] is None
    (dong,) = data["data"]["dongs"]
    assert dong["adm_cd10"] == bx.CHEONGRYONG and dong["name"] == "관악구 청룡동"
    assert dong["candidates"] == len(dong["buildings"]) > 0
    first = dong["buildings"][0]
    assert first["rank"] == 1 and first["reason"]["source"] == "template"
    assert data["meta"]["rent_period"] == "2025-09~2026-08"
    assert data["meta"]["min_candidates"] == MIN_CANDIDATES
    assert data["meta"]["sources"]["rent_model"] is None


def test_dongs_come_back_in_request_order(api):
    order = [bx.SOGONG, bx.CHEONGRYONG, bx.DAEHAK]

    res = _post(api, body(dongs=order, max_commute_min=120))

    assert [d["adm_cd10"] for d in res.json()["data"]["dongs"]] == order


def test_buildings_are_ranked_by_score_within_each_dong(api):
    res = _post(api, body(dongs=[bx.CHEONGRYONG, bx.NAKSEONGDAE]))

    for dong in res.json()["data"]["dongs"]:
        scores = [b["score"] for b in dong["buildings"]]
        assert scores == sorted(scores, reverse=True)
        assert [b["rank"] for b in dong["buildings"]] == list(range(1, len(scores) + 1))


# ── 하드 필터: 페르소나 3개 × S4 상위 3개 동 ─────────────────────


def _check_hard_filters(dsn, req, res):
    budget = req["budget"]
    types = {TYPES[t] for t in req["housing_types"] if t in TYPES}
    with psycopg.connect(dsn) as conn:
        rows = conn.execute("SELECT building_key, adm_cd10 FROM building_dong").fetchall()
        banded = set(conn.execute("SELECT building_key, area_band FROM building_stats").fetchall())
    membership = set(rows)
    count = 0
    for dong in res.json()["data"]["dongs"]:
        assert dong["adm_cd10"] in req["adm_cd10s"]
        for b in dong["buildings"]:
            count += 1
            assert (b["building_id"], dong["adm_cd10"]) in membership
            assert bx.BY_KEY[b["building_id"]].htype in types
            assert TYPES[b["type"]] in types
            assert b["area_band"] == req["area_band"]
            assert (b["building_id"], req["area_band"]) in banded  # 응답 복사가 아니라 DB로 본다
            assert b["recent"]["median_rent"] <= budget["max_rent"]
            assert b["recent"]["median_deposit"] <= budget["max_deposit"]
            assert b["commute"]["minutes"] <= req["max_commute_min"]
            if req.get("min_build_year") is not None:
                assert b["build_year"] is not None
                assert b["build_year"] >= req["min_build_year"]
    return count


@pytest.mark.parametrize("name", ["P1", "P2", "P3"])
def test_persona_buildings_in_top3_areas_all_satisfy_hard_filters(api, seeded_dsn, name):
    areas = api.post(AREAS_URL, json=fx.PERSONAS[name]).json()["data"]["areas"][:3]
    req = body(name, [a["adm_cd10"] for a in areas])

    res = _post(api, req)

    assert res.status_code == 200
    assert _check_hard_filters(seeded_dsn, req, res) > 0
    assert (
        sum(d["candidates"] for d in res.json()["data"]["dongs"])
        == res.json()["meta"]["candidates"]
    )


def test_min_build_year_drops_older_and_unknown_years(api, seeded_dsn):
    req = body(min_build_year=2010)

    res = _post(api, req)

    keys = {b["building_id"] for b in _dong(res, bx.CHEONGRYONG)["buildings"]}
    assert bx.SAN_ROW.key not in keys  # 건축연도를 모른다
    assert not any(bx.BY_KEY[k].build_year in (1995, 2008) for k in keys)
    assert _check_hard_filters(seeded_dsn, req, res) > 0


def test_area_band_is_the_preferred_area_filter(api):
    res = _post(api, body(area_band="gt60", budget={"max_deposit": 100000, "max_rent": 1000}))

    dong = _dong(res, bx.CHEONGRYONG)
    # 칠빌라는 gt60 통계만 있다. 나머지는 le33·33to60만 있다.
    assert [b["building_id"] for b in dong["buildings"]] == ["1162059500100700000-row"]
    assert dong["funnel"]["area_band"] == 1


def test_housing_type_subset_returns_only_those_types(api):
    res = _post(api, body(housing_types=["officetel"]))

    dong = _dong(res, bx.CHEONGRYONG)
    assert {b["type"] for b in dong["buildings"]} == {"officetel"}
    assert dong["funnel"]["buildings"] == 2


def test_detached_only_request_has_no_building_candidates(api):
    res = _post(api, body(housing_types=["detached"]))

    dong = _dong(res, bx.CHEONGRYONG)
    assert dong["buildings"] == [] and dong["candidates"] == 0
    assert dong["shortage_reason"] == "NO_BUILDING_TYPE"
    assert dong["rent"] is not None  # 동 시세는 단독다가구로 보여 준다
    assert res.json()["meta"]["detached_dong_only"] is True


def test_limit_caps_buildings_per_dong_but_not_the_candidate_count(api):
    res = _post(api, body(limit=2))

    dong = _dong(res, bx.CHEONGRYONG)
    assert len(dong["buildings"]) == 2 and dong["candidates"] > 2


# ── 통근 기준: 좌표 건물은 building_station_walk로 새로 계산, 나머지는 동 대표점 ─────


def _building_commute(b):
    walk = dong_station_walk({b.key: b.point}, GRAPH.stations.values())[b.key]
    dest = fx.P1["destination"]
    return commute_minutes(GRAPH, dest["lat"], dest["lng"], {b.key: walk}).dongs[b.key]


def _dong_commute(code):
    dest = fx.P1["destination"]
    return commute_minutes(GRAPH, dest["lat"], dest["lng"], {code: COMMUTE.dongs[code]}).dongs[code]


def test_building_with_stored_coordinates_gets_its_own_commute(api):
    res = _post(api, body(dongs=[bx.DAEHAK]))

    got = _building(res, bx.DAEHAK, bx.SINLIM_APT.key)
    expected = _building_commute(bx.SINLIM_APT)
    dong = _dong_commute(bx.DAEHAK)
    assert got["commute"]["basis"] == "building"
    assert got["commute"]["minutes"] == round(expected.minutes)
    assert round(expected.minutes) < round(dong.minutes)  # 대표점보다 짧다(역 앞)
    assert got["station"]["basis"] == "building" and got["station"]["name"] == "신림"
    assert got["location"] == {"lat": 37.4836, "lng": 126.9302}
    assert got["amenity"]["basis"] == "building"
    assert got["amenity"]["counts"] == {"convenience_store": 3, "cafe": 7}


def test_building_without_coordinates_uses_the_dong_value_and_says_so(api):
    res = _post(api, body(dongs=[bx.DAEHAK]))

    row = _building(res, bx.DAEHAK, "1162073500100500000-row")  # 대학동 오빌라
    dong = _dong(res, bx.DAEHAK)
    assert row["location"] is None
    assert row["commute"]["basis"] == "dong" and row["station"]["basis"] == "dong"
    assert row["commute"]["minutes"] == dong["commute"]["minutes"]
    assert row["amenity"]["basis"] == "dong"
    assert "동 대표점 기준" in row["reason"]["text"]
    assert row["address"] == "서울특별시 관악구 대학동 50"


def test_commute_filter_uses_the_building_basis(api):
    limit = round(_building_commute(bx.SINLIM_APT).minutes) + 1
    assert round(_dong_commute(bx.DAEHAK).minutes) > limit  # 동 대표점 기준이면 탈락할 상한

    res = _post(api, body(dongs=[bx.DAEHAK], max_commute_min=max(limit, 10)))

    keys = [b["building_id"] for b in _dong(res, bx.DAEHAK)["buildings"]]
    assert keys == [bx.SINLIM_APT.key]


def test_stale_building_walks_fall_back_to_the_dong_and_are_logged(api, caplog):
    caplog.set_level(logging.WARNING)

    res = _post(api, body())

    got = _building(res, bx.CHEONGRYONG, bx.STALE_APT.key)
    assert got["location"] is not None  # 좌표는 보여 준다
    assert got["commute"]["basis"] == "dong"
    assert got["commute"]["minutes"] == _dong(res, bx.CHEONGRYONG)["commute"]["minutes"]
    assert any("그래프가 달라 동 기준" in r.getMessage() for r in caplog.records)
    # 좌표가 있는 건물에 "좌표가 없어"라고 쓰지 않는다(Python 리뷰 HIGH 1)
    assert "좌표가 없어" not in got["reason"]["text"]
    assert "역 거리와 통근시간은 동 대표점 기준" in got["reason"]["text"]


def test_building_with_coordinates_but_no_points_yet_is_dong_basis(api, caplog):
    # #51 이후 역 도보는 점수 행(building_score.graph_sha256)과 함께만 남는다. 점수 계산 전인
    # 좌표 건물은 통근·편의시설 모두 동 기준이고, 좌표는 보여 주며 경고 로그에 센다.
    caplog.set_level(logging.WARNING)

    res = _post(api, body())

    got = _building(res, bx.CHEONGRYONG, bx.NO_SCORE_APT.key)
    assert got["location"] is not None
    assert got["commute"]["basis"] == "dong" and got["station"]["basis"] == "dong"
    assert got["amenity"]["basis"] == "dong"
    assert got["amenity"]["counts"]["cafe"] == 20  # s4 dong_score
    assert "좌표가 없어" not in got["reason"]["text"]


def test_building_score_from_an_older_graph_is_not_used(api):
    # 적대 리뷰 X1 부수 효과: 건물 기준 점수도 같은 그래프 신선도로 거른다.
    res = _post(api, body())

    got = _building(res, bx.CHEONGRYONG, bx.STALE_APT.key)
    assert got["amenity"]["basis"] == "dong"
    assert got["amenity"]["counts"]["cafe"] == 20


def test_shared_beop_building_appears_in_each_candidate_dong(api):
    res = _post(api, body(dongs=[bx.CHEONGRYONG, bx.NAKSEONGDAE]))

    a = _building(res, bx.CHEONGRYONG, bx.SHARED_ROW.key)
    b = _building(res, bx.NAKSEONGDAE, bx.SHARED_ROW.key)
    assert a["commute"]["basis"] == b["commute"]["basis"] == "dong"
    assert a["commute"]["minutes"] == _dong(res, bx.CHEONGRYONG)["commute"]["minutes"]
    assert b["commute"]["minutes"] == _dong(res, bx.NAKSEONGDAE)["commute"]["minutes"]


def test_meta_counts_returned_buildings_by_commute_basis(api):
    res = _post(api, body())

    buildings = _dong(res, bx.CHEONGRYONG)["buildings"]
    meta = res.json()["meta"]["commute"]
    assert meta["building_basis"] == sum(b["commute"]["basis"] == "building" for b in buildings)
    assert meta["dong_basis"] == sum(b["commute"]["basis"] == "dong" for b in buildings)
    assert meta["building_basis"] > 0 and meta["dong_basis"] > 0


def test_no_graph_sha_means_every_building_is_dong_basis(client, seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    no_sha = CommuteData(GRAPH, COMMUTE.dongs)
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(no_sha)

    res = _post(client, body())

    assert res.json()["meta"]["commute"]["building_basis"] == 0


# ── 모자란 동: 후보 5개 미만이면 이유 코드 ───────────────────────


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        ((7, 6, 5, 5, 5), None),
        ((0, 0, 0, 0, 0), "FEW_BUILDINGS"),
        ((4, 4, 4, 4, 4), "FEW_BUILDINGS"),
        ((9, 4, 4, 4, 4), "FEW_IN_AREA_BAND"),
        ((9, 9, 3, 3, 3), "FEW_IN_BUDGET"),
        ((9, 9, 9, 2, 2), "FEW_IN_BUILD_YEAR"),
        ((9, 9, 9, 9, 4), "FEW_IN_COMMUTE"),
    ],
)
def test_shortage_reason_is_the_first_stage_below_the_minimum(counts, expected):
    assert shortage_reason(FunnelCounts(*counts), building_types=True) == expected


def test_shortage_reason_for_a_detached_only_request():
    assert shortage_reason(FunnelCounts(0, 0, 0, 0, 0), building_types=False) == "NO_BUILDING_TYPE"


@pytest.mark.parametrize(
    ("changes", "dong", "reason"),
    [
        ({}, bx.SAJIK, "FEW_BUILDINGS"),  # 건물이 없다
        ({"budget": {"max_deposit": 1000, "max_rent": 40}}, bx.CHEONGRYONG, "FEW_IN_BUDGET"),
        ({"min_build_year": 2016}, bx.CHEONGRYONG, "FEW_IN_BUILD_YEAR"),
        ({"max_commute_min": 10}, bx.DAEHAK, "FEW_IN_COMMUTE"),
        (
            {"area_band": "gt60", "budget": {"max_deposit": 100000, "max_rent": 1000}},
            bx.CHEONGRYONG,
            "FEW_IN_AREA_BAND",
        ),
        ({}, bx.CHEONGRYONG, None),
    ],
)
def test_dong_with_fewer_than_five_candidates_gets_a_reason(api, changes, dong, reason):
    res = _post(api, body(dongs=[dong], **{"max_commute_min": 120, **changes}))

    got = _dong(res, dong)
    assert got["shortage_reason"] == reason
    assert (got["candidates"] < MIN_CANDIDATES) == (reason is not None)
    funnel = got["funnel"]
    stages = ["buildings", "area_band", "budget", "build_year", "commute"]
    assert [funnel[s] for s in stages] == sorted((funnel[s] for s in stages), reverse=True)
    assert funnel["commute"] == got["candidates"]


# ── 표본 수와 동 시세 ─────────────────────────────────────────


def test_small_sample_buildings_show_the_count_next_to_the_dong_rent(api):
    res = _post(api, body())

    dong = _dong(res, bx.CHEONGRYONG)
    small = _building(res, bx.CHEONGRYONG, "1162059500100400000-off")  # 사오피스텔 n=3
    big = _building(res, bx.CHEONGRYONG, "1162059500100200000-apt")  # 이아파트 n=12
    assert small["recent"]["n"] == 3 and small["recent"]["small_sample"] is True
    assert big["recent"]["n"] == 12 and big["recent"]["small_sample"] is False
    assert SMALL_SAMPLE > 3
    rent = dong["rent"]
    assert rent is not None and rent["n"] > 0
    text = small["reason"]["text"]
    assert "3건" in text and f"{rent['median_rent']:g}만원" in text


def test_recent_values_come_from_building_stats(api):
    res = _post(api, body())

    got = _building(res, bx.CHEONGRYONG, "1162059500100300000-off")  # 삼오피스텔
    assert got["recent"] == {
        "median_rent": 44.0, "median_deposit": 640.0, "rent_p25": 39.0, "rent_p75": 49.0,
        "n": 6, "latest_contract": "2026-08-12", "small_sample": True,
    }  # fmt: skip
    assert got["area_m2"] == 21.5 and got["build_year"] == 2018
    assert got["name"] == "청룡동 삼오피스텔" and got["type"] == "officetel"


# ── 예상 월세: S7a 내보내기가 있으면 그 값, 없으면 최근 중앙값 ──────────


def test_without_an_s7a_export_expected_is_the_recent_median(api):
    res = _post(api, body())

    got = _building(res, bx.CHEONGRYONG, "1162059500100300000-off")
    assert got["expected"] == {
        "source": "recent_median",
        "steps": [{"deposit": 640.0, "rent": 44.0}],
        "shown": {"deposit": 640.0, "rent": 44.0},
    }


def _with_predictions(client, folder):
    store = PredictionStore(load_predictions(folder))
    app.dependency_overrides[get_prediction_store] = lambda: store


def test_s7a_export_is_used_when_present(api, tmp_path):
    apt = bx.BY_KEY["1162059500100100000-apt"]  # 청룡동 일아파트
    folder = bx.write_predictions(tmp_path, bx.prediction_rows(apt, "le33", "model"))
    _with_predictions(api, folder)

    res = _post(api, body())

    got = _building(res, bx.CHEONGRYONG, apt.key)
    assert got["expected"]["source"] == "model"
    steps = got["expected"]["steps"]
    assert [s["deposit"] for s in steps] == list(bx.DEPOSIT_STEPS)
    assert [s["rent"] for s in steps] == sorted((s["rent"] for s in steps), reverse=True)
    assert res.json()["meta"]["sources"]["rent_model"] == {
        "as_of": "2026-10-19",
        "base_date": "2026-08-31",
    }
    other = _building(res, bx.CHEONGRYONG, "1162059500100300000-off")
    assert other["expected"]["source"] == "recent_median"  # 예측 행이 없는 건물
    assert "예상 월세" in got["reason"]["text"]


def test_legacy_export_from_env_matches_general_lots_only(api, tmp_path, monkeypatch):
    rows = [
        "1162059500-0010-0000-아파트,1162059500,아파트,le33,500,63,baseline",
        "1162059500-0010-0000-연립다세대,1162059500,연립다세대,le33,500,75,model",
    ]
    monkeypatch.setenv("SARI_RENT_MODEL_DIR", str(bx.write_predictions(tmp_path, rows)))

    res = _post(api, body())

    assert res.json()["meta"]["sources"]["rent_model_status"] == "ok"
    apt = _building(res, bx.CHEONGRYONG, "1162059500100100000-apt")
    assert apt["expected"]["source"] == "baseline"
    assert apt["expected"]["steps"] == [{"deposit": 500, "rent": 63}]
    san = _building(res, bx.CHEONGRYONG, bx.SAN_ROW.key)
    assert san["expected"]["source"] == "recent_median"


def test_s7a_prediction_for_another_band_is_not_used(api, tmp_path):
    apt = bx.BY_KEY["1162059500100100000-apt"]
    _with_predictions(api, bx.write_predictions(tmp_path, bx.prediction_rows(apt, "33to60")))

    res = _post(api, body())  # P1은 le33

    assert _building(res, bx.CHEONGRYONG, apt.key)["expected"]["source"] == "recent_median"


def test_s7a_prediction_is_attached_only_to_the_correct_san_lot(api, tmp_path):
    rows = bx.prediction_rows(bx.SAN_ROW)
    general_key = bx.SAN_ROW.key[:10] + "1" + bx.SAN_ROW.key[11:]
    general_rows = [row.replace(bx.SAN_ROW.key, general_key) for row in rows]

    _with_predictions(
        api,
        bx.write_predictions(tmp_path / "general", general_rows),
    )

    res = _post(api, body())
    got = _building(res, bx.CHEONGRYONG, bx.SAN_ROW.key)
    assert got["expected"]["source"] == "recent_median"

    _with_predictions(
        api,
        bx.write_predictions(tmp_path / "san", rows),
    )

    res = _post(api, body())
    got = _building(res, bx.CHEONGRYONG, bx.SAN_ROW.key)
    assert got["expected"]["source"] == "model"


def test_s7a_key_matches_the_model_export_key():
    model = pytest.importorskip("sari.model.dataset")
    rent_model = pytest.importorskip("sari.model.rent_model")

    assert s7a_key("1162059500", False, 12, 3, "아파트") == model.building_key(
        "1162059500", "0012", "0003", "아파트", "1"
    )
    assert s7a_key("1162059500", True, 12, 3, "아파트") == model.building_key(
        "1162059500", "0012", "0003", "아파트", "2"
    )
    # 열 이름으로 읽는다: API가 쓰는 열은 모델 내보내기 열의 부분집합이어야 한다(7열·9열 모두).
    assert set(COLUMNS) <= set(rent_model.EXPORT_COLUMNS)


def test_prediction_file_from_env_loads_once(client, seeded_dsn, monkeypatch, tmp_path):
    apt = bx.BY_KEY["1162059500100100000-apt"]
    folder = bx.write_predictions(tmp_path, bx.prediction_rows(apt))
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.setenv("SARI_RENT_MODEL_DIR", str(folder))
    store = PredictionStore()
    app.dependency_overrides[get_prediction_store] = lambda: store

    first = _post(client, body())
    (folder / PREDICTIONS_FILE).unlink()  # 처음 읽은 값을 다시 쓴다
    second = _post(client, body())

    for res in (first, second):
        assert _building(res, bx.CHEONGRYONG, apt.key)["expected"]["source"] == "model"


@pytest.mark.parametrize("damage", ["sha", "header", "source", "number", "missing"])
def test_broken_s7a_export_falls_back_to_the_median_and_is_logged(
    client, seeded_dsn, monkeypatch, tmp_path, caplog, damage
):
    apt = bx.BY_KEY["1162059500100100000-apt"]
    rows = bx.prediction_rows(apt)
    header = bx.HEADER
    if damage == "header":
        header = header.replace("rent_pred_man", "rent")
    if damage == "source":
        rows[0] = rows[0].replace(",model", ",magic")
    if damage == "number":
        rows[0] = rows[0].replace(",500,", ",abc,")
    folder = bx.write_predictions(tmp_path, rows, header)
    if damage == "sha":
        (folder / PREDICTIONS_FILE).write_text(bx.HEADER + "\n", encoding="utf-8")
    if damage == "missing":
        folder = tmp_path / "none"
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.setenv("SARI_RENT_MODEL_DIR", str(folder))
    app.dependency_overrides[get_prediction_store] = lambda: PredictionStore()
    caplog.set_level(logging.ERROR)

    res = _post(client, body())

    assert res.status_code == 200
    assert _building(res, bx.CHEONGRYONG, apt.key)["expected"]["source"] == "recent_median"
    assert res.json()["meta"]["sources"]["rent_model"] is None
    assert res.json()["meta"]["sources"]["rent_model_status"] == "unavailable"
    assert any("rent model load failed" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    "bad_row",
    [
        "k,1162059500,아파트,le33,500,60",  # 열 수
        "k,1162059500,아파트,le33,500,-1,model",  # 음수
        "k,1162059500,아파트,le33,500,inf,model",  # 무한
        "k,1162059500,아파트,huge,500,60,model",  # 모르는 구간
    ],
)
def test_prediction_parser_rejects_the_whole_file_on_a_bad_row(bad_row):
    good = "k,1162059500,아파트,le33,1000,55,model"

    with pytest.raises(ValueError):
        parse_predictions(f"{bx.HEADER}\n{good}\n{bad_row}\n".encode())


def test_prediction_parser_rejects_mixed_sources_for_one_building_band():
    rows = ["k,b,아파트,le33,500,60,model", "k,b,아파트,le33,1000,55,baseline"]

    with pytest.raises(ValueError, match="source"):
        parse_predictions("\n".join([bx.HEADER, *rows]).encode())


@pytest.mark.parametrize("legacy_first", [True, False])
def test_prediction_parser_prefers_pnu_per_band_even_if_all_its_steps_are_hidden(legacy_first):
    pnu = "1162059500100120003-off"
    legacy = "1162059500-0012-0003-오피스텔"
    old_rows = [f"{legacy},{band},500,60,baseline,False" for band in ("le33", "33to60", "gt60")]
    new_rows = [f"{pnu},le33,1000,41,model,False", f"{pnu},33to60,500,0,model,True"]
    rows = old_rows + new_rows if legacy_first else new_rows + old_rows
    header = "building_key,area_band,deposit_man,rent_pred_man,source,extrapolated"

    got = parse_predictions("\n".join([header, *rows]).encode())

    assert set(got) == {(pnu, "le33"), (pnu, "gt60")}
    assert got[pnu, "le33"].source == "model"
    assert got[pnu, "le33"].steps == ((1000, 41),)
    assert got[pnu, "gt60"].source == "baseline"
    assert got[pnu, "gt60"].steps == ((500, 60),)


def test_prediction_parser_sorts_steps_by_deposit():
    rows = ["k,b,아파트,le33,1000,55,model", "k,b,아파트,le33,500,60,model"]

    got = parse_predictions("\n".join([bx.HEADER, *rows]).encode())

    assert got[("k", "le33")].steps == ((500.0, 60.0), (1000.0, 55.0))


# ── 입력 검증: 봉투 422 ──────────────────────────────────────

INVALID = [
    ("adm_cd10s", [f"11620{i:05d}" for i in range(11)], "adm_cd10s"),  # 11개
    ("adm_cd10s", [], "adm_cd10s"),
    ("adm_cd10s", [bx.CHEONGRYONG, bx.CHEONGRYONG], "adm_cd10s"),
    ("adm_cd10s", ["2611051500"], "adm_cd10s.0"),  # 서울 밖
    ("adm_cd10s", ["11620595"], "adm_cd10s.0"),  # 8자리
    ("adm_cd10s", [1162059500], "adm_cd10s.0"),  # 숫자
    ("adm_cd10s", None, "adm_cd10s"),
    ("adm_cd10s", "1162059500", "adm_cd10s"),
    ("min_build_year", 1800, "min_build_year"),
    ("min_build_year", "2010", "min_build_year"),
    ("min_build_year", 2010.5, "min_build_year"),
    ("limit", 21, "limit"),  # S4 규칙 그대로
    ("budget", {"max_deposit": 1000, "max_rent": -1}, "budget.max_rent"),
    ("area_band", "33_60", "area_band"),
    ("unknown", 1, "unknown"),
]


@pytest.mark.parametrize(("key", "value", "field"), INVALID)
def test_invalid_input_returns_enveloped_422(client, key, value, field):
    res = _post(client, body(**{key: value}))

    assert res.status_code == 422
    data = res.json()
    assert data["success"] is False and data["data"] is None and data["meta"] is None
    assert data["error"]["code"] == "VALIDATION_ERROR"
    assert field in data["error"]["fields"]


def test_missing_target_dongs_is_422(client):
    req = body()
    del req["adm_cd10s"]

    res = _post(client, req)

    assert res.status_code == 422 and "adm_cd10s" in res.json()["error"]["fields"]


def test_unknown_but_well_formed_dong_code_is_422_with_its_position(api):
    res = _post(api, body(dongs=[bx.CHEONGRYONG, "1199999999", "1100000000"]))

    assert res.status_code == 422
    assert res.json()["error"] == {
        "code": "VALIDATION_ERROR",
        "message": "입력값을 확인해 주세요.",
        "fields": ["adm_cd10s.1", "adm_cd10s.2"],
    }


def test_invalid_input_never_opens_a_db_connection(client, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("검증 실패인데 DB에 접속했다")

    monkeypatch.setattr(psycopg, "connect", boom)

    assert _post(client, body(adm_cd10s=[])).status_code == 422


def test_missing_rent_data_is_503(client, migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    with psycopg.connect(migrated_db) as conn:
        conn.execute(
            "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom,"
            " rep_point, code_base_date) VALUES ('1162059500', '11620595', '11620', '관악구',"
            " '청룡동', ST_Multi(ST_MakeEnvelope(126.94, 37.47, 126.96, 37.49, 4326)),"
            " ST_SetSRID(ST_MakePoint(126.95, 37.479), 4326), DATE '2026-07-01')"
        )

    res = _post(client, body())

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "RENT_DATA_UNAVAILABLE"


def test_db_down_returns_503_envelope(client, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")

    res = _post(client, body())

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "DB_UNAVAILABLE"


# ── 읽기 전용·인덱스·외부 호출 없음 ─────────────────────────────


def test_api_answers_as_the_read_only_user(client, seeded_dsn, monkeypatch):
    with psycopg.connect(seeded_dsn, autocommit=True) as conn:
        ensure_login_role(conn, "sari_api", "sari_read", "test-only-password")
    monkeypatch.setenv(
        "DATABASE_URL", make_conninfo(seeded_dsn, user="sari_api", password="test-only-password")
    )

    res = _post(client, body(dongs=[bx.CHEONGRYONG, bx.DAEHAK]))

    assert res.status_code == 200 and res.json()["meta"]["candidates"] > 0


def test_building_query_reads_target_dongs_from_the_covering_index(seeded_dsn):
    # S6a 리뷰 MEDIUM 7: (adm_cd10, building_key) 인덱스만 읽고 building_dong 힙은 읽지 않는다.
    with psycopg.connect(seeded_dsn) as conn:
        cols = conn.execute("SELECT pg_get_indexdef('building_dong_adm_idx'::regclass)").fetchone()
        conn.execute("SET enable_seqscan = off")
        conn.execute("SET enable_bitmapscan = off")
        params = {
            "dongs": [bx.CHEONGRYONG, bx.DAEHAK],
            "types": ["아파트", "오피스텔", "연립다세대"],
            "band": "le33",
            "sha": bx.GRAPH_SHA,
        }
        plan = "\n".join(r[0] for r in conn.execute("EXPLAIN " + BUILDING_SQL, params).fetchall())

    assert cols is not None and cols[0].endswith("(adm_cd10, building_key)")
    assert "Index Only Scan using building_dong_adm_idx" in plan


def test_request_makes_no_outbound_network_call(api, monkeypatch):
    # 데이터 규칙 1·7: 요청 중에 카카오·VWorld·data.go.kr 등 외부를 부르지 않는다. 파이썬 소켓
    # 연결을 막는다(DB는 libpq가 C에서 연결하므로 영향이 없다).
    def blocked(*a, **k):
        raise AssertionError("요청 처리 중 외부 연결")

    with api:
        with monkeypatch.context() as patch:
            patch.setattr(socket.socket, "connect", blocked)
            patch.setattr(socket, "create_connection", blocked)

            assert _post(api, body(dongs=[bx.CHEONGRYONG, bx.DAEHAK])).status_code == 200


# ── 로그: 지연시간과 결과 수만 ──────────────────────────────────


def test_logs_never_contain_destination(api, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    req = body(destination={"lat": 37.48123, "lng": 126.95271})

    _post(api, req)
    _post(api, {**req, "limit": 99})
    monkeypatch.setattr(api_buildings, "fetch_building_rows", lambda *a, **k: 1 / 0)
    assert _post(api, req).status_code == 500

    text = "\n".join(f"{r.getMessage()} {r.exc_text or ''} {r.args!r}" for r in caplog.records)
    assert "37.48" not in text and "126.95" not in text
    ok = [r.getMessage() for r in caplog.records if "buildings ok" in r.getMessage()]
    assert ok and "latency_ms=" in ok[0] and "results=" in ok[0]


# ── 보안 리뷰 MEDIUM 1·LOW 2: 깨진 예측 파일이 요청마다 다시 읽히지 않는다 ─────


def _broken_folder(tmp_path):
    apt = bx.BY_KEY["1162059500100100000-apt"]
    folder = bx.write_predictions(tmp_path, bx.prediction_rows(apt))
    (folder / PREDICTIONS_FILE).write_text(bx.HEADER + "\n", encoding="utf-8")  # sha 불일치
    return folder


def test_prediction_load_failure_is_remembered_until_the_retry_interval(monkeypatch, tmp_path):
    from sari.api import predictions as pred_mod

    monkeypatch.setenv("SARI_RENT_MODEL_DIR", str(_broken_folder(tmp_path)))
    calls = []
    real = pred_mod.read_file

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(pred_mod, "read_file", counting)
    now = [1000.0]
    store = PredictionStore(clock=lambda: now[0])

    assert store.get() is None and store.get() is None
    assert len(calls) == 1  # 두 번째 요청은 파일을 읽지 않는다
    now[0] += api_buildings.PREDICTION_RETRY_S + 1
    assert store.get() is None
    assert len(calls) == 2  # 재시도 간격이 지나면 다시 읽는다


def test_oversized_prediction_file_is_refused_before_reading(monkeypatch, tmp_path, caplog):
    from sari.api import predictions as pred_mod

    apt = bx.BY_KEY["1162059500100100000-apt"]
    folder = bx.write_predictions(tmp_path, bx.prediction_rows(apt))
    monkeypatch.setattr(pred_mod, "MAX_PREDICTIONS_BYTES", 10)
    monkeypatch.setenv("SARI_RENT_MODEL_DIR", str(folder))
    caplog.set_level(logging.ERROR)

    assert PredictionStore().get() is None
    assert any("rent model load failed" in r.getMessage() for r in caplog.records)


def test_csv_module_error_falls_back_instead_of_500(monkeypatch, tmp_path):
    import csv

    from sari.api import predictions as pred_mod

    apt = bx.BY_KEY["1162059500100100000-apt"]
    monkeypatch.setenv(
        "SARI_RENT_MODEL_DIR", str(bx.write_predictions(tmp_path, bx.prediction_rows(apt)))
    )

    def boom(*a, **k):
        raise csv.Error("field larger than field limit")

    monkeypatch.setattr(pred_mod, "parse_predictions", boom)

    assert PredictionStore().get() is None


# ── Python 리뷰 MEDIUM 4·5 ─────────────────────────────────────


def test_budget_boundary_is_inclusive(api):
    office = "1162059500100400000-off"  # 사오피스텔: 월세 48, 보증금 800

    at = _post(api, body(budget={"max_deposit": 800, "max_rent": 48}))
    below = _post(api, body(budget={"max_deposit": 800, "max_rent": 47}))
    dep_below = _post(api, body(budget={"max_deposit": 799, "max_rent": 48}))

    assert office in {b["building_id"] for b in _dong(at, bx.CHEONGRYONG)["buildings"]}
    assert office not in {b["building_id"] for b in _dong(below, bx.CHEONGRYONG)["buildings"]}
    assert office not in {b["building_id"] for b in _dong(dep_below, bx.CHEONGRYONG)["buildings"]}


def test_commute_boundary_uses_the_unrounded_minutes(api):
    import math

    apt = bx.BY_KEY["1162073500100100000-apt"]  # 대학동 일아파트(좌표, 걸어서 약 30분)
    minutes = _building_commute(apt).minutes
    assert minutes != int(minutes)

    def keys(limit):
        res = _post(api, body(dongs=[bx.DAEHAK], max_commute_min=limit))
        return {b["building_id"] for b in _dong(res, bx.DAEHAK)["buildings"]}

    assert apt.key in keys(math.ceil(minutes))
    assert apt.key not in keys(math.floor(minutes))  # 반올림하면 같아 보여도 상한 밖이다


def test_dong_missing_from_commute_data_is_logged(client, seeded_dsn, monkeypatch, caplog):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    partial = CommuteData(
        GRAPH, {k: v for k, v in COMMUTE.dongs.items() if k != bx.DAEHAK}, bx.GRAPH_SHA
    )
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(partial)
    caplog.set_level(logging.WARNING)

    res = _post(client, body(dongs=[bx.DAEHAK], max_commute_min=120))

    dong = _dong(res, bx.DAEHAK)
    assert dong["commute"] is None
    # 동 기준 건물은 통근을 못 재 빠지고, 좌표 건물만 남는다
    assert {b["commute"]["basis"] for b in dong["buildings"]} == {"building"}
    assert any("통근 데이터에 없는 행정동 1개" in r.getMessage() for r in caplog.records)


def test_shared_building_is_counted_once_in_the_cost_percentile(api):
    one = _post(api, body(dongs=[bx.CHEONGRYONG]))
    both = _post(api, body(dongs=[bx.CHEONGRYONG, bx.NAKSEONGDAE]))

    def cost(res, code):
        return {b["building_id"]: b["breakdown"]["cost"] for b in _dong(res, code)["buildings"]}

    shared_a = cost(both, bx.CHEONGRYONG)[bx.SHARED_ROW.key]
    shared_b = cost(both, bx.NAKSEONGDAE)[bx.SHARED_ROW.key]
    assert shared_a == shared_b  # 같은 건물 = 같은 주거비 백분위
    # 공유 건물 하나를 두 번 세면 다른 건물의 백분위가 한쪽으로 밀린다. 한 번만 세면
    # 주거비 백분위의 평균(서로 다른 건물 기준)이 정확히 50이다.
    seen = {}
    for code in (bx.CHEONGRYONG, bx.NAKSEONGDAE):
        for b in _dong(both, code)["buildings"]:
            seen[b["building_id"]] = b["breakdown"]["cost"]
    assert len(seen) == both.json()["meta"]["candidates"] - 1
    assert abs(sum(seen.values()) / len(seen) - 50) < 0.1
    assert one.status_code == 200


# ── 적대 리뷰 X2: S7a 내보내기 9열(#51)과 extrapolated ───────────────────

HEADER9 = bx.HEADER + ",extrapolated,baseline_level"


def test_nine_column_export_is_read_by_column_name_and_skips_extrapolated_steps(api, tmp_path):
    apt = bx.BY_KEY["1162059500100100000-apt"]
    rows = [f"{r},False," for r in bx.prediction_rows(apt)]
    rows[-1] = rows[-1].rsplit(",", 3)[0].rsplit(",", 1)[0] + ",0.0,model,True,"  # 0으로 잘림
    _with_predictions(api, bx.write_predictions(tmp_path, rows, HEADER9))

    res = _post(api, body())

    got = _building(res, bx.CHEONGRYONG, apt.key)
    assert got["expected"]["source"] == "model"
    deposits = [s["deposit"] for s in got["expected"]["steps"]]
    assert deposits == list(bx.DEPOSIT_STEPS[:-1])  # 0만원으로 보이지 않는다
    assert all(s["rent"] > 0 for s in got["expected"]["steps"])


def test_columns_may_come_in_any_order():
    rows = ["model,le33,1000,55,k", "model,le33,500,60,k"]
    header = "source,area_band,deposit_man,rent_pred_man,building_key"

    got = parse_predictions("\n".join([header, *rows]).encode())

    assert got[("k", "le33")].steps == ((500.0, 60.0), (1000.0, 55.0))


def test_missing_required_column_rejects_the_file():
    with pytest.raises(ValueError, match="열"):
        parse_predictions(b"building_key,area_band,deposit_man,source\nk,le33,500,model\n")


def test_building_with_only_extrapolated_steps_falls_back_to_the_median():
    header = "building_key,area_band,deposit_man,rent_pred_man,source,extrapolated"

    got = parse_predictions(f"{header}\nk,le33,5000,0.0,model,True\n".encode())

    assert ("k", "le33") not in got


@pytest.mark.parametrize(("configured", "status"), [(False, "not_configured"), (True, "ok")])
def test_meta_reports_the_rent_model_status(
    client, seeded_dsn, monkeypatch, tmp_path, configured, status
):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    if configured:
        apt = bx.BY_KEY["1162059500100100000-apt"]
        monkeypatch.setenv(
            "SARI_RENT_MODEL_DIR", str(bx.write_predictions(tmp_path, bx.prediction_rows(apt)))
        )
    else:
        monkeypatch.delenv("SARI_RENT_MODEL_DIR", raising=False)
    app.dependency_overrides[get_prediction_store] = lambda: PredictionStore()

    res = _post(client, body())

    assert res.json()["meta"]["sources"]["rent_model_status"] == status
