"""목적지 하나 → 행정동 대표점 여럿의 통근시간(S2, D4=A 지하철+도보).

통근 = min(도보만, 대표점→역 도보 + 대기 + 지하철(환승 포함) + 역→목적지 도보).
목적지 반경 안 역 승강장을 씨앗으로 역방향 다익스트라를 한 번 돌리고, 동마다 미리 계산한
가까운 역 k개(dong_station_walk)만 본다. 출발역 = 도착역이면 타지 않으므로 대기도 없다.
도보만 경로는 MAX_WALK_ONLY_MIN 이하일 때만 후보다. 지하철로도 닿지 않으면 minutes = math.inf.
"""

import heapq
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sari.commute.graph import Graph, Station, check_point
from sari.commute.params import (
    DETOUR_FACTOR,
    MAX_WALK_KM,
    MAX_WALK_ONLY_MIN,
    NEAREST_K,
    WALK_SPEED_KMH,
)

EARTH_RADIUS_KM = 6371.0088  # IUGG 평균 반지름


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


def _reverse_dijkstra(
    graph: Graph, exit_walk: Mapping[str, float]
) -> tuple[list[float], list[int]]:
    """노드(승강장에서 열차에 탄 상태)마다 목적지까지 최소 (분, 환승 수)."""
    dist = [math.inf] * len(graph.reverse_adj)
    hops = [0] * len(graph.reverse_adj)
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
                heapq.heappush(heap, (cand[0], cand[1], u))
    return dist, hops


def commute_minutes(
    graph: Graph, dest_lat: float, dest_lng: float, dongs: Mapping[str, DongWalk]
) -> dict[str, CommuteResult]:
    check_point(dest_lat, dest_lng, "목적지")
    stale = {sid for d in dongs.values() for sid, _ in d.stations} - graph.stations.keys()
    if stale:
        raise ValueError(f"그래프에 없는 역 {sorted(stale)}: dong_station_walk를 다시 계산한다")
    exit_walk = {}  # 목적지 반경 안 역 → 역에서 목적지까지 도보 분
    for s in graph.stations.values():
        km = haversine_km(s.lat, s.lng, dest_lat, dest_lng)
        if km <= MAX_WALK_KM:
            exit_walk[s.id] = walk_minutes(km)
    dist, hops = _reverse_dijkstra(graph, exit_walk)

    results = {}
    for code, dong in dongs.items():
        best = (_capped_walk(walk_minutes(haversine_km(dong.lat, dong.lng, dest_lat, dest_lng))), 0)
        for sid, walk in dong.stations:
            if sid in exit_walk:  # 출발역 = 도착역: 타지 않으므로 대기도 없다
                best = min(best, (_capped_walk(walk + exit_walk[sid]), 0))
            for line in graph.stations[sid].lines:
                v = graph.platform[(sid, line)]
                best = min(best, (walk + graph.lines[line].wait_min + dist[v], hops[v]))
        nearest_sid, nearest_walk = dong.stations[0]
        results[code] = CommuteResult(
            minutes=best[0],
            transfers=best[1],
            nearest_station=nearest_sid,
            nearest_walk_min=nearest_walk,
            far_from_station=dong.nearest_km > MAX_WALK_KM,
        )
    return results
