"""손계산 가짜 그래프로 통근시간 계산을 검증한다(docs/plan.md S2 수락 기준).

역은 모두 경도 127.0 자오선 위에 두고 위치를 km로 적는다. 자오선 위 두 점의 대원거리는
위도 차이에 비례하므로 직선거리가 정확히 그 km가 된다. 대표점→역 도보는 미리 계산된
입력(dong_station_walk)이므로 테스트에서 분을 직접 넣어 계산식만 따로 검증한다.
"""

import json
import math
import random

import pytest

from sari.commute import params
from sari.commute.calc import (
    EARTH_RADIUS_KM,
    DongWalk,
    commute_minutes,
    dong_station_walk,
    haversine_km,
    route_legs,
    walk_minutes,
)
from sari.commute.graph import GRAPH_VERSION, parse_graph

LNG = 127.0
KM_PER_DEG = EARTH_RADIUS_KM * math.pi / 180
W = 60 * params.DETOUR_FACTOR / params.WALK_SPEED_KMH  # 직선 1km당 도보 분


def _lat(km: float) -> float:
    return 37.5 + km / KM_PER_DEG


def _graph(stations, edges, headways, operators=None, transfer_min=3.0):
    """stations: {id: (km, [노선])}, edges: [(출발, 도착, 노선, 분, km)], headways: {노선: 분}."""
    return parse_graph(
        {
            "version": GRAPH_VERSION,
            "lines": [
                {"id": lid, "name": lid, "operator": (operators or {}).get(lid, "seoul_metro")}
                | ({"headway_min": h} if h is not None else {})
                for lid, h in headways.items()
            ],
            "stations": [
                {
                    "id": sid,
                    "name": sid,
                    "lat": _lat(km),
                    "lng": LNG,
                    "lines": lines,
                    "transfer_min": transfer_min,
                }
                for sid, (km, lines) in stations.items()
            ],
            "edges": [
                {"from": a, "to": b, "line": line, "minutes": m, "km": km}
                for a, b, line, m, km in edges
            ],
        }
    )


def _dong(km: float, *walks: tuple[str, float]) -> DongWalk:
    return DongWalk(lat=_lat(km), lng=LNG, stations=tuple(walks), nearest_km=0.5)


def _one(graph, dest_km: float, dong: DongWalk):
    return commute_minutes(graph, _lat(dest_km), LNG, {"d": dong}).dongs["d"]


def test_walk_minutes_uses_detour_and_speed():
    assert walk_minutes(1.0) == pytest.approx(60 * 1.3 / 4.5)
    assert haversine_km(37.5, LNG, 38.5, LNG) == pytest.approx(KM_PER_DEG)


def test_shortest_route_wins():
    # 1호선 A-B-C(4+4분, 대기 2) vs 3호선 A-C 직통(10분, 대기 10)
    graph = _graph(
        {"A": (0, ["1", "3"]), "B": (3, ["1"]), "C": (6, ["1", "3"])},
        [("A", "B", "1", 4, 3.0), ("B", "C", "1", 4, 3.0), ("A", "C", "3", 10, 6.0)],
        {"1": 4, "3": 20},
    )

    result = _one(graph, 6, _dong(-5, ("A", 2.0)))

    assert result.minutes == pytest.approx(2 + 2 + 8)
    assert result.transfers == 0
    assert result.mode == "subway"


@pytest.mark.parametrize(
    ("c_line", "expected", "transfers"),
    [
        ("1", 2 + 2 + 4 + 4, 0),  # B가 환승역이어도 노선을 안 바꾸면 페널티 없음
        ("2", 2 + 2 + 4 + (3 + params.TRANSFER_PENALTY_MIN + 3) + 4, 1),  # 환승 도보+페널티+새 대기
    ],
    ids=["same-line", "line-change"],
)
def test_transfer_penalty_only_on_line_change(c_line, expected, transfers):
    graph = _graph(
        {"A": (0, ["1"]), "B": (3, ["1", "2"]), "C": (6, [c_line]), "X": (20, ["2"])},
        [("A", "B", "1", 4, 3.0), ("B", "C", c_line, 4, 3.0), ("B", "X", "2", 30, 17.0)],
        {"1": 4, "2": 6},
    )

    result = _one(graph, 6, _dong(-5, ("A", 2.0)))

    assert result.minutes == pytest.approx(expected)
    assert result.transfers == transfers


def test_unreachable_destination_beyond_walk_cap_is_unreachable():
    # 지하철로 닿지 않고 도보만 9W ≈ 156분이면 상한(60분)을 넘으므로 순위에 넣지 않는다.
    graph = _graph(
        {"A": (0, ["1"]), "B": (3, ["1"]), "C": (6, ["2"]), "D": (9, ["2"])},
        [("A", "B", "1", 4, 3.0), ("C", "D", "2", 4, 3.0)],
        {"1": 4, "2": 4},
    )

    batch = commute_minutes(graph, _lat(9), LNG, {"d": _dong(0, ("A", 2.0))})
    result = batch.dongs["d"]

    assert 9 * W > params.MAX_WALK_ONLY_MIN
    assert result.minutes == math.inf
    assert result.transfers == 0
    assert result.mode == "unreachable"
    assert batch.unreachable == 1  # API meta에 싣는 도달 불가 동 수
    assert batch.dest_far_from_station is False  # 목적지 옆에는 역(D)이 있다
    assert route_legs(graph, batch, ["d"]) == {"d": []}  # 경로가 없다


def test_unreachable_destination_within_walk_cap_walks():
    graph = _graph(
        {"A": (0, ["1"]), "B": (3, ["1"]), "C": (6, ["2"]), "D": (9, ["2"])},
        [("A", "B", "1", 4, 3.0), ("C", "D", "2", 4, 3.0)],
        {"1": 4, "2": 4},
    )

    batch = commute_minutes(graph, _lat(9), LNG, {"d": _dong(8, ("A", 2.0))})
    result = batch.dongs["d"]  # A는 닿지 않지만 도보 1W ≈ 17분은 상한 안이다

    assert result.minutes == pytest.approx(1 * W)
    assert result.mode == "walk_only"
    assert batch.unreachable == 0


def test_long_walk_over_cap_loses_to_slower_subway():
    # 도보만 3.5W ≈ 61분은 상한을 넘어 후보가 아니다. 더 느린 지하철(≈ 82분)이라도 그쪽을 쓴다.
    graph = _graph({"A": (0, ["1"]), "B": (3, ["1"])}, [("A", "B", "1", 70, 3.0)], {"1": 4})

    result = _one(graph, 3.5, _dong(0, ("A", 1.0)))

    assert 3.5 * W > params.MAX_WALK_ONLY_MIN
    assert result.minutes == pytest.approx(1.0 + 2 + 70 + 0.5 * W)
    assert result.transfers == 0
    assert result.mode == "subway"


def test_no_station_within_radius_of_destination_walks_only():
    # B는 목적지에서 1.5km라 반경 밖이다. 반경을 무시하면 17+2+4+1.5W ≈ 49분이 나온다.
    graph = _graph({"A": (0, ["1"]), "B": (3, ["1"])}, [("A", "B", "1", 4, 3.0)], {"1": 4})

    batch = commute_minutes(graph, _lat(4.5), LNG, {"d": _dong(1.5, ("A", 17.0))})

    assert batch.dongs["d"].minutes == pytest.approx(3.0 * W)
    assert batch.dongs["d"].mode == "walk_only"
    assert batch.dest_far_from_station is True  # API meta: 목적지 1km 안에 역이 없다


def test_walking_beats_subway():
    # 지하철: 1.8W + 대기 5 + 10 ≈ 46분, 도보만: 1.2W ≈ 21분
    graph = _graph({"A": (0, ["1"]), "B": (3, ["1"])}, [("A", "B", "1", 10, 3.0)], {"1": 10})

    result = _one(graph, 3, _dong(1.8, ("A", 1.8 * W)))

    assert result.minutes == pytest.approx(1.2 * W)
    assert result.transfers == 0
    assert result.mode == "walk_only"


def test_same_origin_and_destination_station_has_no_wait_or_ride():
    graph = _graph({"A": (0, ["1"]), "B": (3, ["1"])}, [("A", "B", "1", 4, 3.0)], {"1": 10})

    result = _one(graph, 0.3, _dong(-3, ("A", 2.0)))

    assert result.minutes == pytest.approx(2.0 + 0.3 * W)
    assert result.transfers == 0
    assert result.mode == "walk_only"  # 열차를 타지 않는다


def test_korail_segment_edge_uses_same_math():
    graph = _graph(
        {"A": (0, ["경의중앙"]), "B": (3, ["경의중앙"])},
        [("A", "B", "경의중앙", 6, 3.4)],
        {"경의중앙": 12},
        operators={"경의중앙": "korail"},
    )

    result = _one(graph, 3, _dong(-5, ("A", 2.0)))

    assert result.minutes == pytest.approx(2 + 6 + 6)
    assert graph.lines["경의중앙"].operator == "korail"


def test_missing_headway_uses_default_wait():
    graph = _graph({"A": (0, ["1"]), "B": (3, ["1"])}, [("A", "B", "1", 4, 3.0)], {"1": None})

    result = _one(graph, 3, _dong(-5, ("A", 2.0)))

    assert result.minutes == pytest.approx(2 + params.DEFAULT_WAIT_MIN + 4)


def test_oneway_edge_is_not_ridden_backwards():
    graph = parse_graph(
        {
            "version": GRAPH_VERSION,
            "lines": [{"id": "1", "name": "1", "operator": "x", "headway_min": 4}],
            "stations": [
                {"id": "A", "name": "A", "lat": _lat(0), "lng": LNG, "lines": ["1"]},
                {"id": "B", "name": "B", "lat": _lat(3), "lng": LNG, "lines": ["1"]},
            ],
            "edges": [{"from": "A", "to": "B", "line": "1", "minutes": 4, "km": 3, "oneway": True}],
        }
    )

    assert _one(graph, 3, _dong(-5, ("A", 2.0))).minutes == pytest.approx(2 + 2 + 4)
    assert _one(graph, 0, _dong(8, ("B", 2.0))).minutes == math.inf  # 역행 불가, 도보 8W는 상한 밖


def test_dong_station_walk_keeps_nearest_k_and_flags_far_dongs():
    graph = _graph(
        {"A": (0, ["1"]), "B": (3, ["1"]), "C": (6, ["1"])},
        [("A", "B", "1", 4, 3.0), ("B", "C", "1", 4, 3.0)],
        {"1": 4},
    )
    walks = dong_station_walk(
        {"near": (_lat(-0.5), LNG), "far": (_lat(-1.5), LNG)}, graph.stations.values(), k=2
    )

    assert [sid for sid, _ in walks["near"].stations] == ["A", "B"]
    assert walks["near"].stations[0][1] == pytest.approx(0.5 * W)
    assert walks["far"].nearest_km == pytest.approx(1.5)

    results = commute_minutes(graph, _lat(6), LNG, walks).dongs

    assert results["near"].far_from_station is False
    assert results["far"].far_from_station is True  # D4: "버스 이용 시 달라질 수 있음"
    assert results["far"].nearest_station == "A"
    assert results["far"].nearest_walk_min == pytest.approx(1.5 * W)
    assert results["far"].minutes == pytest.approx(1.5 * W + 2 + 8)


def test_427_dongs_on_seoul_sized_graph_is_fast():
    from sari.commute.bench import run

    stats = run(repeats=5)

    assert stats["platform_nodes"] >= 600
    assert stats["dongs"] == 427
    assert stats["median_s"] < 1.0  # 수락 기준은 0.3초. CI 흔들림을 감안해 넉넉히 둔다.


def _ab_graph():
    return _graph({"A": (0, ["1"]), "B": (3, ["1"])}, [("A", "B", "1", 4, 3.0)], {"1": 4})


@pytest.mark.parametrize("bad", [math.nan, 200.0], ids=["nan", "out-of-range"])
def test_invalid_destination_is_rejected(bad):
    with pytest.raises(ValueError, match="좌표"):
        commute_minutes(_ab_graph(), bad, LNG, {"d": _dong(0, ("A", 2.0))})


def test_dong_walk_with_station_missing_from_graph_is_rejected():
    with pytest.raises(ValueError, match="그래프에 없는 역"):
        _one(_ab_graph(), 3, _dong(0, ("Z", 2.0)))


def test_dong_walk_needs_at_least_one_station():
    with pytest.raises(ValueError, match="역"):
        DongWalk(lat=_lat(0), lng=LNG, stations=(), nearest_km=0.5)
    with pytest.raises(ValueError, match="k"):
        dong_station_walk({"d": (_lat(0), LNG)}, _ab_graph().stations.values(), k=0)


def _named_graph():
    """2호선 낙성대-서울대입구-신림, 신림선 신림-서원. 신림은 환승역이고 id ≠ 표시 이름이다."""
    stations = [
        ("nak", "낙성대", 0.0, ["2"]),
        ("snu", "서울대입구", 1.5, ["2"]),
        ("sil", "신림", 3.0, ["2", "신림"]),
        ("swn", "서원", 4.0, ["신림"]),
    ]
    return parse_graph(
        {
            "version": GRAPH_VERSION,
            "lines": [
                {"id": "2", "name": "2호선", "headway_min": 4},  # 대기 2분
                {"id": "신림", "name": "신림선", "headway_min": 6},  # 대기 3분
            ],
            "stations": [
                {"id": sid, "name": name, "lat": _lat(km), "lng": LNG, "lines": lines}
                | {"transfer_min": 3.0}
                for sid, name, km, lines in stations
            ],
            "edges": [
                {"from": "nak", "to": "snu", "line": "2", "minutes": 2.0, "km": 1.5},
                {"from": "snu", "to": "sil", "line": "2", "minutes": 2.5, "km": 1.5},
                {"from": "sil", "to": "swn", "line": "신림", "minutes": 1.5, "km": 1.0},
            ],
        }
    )


def test_route_legs_reconstruct_the_chosen_path_with_display_names():
    graph = _named_graph()
    dong = DongWalk(lat=_lat(-0.3), lng=LNG, stations=(("nak", 2.0),), nearest_km=0.3)
    batch = commute_minutes(graph, _lat(4.2), LNG, {"d": dong})
    result = batch.dongs["d"]

    legs = route_legs(graph, batch, ["d"])["d"]

    # 대기는 그 노선 ride에, 환승은 통로 도보 + 페널티. 차내 2+2.5분, 1.5분.
    assert legs == [
        {"mode": "walk", "to_station": "낙성대", "minutes": pytest.approx(2.0)},
        {
            "mode": "ride",
            "line": "2",
            "from_station": "낙성대",
            "to_station": "신림",
            "stops": 2,
            "minutes": pytest.approx(2.0 + 2.0 + 2.5),
        },
        {
            "mode": "transfer",
            "station": "신림",
            "minutes": pytest.approx(3.0 + params.TRANSFER_PENALTY_MIN),
        },
        {
            "mode": "ride",
            "line": "신림",
            "from_station": "신림",
            "to_station": "서원",
            "stops": 1,
            "minutes": pytest.approx(3.0 + 1.5),
        },
        {"mode": "walk", "from_station": "서원", "minutes": pytest.approx(0.2 * W)},
    ]
    assert math.fsum(leg["minutes"] for leg in legs) == pytest.approx(result.minutes)
    assert (result.mode, result.transfers) == ("subway", 1)
    json.dumps(legs, ensure_ascii=False, allow_nan=False)  # API 응답에 그대로 싣는다


# no-station-near-dest: 목적지 1.5km 안에 역이 없고 도보 2W ≈ 35분은 상한 안이다.
@pytest.mark.parametrize("dest_km", [1.0, -1.5], ids=["walking-wins", "no-station-near-dest"])
def test_walk_only_result_is_a_single_walk_leg(dest_km):
    graph = _named_graph()
    dong = DongWalk(lat=_lat(0.5), lng=LNG, stations=(("nak", 0.5 * W),), nearest_km=0.5)
    batch = commute_minutes(graph, _lat(dest_km), LNG, {"d": dong})

    legs = route_legs(graph, batch, ["d"])["d"]

    assert batch.dongs["d"].mode == "walk_only"
    assert legs == [{"mode": "walk", "minutes": pytest.approx(batch.dongs["d"].minutes)}]


def test_route_legs_only_for_requested_dongs_and_unknown_codes_are_rejected():
    graph = _named_graph()
    dongs = {
        code: DongWalk(lat=_lat(-0.3), lng=LNG, stations=(("nak", 2.0),), nearest_km=0.3)
        for code in ("a", "b")
    }
    batch = commute_minutes(graph, _lat(4.2), LNG, dongs)

    assert set(route_legs(graph, batch, ["b"])) == {"b"}
    with pytest.raises(ValueError, match="zz"):
        route_legs(graph, batch, ["zz"])


def test_route_legs_match_commute_minutes_for_every_dong_on_seoul_sized_graph():
    from sari.commute.bench import DONGS, LAT0, LAT1, LNG0, LNG1, synthetic_graph

    rng = random.Random(7)  # noqa: S311 — 재현 가능한 합성 데이터용, 보안과 무관
    graph = synthetic_graph(rng)
    reps = {f"D{i}": (rng.uniform(LAT0, LAT1), rng.uniform(LNG0, LNG1)) for i in range(DONGS)}
    walks = dong_station_walk(reps, graph.stations.values())
    rides = 0
    for dest in rng.sample(list(graph.stations.values()), 5):
        batch = commute_minutes(graph, dest.lat + 0.002, dest.lng, walks)
        all_legs = route_legs(graph, batch, batch.dongs)
        for code, result in batch.dongs.items():
            legs = all_legs[code]
            if result.mode == "unreachable":
                assert (legs, result.minutes) == ([], math.inf)
                continue
            assert math.fsum(leg["minutes"] for leg in legs) == pytest.approx(result.minutes)
            if result.mode == "walk_only":
                assert [leg["mode"] for leg in legs] == ["walk"]
                continue
            assert legs[0]["mode"] == legs[-1]["mode"] == "walk"
            assert sum(leg["mode"] == "transfer" for leg in legs) == result.transfers
            assert all(leg["stops"] >= 1 for leg in legs if leg["mode"] == "ride")
            rides += 1
    assert rides > 100  # 지하철 경로가 실제로 검증됐다
