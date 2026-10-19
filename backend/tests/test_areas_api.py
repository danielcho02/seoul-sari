"""S4 POST /v1/recommendations/areas: 계약, 페르소나 하드 필터, 빈 결과, 입력 검증, 보안."""

import copy
import json
import logging

import psycopg
import pytest
import s4_fixtures as fx
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from sari.api import areas
from sari.api.areas import CommuteData, get_commute_data
from sari.api.main import app
from sari.api.openapi import OPENAPI_PATH, render
from sari.commute.build import write_dong_walk
from sari.commute.calc import commute_minutes
from sari.db.migrate import ensure_login_role
from sari.recommend import FACTORS, connect_read_only

URL = "/v1/recommendations/areas"
GRAPH = fx.build_graph()
COMMUTE = CommuteData(GRAPH, fx.build_dong_walk(GRAPH))
HOUSING = {"apartment": "아파트", "officetel": "오피스텔", "rowhouse": "연립다세대",
           "detached": "단독다가구"}  # fmt: skip


@pytest.fixture
def client():
    app.dependency_overrides[get_commute_data] = lambda: COMMUTE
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


def _post(client, body):
    return client.post(URL, json=body)


# ── 계약 ───────────────────────────────────────────────────


def test_committed_openapi_matches_code():
    assert OPENAPI_PATH.read_text(encoding="utf-8") == render(), (
        "docs/api/openapi.json이 코드와 다르다: uv run python -m sari.api.openapi"
    )


def test_success_envelope_shape(api):
    res = _post(api, fx.P1)

    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"success", "data", "error", "meta"}
    assert body["success"] is True and body["error"] is None
    area = body["data"]["areas"][0]
    assert set(area) == {"rank", "adm_cd10", "name", "score", "breakdown", "rent", "commute",
                         "nearest_station", "amenity", "reason"}  # fmt: skip
    assert set(area["breakdown"]) == set(FACTORS)
    assert set(area["rent"]) >= {"median_rent", "median_deposit", "budget_fit_share", "n",
                                 "fallback", "source"}  # fmt: skip
    assert area["rent"]["source"] == "median"
    assert set(area["commute"]) == {"minutes", "transfers"}
    assert set(area["nearest_station"]) == {"id", "name", "lines", "walk_min", "far_from_station"}
    assert area["reason"]["source"] == "template" and area["reason"]["text"]
    meta = body["meta"]
    assert meta["rent_period"] == "2025-09~2026-08"
    assert meta["sources"]["conversion_rate"] == {"as_of": "2026-07", "stale": False,
                                                  "rate_pct": 5.8}  # fmt: skip
    assert meta["sources"]["rent"] and meta["sources"]["scores"]
    assert meta["empty_reason"] is None
    assert meta["candidates"] >= len(body["data"]["areas"])
    assert [a["rank"] for a in body["data"]["areas"]] == list(
        range(1, len(body["data"]["areas"]) + 1)
    )


# ── 페르소나: 하드 필터 100% ───────────────────────────────


def _expected_rent(adm_cd10, req):
    """기대 예산 안 비율과 대체 수준을 계약 목록에서 직접 센다(SQL과 독립)."""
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
    return level, len(rows), len(fit) / len(rows)


@pytest.mark.parametrize("name", ["P1", "P2", "P3"])
def test_persona_results_all_satisfy_hard_filters(api, name):
    req = fx.PERSONAS[name]
    dest = req["destination"]
    commutes = commute_minutes(GRAPH, dest["lat"], dest["lng"], COMMUTE.dongs)

    body = _post(api, req).json()
    areas = body["data"]["areas"]

    assert areas, f"{name}: 결과가 비었다"
    for a in areas:
        level, n, share = _expected_rent(a["adm_cd10"], req)
        assert a["rent"]["fallback"] == level
        assert a["rent"]["n"] == n
        assert a["rent"]["budget_fit_share"] == pytest.approx(share, abs=1e-4)
        assert share >= 0.2
        assert commutes[a["adm_cd10"]].minutes <= req["max_commute_min"]
    # 걸러진 동이 정말 조건을 못 맞추는지(빠뜨리지 않았는지)도 본다.
    returned = {a["adm_cd10"] for a in areas}
    passing = {
        code
        for code in fx.BY_CODE
        if _expected_rent(code, req)[2] >= 0.2 and commutes[code].minutes <= req["max_commute_min"]
    }
    assert body["meta"]["candidates"] == len(passing)
    assert returned <= passing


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


def test_housing_type_subset_counts_only_those_contracts(api):
    # 오피스텔만 고르면 동 표본이 30건 아래로 줄어 구(동이 하나뿐인 구는 서울) 값으로 대체된다.
    req = {**fx.P1, "limit": 20, "housing_types": ["officetel"]}

    areas = _post(api, req).json()["data"]["areas"]

    assert areas
    for a in areas:
        level, n, share = _expected_rent(a["adm_cd10"], req)
        assert (a["rent"]["fallback"], a["rent"]["n"]) == (level, n)
        assert a["rent"]["budget_fit_share"] == pytest.approx(share, abs=1e-4)
    assert {a["rent"]["fallback"] for a in areas} == {"gu", "seoul"}


@pytest.mark.parametrize("factor", FACTORS)
@pytest.mark.parametrize("name", ["P1", "P2", "P3"])
def test_raising_a_weight_never_lowers_top5_mean_of_that_factor(api, name, factor):
    def top5_mean(weights):
        areas = _post(api, {**fx.PERSONAS[name], "weights": weights}).json()["data"]["areas"][:5]
        return sum(a["breakdown"][factor] for a in areas) / len(areas)

    base = fx.PERSONAS[name]["weights"]
    raised = {**base, factor: min(100, base[factor] + 40)}
    # breakdown은 소수 첫째 자리로 반올림해 보여 주므로 그만큼 허용한다.
    assert top5_mean(raised) >= top5_mean(base) - 0.05


def test_limit_caps_results(api):
    assert len(_post(api, {**fx.P1, "limit": 2}).json()["data"]["areas"]) == 2


# ── 빈 결과 ───────────────────────────────────────────────

NOWON = {"lat": 37.6542, "lng": 127.0568}  # 합성 그래프의 어느 역·동에서도 멀다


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


def test_empty_db_reports_budget_reason(client, migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", migrated_db)

    body = _post(client, fx.P1).json()

    assert body["data"]["areas"] == []
    assert body["meta"]["empty_reason"] == "NO_AREA_IN_BOTH"  # 동도 없다
    assert body["meta"]["rent_period"] is None
    assert body["meta"]["sources"]["conversion_rate"] == {"as_of": None, "stale": True,
                                                          "rate_pct": None}  # fmt: skip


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
    ("weights.safety", 10, "weights.safety"),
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
    res = client.post(URL, content=raw, headers={"content-type": "application/json"})

    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unknown_route_and_method_are_enveloped(client):
    missing = client.get("/v1/nope")
    wrong = client.get(URL)

    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"
    assert wrong.status_code == 405 and wrong.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


# ── 오류 경로는 내부를 드러내지 않는다 ───────────────────────


def test_db_down_returns_503_envelope_without_details(client, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:secret@127.0.0.1:1/none")

    res = _post(client, fx.P1)

    assert res.status_code == 503
    body = res.json()
    assert body["error"]["code"] == "DB_UNAVAILABLE"
    assert "secret" not in res.text and "127.0.0.1" not in res.text


def test_unexpected_error_returns_500_envelope_without_details(api, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("internal detail /srv/secret")

    monkeypatch.setattr(areas, "fetch_area_facts", boom)

    res = _post(api, fx.P1)

    assert res.status_code == 500
    assert res.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "secret" not in res.text


def test_missing_commute_data_returns_503(monkeypatch, tmp_path):
    monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(tmp_path / "none.json"))
    get_commute_data.cache_clear()
    try:
        res = _post(TestClient(app), fx.P1)
    finally:
        get_commute_data.cache_clear()

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "COMMUTE_DATA_UNAVAILABLE"


# ── 콜드 스타트 파일 로드 ───────────────────────────────────


def _write_graph_files(tmp_path, sha=None):
    import hashlib

    graph_path = tmp_path / "commute_graph_v1.json"
    text = json.dumps(
        {
            "version": 1,
            "lines": [{"id": k, "name": k, "headway_min": v} for k, v in fx.HEADWAYS.items()],
            "stations": [
                {"id": i, "name": n, "lat": la, "lng": lo, "lines": ls}
                for i, n, la, lo, ls in fx.STATIONS
            ],  # fmt: skip
            "edges": [
                {"from": a, "to": b, "line": ln, "minutes": m, "km": km}
                for a, b, ln, m, km in fx.EDGES
            ],  # fmt: skip
        },
        ensure_ascii=False,
    )
    graph_path.write_text(text, encoding="utf-8")
    walk_path = tmp_path / "dong_station_walk_v1.json"
    real_sha = hashlib.sha256(text.encode()).hexdigest()
    points = {d.adm_cd10: (d.lat, d.lng) for d in fx.DONGS}
    write_dong_walk(walk_path, points, GRAPH, sha or real_sha)
    return graph_path, walk_path


def test_commute_files_load_at_cold_start(monkeypatch, tmp_path, seeded_dsn):
    graph_path, walk_path = _write_graph_files(tmp_path)
    monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(graph_path))
    monkeypatch.setenv("SARI_DONG_WALK", str(walk_path))
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    get_commute_data.cache_clear()
    try:
        res = _post(TestClient(app), fx.P1)
    finally:
        get_commute_data.cache_clear()

    assert res.status_code == 200 and res.json()["data"]["areas"]


def test_commute_files_from_different_builds_are_rejected(monkeypatch, tmp_path):
    graph_path, walk_path = _write_graph_files(tmp_path, sha="0" * 64)
    monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(graph_path))
    monkeypatch.setenv("SARI_DONG_WALK", str(walk_path))
    get_commute_data.cache_clear()
    try:
        res = _post(TestClient(app), fx.P1)
    finally:
        get_commute_data.cache_clear()

    assert res.status_code == 503


# ── 읽기 전용 DB 사용자 ───────────────────────────────────


def test_api_runs_as_read_only_user(client, seeded_dsn, monkeypatch):
    with psycopg.connect(seeded_dsn, autocommit=True) as conn:
        ensure_login_role(conn, "sari_api", "sari_read", "test-only-password")
    api_dsn = make_conninfo(seeded_dsn, user="sari_api", password="test-only-password")
    monkeypatch.setenv("DATABASE_URL", api_dsn)

    assert _post(client, fx.P1).status_code == 200


def test_request_connection_is_read_only(seeded_dsn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)  # 관리자 계정이어도 쓰기는 막힌다

    with connect_read_only() as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("DELETE FROM rent_stats")


# ── 로그: 지연시간과 결과 수만, 목적지는 남기지 않는다 ─────────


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
