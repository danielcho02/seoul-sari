"""목적지 하나 → 행정동 대표점 여럿의 통근시간(S2, D4=A 지하철+도보).

통근 = min(도보만, 대표점→역 도보 + 대기 + 지하철(환승 포함) + 역→목적지 도보).
목적지 반경 안 역 승강장을 씨앗으로 역방향 다익스트라를 한 번 돌리고, 동마다 미리 계산한
가까운 역 k개(dong_station_walk)만 본다. 출발역 = 도착역이면 타지 않으므로 대기도 없다.
도보가 이긴 동은 mode="walk_only"로, 목적지 반경 안에 역이 아예 없으면 결과 전체에
dest_far_from_station을 붙여 도보 대체값이 지하철 값처럼 보이지 않게 한다(API meta).
다익스트라는 노드마다 목적지 쪽 다음 노드를 남기고, route_legs가 API가 돌려줄 동(상위 N개)만
그 포인터로 경로(legs)를 복원한다. 427개 동 계산에는 복원 비용이 들지 않는다.
도보만 경로는 MAX_WALK_ONLY_MIN 이하일 때만 후보다. 지하철로도 닿지 않으면 minutes = math.inf,
mode="unreachable"이고 batch.unreachable에 센다(S4 hard_filter가 inf를 뺀다).
"""

import heapq
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal, NotRequired, TypedDict

from sari.commute.graph import Graph, Station, check_point
from sari.commute.params import (
    DETOUR_FACTOR,
    MAX_WALK_KM,
    MAX_WALK_ONLY_MIN,
    NEAREST_K,
    WALK_SPEED_KMH,
)

EARTH_RADIUS_KM = 6371.0088  # IUGG 평균 반지름

Mode = Literal["subway", "walk_only", "unreachable"]


# 경로 legs: API 응답(commute.legs)에 그대로 싣는 JSON 모양이다. 역은 표시 이름, 노선은 프런트
# 노선 id(sources.FRONTEND_LINE_IDS), 분은 실수이고 합 = 그 동의 통근 분이다.
class WalkLeg(TypedDict):
    mode: Literal["walk"]
    minutes: float
    to_station: NotRequired[str]  # 첫 도보: 승차역
    from_station: NotRequired[str]  # 마지막 도보: 하차역. 도보만이면 둘 다 없다


class RideLeg(TypedDict):
    mode: Literal["ride"]
    line: str
    from_station: str
    to_station: str
    stops: int  # 역 사이 이동 수
    minutes: float  # 그 노선 평균 대기(배차 절반) + 차내 시간


class TransferLeg(TypedDict):
    mode: Literal["transfer"]
    station: str
    minutes: float  # 환승 통로 도보 + 체감 페널티(새 노선 대기는 다음 ride에 들어간다)


Leg = WalkLeg | RideLeg | TransferLeg


@dataclass(frozen=True)
class _Search:
    """역방향 다익스트라 결과.

    nxt[u] = 목적지 쪽 다음 노드(-1이면 내려서 걷는다), step[u] = 그 간선의 분.
    """

    dist: list[float]
    hops: list[int]
    nxt: list[int]
    step: list[float]


@dataclass(frozen=True)
class DongWalk:
    lat: float
    lng: float
    stations: tuple[tuple[str, float], ...]  # (역 id, 도보 분), 가까운 순
    nearest_km: float  # 가장 가까운 역까지 직선거리

    def __post_init__(self) -> None:
        check_point(self.lat, self.lng, "대표점")
        if not self.stations:
            raise ValueError("대표점에 가까운 역이 하나도 없다")


@dataclass(frozen=True)
class CommuteResult:
    minutes: float
    transfers: int
    nearest_station: str
    nearest_walk_min: float
    far_from_station: bool  # D4: 가장 가까운 역이 반경 밖이면 "버스 이용 시 달라질 수 있음"
    # walk_only = 열차를 타지 않는 편이 가장 빨랐다. unreachable = 지하철로 닿지 않고 도보도
    # MAX_WALK_ONLY_MIN을 넘는다(minutes = math.inf)
    mode: Mode


@dataclass(frozen=True)
class CommuteBatch:
    dongs: dict[str, CommuteResult]
    # 목적지 반경(MAX_WALK_KM) 안에 역이 없어 모든 동이 도보만으로 계산됐다. API meta에 싣는다.
    dest_far_from_station: bool
    unreachable: int  # mode = "unreachable"인 동 수. API meta에 싣는다
    # route_legs용 내부 상태: 다익스트라 포인터, 지하철을 탄 동 → (승차 노드, 승차역까지 도보 분)
    _search: _Search = field(repr=False, compare=False)
    _boarding: dict[str, tuple[int, float]] = field(repr=False, compare=False)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def walk_minutes(straight_km: float) -> float:
    return straight_km * DETOUR_FACTOR / WALK_SPEED_KMH * 60


def dong_station_walk(
    rep_points: Mapping[str, tuple[float, float]], stations: Iterable[Station], k: int = NEAREST_K
) -> dict[str, DongWalk]:
    """대표점마다 가까운 역 k개와 도보 분. 거리 제한은 두지 않는다(먼 동도 지하철 값을 낸다)."""
    if k < 1:
        raise ValueError(f"k는 1 이상이어야 한다 ({k})")
    pool = list(stations)
    if not pool:
        raise ValueError("역이 없다")
    out = {}
    for code, (lat, lng) in rep_points.items():
        nearest = heapq.nsmallest(k, ((haversine_km(lat, lng, s.lat, s.lng), s.id) for s in pool))
        walks = tuple((sid, walk_minutes(km)) for km, sid in nearest)
        out[code] = DongWalk(lat, lng, walks, nearest[0][0])
    return out


def _capped_walk(minutes: float) -> float:
    return minutes if minutes <= MAX_WALK_ONLY_MIN else math.inf


def _reverse_dijkstra(graph: Graph, exit_walk: Mapping[str, float]) -> _Search:
    """노드(승강장에서 열차에 탄 상태)마다 목적지까지 최소 (분, 환승 수)와 다음 노드."""
    n = len(graph.reverse_adj)
    dist, hops, nxt, step = [math.inf] * n, [0] * n, [-1] * n, [0.0] * n
    heap = []
    for sid, minutes in exit_walk.items():
        for line in graph.stations[sid].lines:
            v = graph.platform[(sid, line)]
            dist[v] = minutes
            heap.append((minutes, 0, v))
    heapq.heapify(heap)
    while heap:
        d, k, v = heapq.heappop(heap)
        if (d, k) > (dist[v], hops[v]):
            continue
        for u, cost, transfers in graph.reverse_adj[v]:
            cand = (d + cost, k + transfers)
            if cand < (dist[u], hops[u]):
                dist[u], hops[u] = cand
                nxt[u], step[u] = v, cost
                heapq.heappush(heap, (cand[0], cand[1], u))
    return _Search(dist, hops, nxt, step)


def commute_minutes(
    graph: Graph, dest_lat: float, dest_lng: float, dongs: Mapping[str, DongWalk]
) -> CommuteBatch:
    check_point(dest_lat, dest_lng, "목적지")
    stale = {sid for d in dongs.values() for sid, _ in d.stations} - graph.stations.keys()
    if stale:
        raise ValueError(f"그래프에 없는 역 {sorted(stale)}: dong_station_walk를 다시 계산한다")
    exit_walk = {}  # 목적지 반경 안 역 → 역에서 목적지까지 도보 분
    for s in graph.stations.values():
        km = haversine_km(s.lat, s.lng, dest_lat, dest_lng)
        if km <= MAX_WALK_KM:
            exit_walk[s.id] = walk_minutes(km)
    search = _reverse_dijkstra(graph, exit_walk)
    dist, hops = search.dist, search.hops

    results = {}
    boarding: dict[str, tuple[int, float]] = {}
    for code, dong in dongs.items():
        best = (_capped_walk(walk_minutes(haversine_km(dong.lat, dong.lng, dest_lat, dest_lng))), 0)
        mode: Mode = "walk_only"
        board: tuple[int, float] | None = None
        for sid, walk in dong.stations:
            # 출발역 = 도착역: 타지 않으므로 대기도 없고 도보로 본다
            if sid in exit_walk and (cand := (_capped_walk(walk + exit_walk[sid]), 0)) < best:
                best, mode, board = cand, "walk_only", None
            for line in graph.stations[sid].lines:
                v = graph.platform[(sid, line)]
                cand = (walk + graph.lines[line].wait_min + dist[v], hops[v])
                if cand < best:
                    best, mode, board = cand, "subway", (v, walk)
        if board is not None:
            boarding[code] = board
        nearest_sid, nearest_walk = dong.stations[0]
        results[code] = CommuteResult(
            minutes=best[0],
            transfers=best[1],
            nearest_station=nearest_sid,
            nearest_walk_min=nearest_walk,
            far_from_station=dong.nearest_km > MAX_WALK_KM,
            mode=mode if best[0] < math.inf else "unreachable",
        )
    unreachable = sum(r.mode == "unreachable" for r in results.values())
    return CommuteBatch(results, not exit_walk, unreachable, search, boarding)


def route_legs(graph: Graph, batch: CommuteBatch, codes: Iterable[str]) -> dict[str, list[Leg]]:
    """API가 돌려줄 동(상위 N개)만 경로를 복원한다. minutes 합 = 그 동의 통근 분.

    도보만이면 [{"mode": "walk", "minutes": N}], 도달 불가면 []. batch는 같은 graph로 만든 것이어야
    한다.
    """
    out: dict[str, list[Leg]] = {}
    for code in codes:
        if code not in batch.dongs:
            raise ValueError(f"commute_minutes로 계산하지 않은 동 코드: {code}")
        board = batch._boarding.get(code)
        if batch.dongs[code].mode == "unreachable":
            out[code] = []
        elif board is None:
            out[code] = [{"mode": "walk", "minutes": batch.dongs[code].minutes}]
        else:
            out[code] = _legs(graph, batch._search, *board)
    return out


def _legs(graph: Graph, search: _Search, node: int, walk: float) -> list[Leg]:
    def name(v: int) -> str:
        return graph.stations[graph.nodes[v][0]].name

    legs: list[Leg] = [{"mode": "walk", "to_station": name(node), "minutes": walk}]
    pending = graph.lines[graph.nodes[node][1]].wait_min  # 아직 ride에 넣지 않은 대기
    ride: RideLeg | None = None
    u = node
    while (v := search.nxt[u]) >= 0:
        line, next_line = graph.nodes[u][1], graph.nodes[v][1]
        if line == next_line:  # 같은 노선으로 다음 역
            if ride is None:
                ride = {
                    "mode": "ride",
                    "line": line,
                    "from_station": name(u),
                    "to_station": name(v),
                    "stops": 0,
                    "minutes": pending,
                }
                pending = 0.0
            ride["to_station"] = name(v)
            ride["stops"] += 1
            ride["minutes"] += search.step[u]
        else:  # 같은 역 안 환승. 간선 분에 든 새 노선 대기는 다음 ride로 옮긴다.
            if ride is not None:
                legs.append(ride)
                ride = None
            wait = graph.lines[next_line].wait_min
            transfer = search.step[u] - wait + pending
            legs.append({"mode": "transfer", "station": name(u), "minutes": transfer})
            pending = wait
        u = v
    if ride is not None:
        legs.append(ride)
    legs.append({"mode": "walk", "from_station": name(u), "minutes": search.dist[u] + pending})
    return legs
