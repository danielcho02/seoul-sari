"""S8a 운임: 수도권 전철 거리비례 운임(순수 함수)과 운임 거리(승차역~하차역 최단거리)."""

import math

import pytest
import s4_fixtures as fx

from sari.commute.graph import parse_graph
from sari.eval.fare import SEOUL_METRO_ADULT_CARD, FareConfig, shortest_km_to, subway_fare

# 서울교통공사 운임안내 "이용거리별 운임표"의 어른 선·후불 교통카드 열(2026-10-19 확인).
# "N km까지"이므로 N km는 그 칸, N km를 조금이라도 넘으면 다음 칸이다.
OFFICIAL_TABLE = [
    (0.0, 1550),
    (10.0, 1550),
    (10.1, 1650),
    (15.0, 1650),
    (15.1, 1750),
    (20.0, 1750),
    (45.0, 2250),
    (50.0, 2350),
    (50.1, 2450),
    (58.0, 2450),
    (58.1, 2550),
    (66.0, 2550),
    (130.0, 3350),
]


@pytest.mark.parametrize(("km", "won"), OFFICIAL_TABLE)
def test_adult_card_fare_matches_the_official_distance_table(km, won):
    assert subway_fare(km, SEOUL_METRO_ADULT_CARD) == won


# 공식 값과 무관하게 구조만 본다: 기본 1,000원·5km, 20km까지 3km마다 10원, 그 뒤 10km마다 50원.
FAKE = FareConfig(base_won=1000, base_km=5.0, steps=((20.0, 3.0, 10), (None, 10.0, 50)))


@pytest.mark.parametrize(
    ("km", "won"),
    [
        (5.0, 1000),  # 기본거리까지는 기본운임
        (8.0, 1010),  # 3km 한 단위
        (8.5, 1020),  # 단위를 조금 넘으면 한 단위 더
        (20.0, 1050),  # 첫 구간 끝: 15km = 5단위
        (31.0, 1150),  # 둘째 구간 11km = 10km 2단위
    ],
)
def test_fare_structure_follows_the_config(km, won):
    assert subway_fare(km, FAKE) == won


def test_floating_point_noise_from_summed_edges_does_not_add_a_unit():
    # 간선 km를 더하다 생긴 15.000000000000002는 15km로 본다(16km 운임이 아니다).
    assert subway_fare(15.000000000000002, SEOUL_METRO_ADULT_CARD) == 1650


@pytest.mark.parametrize("km", [-0.1, math.nan, math.inf])
def test_invalid_distance_is_rejected(km):
    with pytest.raises(ValueError, match="운임 거리"):
        subway_fare(km, SEOUL_METRO_ADULT_CARD)


def test_shortest_km_follows_edge_km_on_the_fixture_graph():
    km = shortest_km_to(fx.build_graph(), "GN")

    assert km["GN"] == 0.0
    assert km["SNU"] == pytest.approx(1.0 + 1.7 + 3.9 + 1.2)
    assert km["SIN"] == pytest.approx(1.7 + 1.0 + 1.7 + 3.9 + 1.2)
    assert km["GHM"] == pytest.approx(1.4 + 9.5 + 1.2)


def test_fare_distance_is_the_shortest_km_not_the_fastest_route():
    # 공식 운임은 최단거리 기준이다. A→C는 2호선 직통(5분, 6km)이 빠르지만 운임 거리는 4km다.
    graph = parse_graph(
        {
            "version": 1,
            "lines": [{"id": "1", "name": "1"}, {"id": "2", "name": "2"}],
            "stations": [
                {"id": "A", "name": "가", "lat": 37.50, "lng": 127.00, "lines": ["1", "2"]},
                {"id": "B", "name": "나", "lat": 37.51, "lng": 127.00, "lines": ["1"]},
                {"id": "C", "name": "다", "lat": 37.52, "lng": 127.00, "lines": ["1", "2"]},
            ],
            "edges": [
                {"from": "A", "to": "B", "line": "1", "minutes": 10, "km": 2.0},
                {"from": "B", "to": "C", "line": "1", "minutes": 10, "km": 2.0},
                {"from": "A", "to": "C", "line": "2", "minutes": 5, "km": 6.0},
            ],
        }
    )

    assert shortest_km_to(graph, "C")["A"] == pytest.approx(4.0)


def test_unreachable_stations_are_absent():
    graph = parse_graph(
        {
            "version": 1,
            "lines": [{"id": "1", "name": "1"}],
            "stations": [
                {"id": "A", "name": "가", "lat": 37.50, "lng": 127.00, "lines": ["1"]},
                {"id": "B", "name": "나", "lat": 37.51, "lng": 127.00, "lines": ["1"]},
                {"id": "Z", "name": "섬", "lat": 37.60, "lng": 127.00, "lines": ["1"]},
            ],
            "edges": [{"from": "A", "to": "B", "line": "1", "minutes": 2, "km": 1.0}],
        }
    )

    assert shortest_km_to(graph, "A") == {"A": 0.0, "B": 1.0}
