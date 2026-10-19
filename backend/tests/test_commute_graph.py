import copy
import json

import pytest

from sari.commute.graph import GRAPH_VERSION, isolated_stations, load_graph, parse_graph


def _station(sid: str, lines: list[str], lat: float = 37.5) -> dict:
    return {"id": sid, "name": sid, "lat": lat, "lng": 127.0, "lines": lines}


BASE = {
    "version": GRAPH_VERSION,
    "lines": [{"id": "1", "name": "1호선", "operator": "seoul_metro", "headway_min": 4}],
    "stations": [_station("A", ["1"]), _station("B", ["1"], lat=37.51)],
    "edges": [{"from": "A", "to": "B", "line": "1", "minutes": 2, "km": 1.1}],
}


def _with(mutate) -> dict:
    data = copy.deepcopy(BASE)
    mutate(data)
    return data


def test_load_graph_reads_versioned_json_and_expands_two_way_edges(tmp_path):
    path = tmp_path / "graph.json"
    path.write_text(json.dumps(BASE, ensure_ascii=False), encoding="utf-8")

    graph = load_graph(path)

    assert set(graph.stations) == {"A", "B"}
    assert {(e.src, e.dst) for e in graph.edges} == {("A", "B"), ("B", "A")}
    assert all(e.km == 1.1 for e in graph.edges)  # S8a 운임 계산용 거리 유지


def test_oneway_edge_is_not_reversed():
    graph = parse_graph(_with(lambda d: d["edges"][0].update(oneway=True)))

    assert [(e.src, e.dst) for e in graph.edges] == [("A", "B")]


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d.update(version=999), "버전"),
        (lambda d: d.pop("edges"), "형식"),
        (lambda d: d["edges"][0].update(to="Z"), "없는 역"),
        (lambda d: d["edges"][0].update(minutes=-1), "음수"),
        (lambda d: d["edges"][0].update(minutes=float("nan")), "음수"),
        (lambda d: d["edges"][0].update(minutes=0), "0보다"),
        (lambda d: d["edges"][0].update(km=-0.1), "음수"),
        (lambda d: d["stations"][0].update(transfer_min=-1), "음수"),
        (lambda d: d["lines"][0].update(headway_min=0), "배차간격"),
        (lambda d: d["stations"][0].update(lines=["9"]), "없는 노선"),
        (lambda d: d["edges"][0].update(line="9"), "없는 노선"),
        (lambda d: d["stations"][1].update(lines=[]), "노선 1이 없다"),
        (lambda d: d["stations"].append(_station("A", ["1"])), "중복"),
        (lambda d: d["stations"][0].update(lat=200), "좌표"),
        (lambda d: d.update(version=True), "버전"),
        (lambda d: d["edges"][0].update(oneway="false"), "oneway"),
        (lambda d: d["stations"][0].update(lines="1"), "목록"),
    ],
    ids=[
        "unknown-version",
        "missing-key",
        "dangling-endpoint",
        "negative-minutes",
        "nan-minutes",
        "zero-minutes",
        "negative-km",
        "negative-transfer",
        "zero-headway",
        "station-unknown-line",
        "edge-unknown-line",
        "edge-line-not-at-station",
        "duplicate-station",
        "bad-coordinate",
        "bool-version",
        "string-oneway",
        "string-lines",
    ],
)
def test_invalid_graph_is_rejected(mutate, match):
    with pytest.raises(ValueError, match=match):
        parse_graph(_with(mutate))


def test_connected_graph_has_no_isolated_stations():
    assert isolated_stations(parse_graph(BASE)) == []


def test_isolated_stations_lists_everything_outside_main_component():
    def add_islands(d: dict) -> None:
        d["stations"] += [
            _station("F", ["1"]),
            _station("C", ["1"]),  # 간선이 하나도 없다
            _station("D", ["1"]),
            _station("E", ["1"]),
        ]
        d["edges"] += [
            {"from": "B", "to": "F", "line": "1", "minutes": 2, "km": 1.0},
            {"from": "D", "to": "E", "line": "1", "minutes": 2, "km": 1.0},
        ]

    assert isolated_stations(parse_graph(_with(add_islands))) == ["C", "D", "E"]
