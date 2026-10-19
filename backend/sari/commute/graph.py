"""지하철 그래프 JSON 형식·로더·연결성 검사(S2).

노드는 승강장 (역, 노선)이다. 역은 환승역 묶음(같은 역명·근접 거리)이고, 같은 역의 다른 노선
승강장 사이에만 환승 간선을 만들어 노선이 실제로 바뀔 때만 환승 비용이 붙는다.

형식(version 1):
{"version": 1,
 "lines": [{"id", "name", "operator", "headway_min"?}],
 "stations": [{"id", "name", "lat", "lng", "lines": [노선 id], "transfer_min"?}],
 "edges": [{"from", "to", "line", "minutes", "km", "oneway"?}]}
간선은 oneway가 아니면 반대 방향도 같은 값으로 만든다. 방향마다 시간이 다르면 oneway 두 개로 쓴다.
"""

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sari.commute.params import DEFAULT_TRANSFER_WALK_MIN, DEFAULT_WAIT_MIN, TRANSFER_PENALTY_MIN

GRAPH_VERSION = 1


@dataclass(frozen=True)
class Line:
    id: str
    name: str
    operator: str  # seoul_metro, korail 등. 계산식은 같고 운임·표시에만 쓴다.
    headway_min: float | None

    @property
    def wait_min(self) -> float:
        return self.headway_min / 2 if self.headway_min is not None else DEFAULT_WAIT_MIN


@dataclass(frozen=True)
class Station:
    id: str
    name: str
    lat: float
    lng: float
    lines: tuple[str, ...]
    transfer_min: float  # 이 역 안에서 다른 노선 승강장까지 걷는 시간


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    line: str
    minutes: float
    km: float  # S8a 거리비례 운임 계산용


@dataclass(frozen=True, eq=False)
class Graph:
    stations: dict[str, Station]
    lines: dict[str, Line]
    edges: tuple[Edge, ...]  # 방향 간선(양방향은 펼쳐 둔다)
    platform: dict[tuple[str, str], int]  # (역, 노선) → 노드 번호
    nodes: tuple[tuple[str, str], ...]  # 노드 번호 → (역, 노선). 경로 복원용
    # 노드 v로 들어오는 간선 (출발 노드 u, 분, 환승 수). 역방향 다익스트라용이다.
    reverse_adj: tuple[tuple[tuple[int, float, int], ...], ...]


def check_point(lat: float, lng: float, what: str) -> None:
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):  # NaN도 여기서 걸린다
        raise ValueError(f"{what}: 좌표 범위 오류 ({lat}, {lng})")


def _non_negative(value: Any, what: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{what}: 음수이거나 유한하지 않은 값 {value!r}")
    return number


def _parse_lines(raw_lines: list[dict]) -> dict[str, Line]:
    lines: dict[str, Line] = {}
    for raw in raw_lines:
        lid = raw["id"]
        if lid in lines:
            raise ValueError(f"노선 id 중복: {lid}")
        headway = raw.get("headway_min")
        if headway is not None:
            headway = float(headway)
            if not (math.isfinite(headway) and headway > 0):
                raise ValueError(f"노선 {lid}: 배차간격은 양수여야 한다 ({headway!r})")
        lines[lid] = Line(lid, raw["name"], raw.get("operator", ""), headway)
    return lines


def _parse_stations(raw_stations: list[dict], lines: Mapping[str, Line]) -> dict[str, Station]:
    stations: dict[str, Station] = {}
    for raw in raw_stations:
        sid = raw["id"]
        if sid in stations:
            raise ValueError(f"역 id 중복: {sid}")
        lat, lng = float(raw["lat"]), float(raw["lng"])
        check_point(lat, lng, f"역 {sid}")
        if not isinstance(raw["lines"], list):
            raise ValueError(f"역 {sid}: lines는 노선 id 목록이어야 한다")
        station_lines = tuple(dict.fromkeys(raw["lines"]))
        unknown = [lid for lid in station_lines if lid not in lines]
        if unknown:
            raise ValueError(f"역 {sid}: 없는 노선 {unknown}")
        transfer = raw.get("transfer_min", DEFAULT_TRANSFER_WALK_MIN)
        stations[sid] = Station(
            sid,
            raw["name"],
            lat,
            lng,
            station_lines,
            _non_negative(transfer, f"역 {sid} 환승 도보"),
        )
    return stations


def _parse_edges(
    raw_edges: list[dict], stations: Mapping[str, Station], lines: Mapping[str, Line]
) -> list[Edge]:
    edges: list[Edge] = []
    for raw in raw_edges:
        src, dst, line = raw["from"], raw["to"], raw["line"]
        where = f"간선 {src}→{dst}"
        if src not in stations or dst not in stations:
            raise ValueError(f"{where}: 없는 역")
        if line not in lines:
            raise ValueError(f"{where}: 없는 노선 {line}")
        for sid in (src, dst):
            if line not in stations[sid].lines:
                raise ValueError(f"{where}: 역 {sid}에 노선 {line}이 없다")
        minutes = _non_negative(raw["minutes"], f"{where} 분")
        if minutes == 0:  # 0분 간선은 경로를 공짜로 만들고 다른 원천 값을 덮는다
            raise ValueError(f"{where}: 분은 0보다 커야 한다")
        km = _non_negative(raw["km"], f"{where} km")
        edges.append(Edge(src, dst, line, minutes, km))
        oneway = raw.get("oneway", False)
        if not isinstance(oneway, bool):
            raise ValueError(f"{where}: oneway는 true/false여야 한다 ({oneway!r})")
        if not oneway:
            edges.append(Edge(dst, src, line, minutes, km))
    return edges


def _compile(stations: Mapping[str, Station], lines: Mapping[str, Line], edges: list[Edge]):
    nodes = [(s.id, lid) for s in stations.values() for lid in s.lines]
    platform = {node: i for i, node in enumerate(nodes)}
    incoming: list[list[tuple[int, float, int]]] = [[] for _ in nodes]
    for e in edges:
        incoming[platform[(e.dst, e.line)]].append((platform[(e.src, e.line)], e.minutes, 0))
    for s in stations.values():
        for a in s.lines:
            for b in s.lines:
                if a != b:
                    # 환승 = 통로 도보 + 체감 페널티 + 새 노선 대기
                    cost = s.transfer_min + TRANSFER_PENALTY_MIN + lines[b].wait_min
                    incoming[platform[(s.id, b)]].append((platform[(s.id, a)], cost, 1))
    return platform, tuple(nodes), tuple(tuple(adj) for adj in incoming)


def parse_graph(data: Mapping[str, Any]) -> Graph:
    try:
        if type(data["version"]) is not int or data["version"] != GRAPH_VERSION:
            raise ValueError(f"그래프 버전 {data['version']!r}을 모른다(지원: {GRAPH_VERSION})")
        lines = _parse_lines(data["lines"])
        stations = _parse_stations(data["stations"], lines)
        edges = _parse_edges(data["edges"], stations, lines)
    except (KeyError, TypeError) as e:
        raise ValueError(f"그래프 형식 오류: {e!r}") from e
    platform, nodes, reverse_adj = _compile(stations, lines, edges)
    return Graph(stations, lines, tuple(edges), platform, nodes, reverse_adj)


def load_graph(path: Path) -> Graph:
    return parse_graph(json.loads(path.read_text(encoding="utf-8")))


def isolated_stations(graph: Graph) -> list[str]:
    """가장 큰 연결 성분 밖의 역(간선 방향 무시). 실데이터에서는 0개여야 한다."""
    neighbors: dict[str, set[str]] = {sid: set() for sid in graph.stations}
    for e in graph.edges:
        neighbors[e.src].add(e.dst)
        neighbors[e.dst].add(e.src)
    seen: set[str] = set()
    main: set[str] = set()
    for start in graph.stations:
        if start in seen:
            continue
        component, stack = {start}, [start]
        while stack:
            for nxt in neighbors[stack.pop()] - component:
                component.add(nxt)
                stack.append(nxt)
        seen |= component
        if len(component) > len(main):
            main = component
    return sorted(set(graph.stations) - main)
