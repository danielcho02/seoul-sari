"""#92 PRD 5.3 측정 코드: 부록 B 페르소나 3명 × 상위 3동, 동마다 예산 안 건물 후보 수.

고정 데이터(S4 행정동 12개 + S6b 건물)에서 후보 수를 손으로 센 값을 박는다. 건물 값(월세·보증금
중앙값)은 s6b_fixtures의 Bld 정의에서 읽는다. 면적 구간 33to60은 월세 +15, 보증금 ×1.5이고
예산 비교는 이하(<=)다. 상위 3동 자체는 S4 추천 엔진의 몫이라 API 응답과 맞는지로 확인한다.
"""

import dataclasses

import psycopg
import pytest
import s4_fixtures as fx
import s6b_fixtures as bx
from fastapi.testclient import TestClient

from sari.api.areas import CommuteData, CommuteStore, get_commute_store
from sari.api.main import app
from sari.eval import budget_candidates as bc
from sari.recommend_buildings import FunnelCounts

GRAPH = fx.build_graph()
COMMUTE = CommuteData(GRAPH, fx.build_dong_walk(GRAPH), bx.GRAPH_SHA)
SEOWON, CHEONGRYONG, NAKSEONGDAE = "1162064500", bx.CHEONGRYONG, bx.NAKSEONGDAE
SEOCHO1, SAJIK, JONGNO, CHUNGHYUN = "1165051000", bx.SAJIK, "1111061500", "1141056500"

# 손계산(건물, 면적 구간 통계, 예산 안, 건축연도, 통근). 건축연도 하한을 주지 않고 통근은 모두
# 상한 안이라 뒤 세 칸은 같다.
# 일반 건물은 동마다 7개이고 칠빌라는 gt60 통계만 있어 면적 구간 칸에서 빠진다. 육빌라는 월세가
# 동 월세 +25라 세 페르소나 모두 월세 상한을 넘는다. 나머지 5개는 예산 안이다.
#   P1(≤33㎡, 보증금 1000·월세 60): 서원동 5, 청룡동 5 + 특수 4(옛그래프·점수없는·공유빌라·
#       산빌라) = 9, 낙성대동 5 + 공유빌라(법정동이 낙성대동에도 걸친다) = 6
#   P2(33~60㎡, 3000·80): 청룡동 9, 낙성대동 6, 서초1동 5. 서초1동 사오피스텔은 월세가 65+15=80으로
#       상한과 같아 예산 안이다(이하).
#   P3(≤33㎡, 2000·70): 사직동은 건물이 없다. 종로1·2·3·4가동 5, 충현동 5
EXPECTED = {
    ("P1", SEOWON): FunnelCounts(7, 6, 5, 5, 5),
    ("P1", CHEONGRYONG): FunnelCounts(11, 10, 9, 9, 9),
    ("P1", NAKSEONGDAE): FunnelCounts(8, 7, 6, 6, 6),
    ("P2", CHEONGRYONG): FunnelCounts(11, 10, 9, 9, 9),
    ("P2", NAKSEONGDAE): FunnelCounts(8, 7, 6, 6, 6),
    ("P2", SEOCHO1): FunnelCounts(7, 6, 5, 5, 5),
    ("P3", SAJIK): FunnelCounts(0, 0, 0, 0, 0),
    ("P3", JONGNO): FunnelCounts(7, 6, 5, 5, 5),
    ("P3", CHUNGHYUN): FunnelCounts(7, 6, 5, 5, 5),
}


@pytest.fixture(scope="module")
def seeded_dsn():
    from conftest import _create_database, _drop_database

    from sari.db.migrate import apply_migrations

    dsn = _create_database()
    try:
        with psycopg.connect(dsn) as conn:
            apply_migrations(conn)
            fx.seed(conn)
            bx.seed_buildings(conn)
        yield dsn
    finally:
        _drop_database(dsn)


@pytest.fixture(scope="module")
def measured(seeded_dsn):
    with psycopg.connect(seeded_dsn) as conn:
        conn.read_only = True
        return [
            (persona, weights, bc.measure_persona(conn, COMMUTE, persona, weights))
            for persona, weights in bc.appendix_b(GRAPH)
        ]


def test_appendix_b_personas_use_plan_values_and_station_coordinates():
    got = {p.id: (p, w) for p, w in bc.appendix_b(GRAPH)}

    assert list(got) == ["P1", "P2", "P3"]
    seoul_univ, gangnam, gwanghwamun = (got[i][0] for i in ("P1", "P2", "P3"))
    assert (seoul_univ.station_name, seoul_univ.max_deposit, seoul_univ.max_rent) == (
        "서울대입구", 1000, 60,
    )  # fmt: skip
    assert (seoul_univ.max_commute_min, seoul_univ.area_band) == (40, "le33")
    assert (gangnam.station_name, gangnam.max_deposit, gangnam.max_rent) == ("강남", 3000, 80)
    assert (gangnam.max_commute_min, gangnam.area_band) == (45, "33to60")
    assert (gwanghwamun.station_name, gwanghwamun.max_deposit, gwanghwamun.max_rent) == (
        "광화문", 2000, 70,
    )  # fmt: skip
    assert (gwanghwamun.max_commute_min, gwanghwamun.area_band) == (50, "le33")
    assert (seoul_univ.lat, seoul_univ.lng) == (37.4812, 126.9527)  # 그래프 역 좌표
    assert got["P1"][1] == {"cost": 40, "commute": 35, "station": 15, "amenity": 10}
    assert got["P2"][1] == {"cost": 20, "commute": 50, "station": 20, "amenity": 10}
    assert got["P3"][1] == {"cost": 25, "commute": 25, "station": 25, "amenity": 25}


def test_appendix_b_stops_when_a_destination_station_is_missing():
    graph = dataclasses.replace(
        GRAPH, stations={k: v for k, v in GRAPH.stations.items() if v.name != "강남"}
    )

    with pytest.raises(ValueError, match="강남"):
        bc.appendix_b(graph)


def test_funnel_counts_match_the_hand_count_for_each_persona_and_top_dong(measured):
    got = {(p.id, d.adm_cd10): d.counts for p, _, dongs in measured for d in dongs}

    assert got == EXPECTED


def test_every_persona_has_three_top_dongs_in_rank_order(measured):
    codes = {p.id: [d.adm_cd10 for d in dongs] for p, _, dongs in measured}

    assert codes == {
        "P1": [SEOWON, CHEONGRYONG, NAKSEONGDAE],
        "P2": [CHEONGRYONG, NAKSEONGDAE, SEOCHO1],
        "P3": [SAJIK, JONGNO, CHUNGHYUN],
    }


def test_shortage_reason_is_set_only_for_dongs_under_the_minimum(measured):
    reasons = {(p.id, d.adm_cd10): d.reason for p, _, dongs in measured for d in dongs}

    assert reasons.pop(("P3", SAJIK)) == "FEW_BUILDINGS"
    assert set(reasons.values()) == {None}
    assert bc.count_enough([d for _, _, dongs in measured for d in dongs]) == 8


def test_an_unaffordable_budget_gives_no_dongs(seeded_dsn):
    persona, weights = bc.appendix_b(GRAPH)[0]
    poor = dataclasses.replace(persona, max_rent=1)

    with psycopg.connect(seeded_dsn) as conn:
        assert bc.measure_persona(conn, COMMUTE, poor, weights) == []


def test_counts_equal_the_buildings_api_for_the_same_request(seeded_dsn, monkeypatch, measured):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(COMMUTE)
    try:
        client = TestClient(app)
        for (persona, _, dongs), name in zip(measured, ("P1", "P2", "P3"), strict=True):
            req = fx.PERSONAS[name]
            areas = client.post("/v1/recommendations/areas", json=req).json()["data"]["areas"]
            codes = [a["adm_cd10"] for a in areas[:3]]
            res = client.post(
                "/v1/recommendations/buildings", json={**req, "adm_cd10s": codes, "limit": 20}
            ).json()["data"]["dongs"]

            assert [d.adm_cd10 for d in dongs] == codes
            assert [d.counts.commute for d in dongs] == [d["candidates"] for d in res]
            assert [d.reason for d in dongs] == [d["shortage_reason"] for d in res]
            assert persona.id == name
    finally:
        app.dependency_overrides.pop(get_commute_store, None)


def test_main_prints_each_dong_and_the_total(seeded_dsn, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", seeded_dsn)
    monkeypatch.setattr(bc, "CommuteStore", lambda: CommuteStore(COMMUTE))

    assert bc.main() == 0

    out = capsys.readouterr().out
    assert "P1 관악구 서원동 1162064500: 후보 5개" in out
    assert "P3 종로구 사직동 1111053000: 후보 0개 (FEW_BUILDINGS)" in out
    assert "8/9곳에서 후보 5개 이상" in out


def test_main_fails_with_one_line_when_the_db_is_not_configured(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)

    assert bc.main() == 1
    assert "측정 실패: DATABASE_URL" in capsys.readouterr().err


def test_main_fails_when_no_dong_is_ranked(monkeypatch, capsys):
    monkeypatch.setattr(bc, "_measure_all", lambda: (0, 0))

    assert bc.main() == 1
    assert "상위 동이 0곳" in capsys.readouterr().err
