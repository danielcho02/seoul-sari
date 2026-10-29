"""수도권 전철 거리비례 운임(S8a KPI 1 교통비). 설정 하나와 순수 함수.

출처: 서울교통공사 운임안내 http://www.seoulmetro.co.kr/kr/page.do?menuIdx=354 (2026-10-19 확인)
- "지하철 운임은 수도권 전철 전 구간을 일원화하여 거리비례제로 책정됩니다(최단거리 기준)."
- 어른 교통카드: 10km까지 1,550원, 10~50km는 5km까지마다 100원, 50km 초과는 8km까지마다
  100원을 더한다. 같은 페이지의 "이용거리별 운임표"로 테스트한다.
- 반영하지 않은 것: 별도운임 구간(신분당선·공항철도 등)의 추가 운임, 수도권 외 구간(4km마다),
  조조할인, 버스 환승 통합요금. 계획서 위협 요인에 적는다.
"""

import heapq
import math
from collections import defaultdict
from dataclasses import dataclass

from sari.commute.graph import Graph


@dataclass(frozen=True)
class FareConfig:
    base_won: int  # 기본운임(원)
    base_km: float  # 기본거리
    # 기본거리 뒤 구간들: (구간 끝 km, 단위 km, 단위마다 더하는 원). 끝이 None이면 마지막 구간이다.
    steps: tuple[tuple[float | None, float, int], ...]


# 어른 선·후불 교통카드(위 출처). 값을 바꾸면 출처와 확인일도 함께 고친다.
SEOUL_METRO_ADULT_CARD = FareConfig(1550, 10.0, ((50.0, 5.0, 100), (None, 8.0, 100)))


def subway_fare(km: float, cfg: FareConfig) -> int:
    """편도 운임(원). 단위는 "까지마다"라 조금이라도 넘으면 한 단위를 더 받는다."""
    if not math.isfinite(km) or km < 0:
        raise ValueError(f"운임 거리 오류: {km!r}")
    km = round(km, 6)  # 간선 km를 더하며 생긴 부동소수 오차(15.000000000000002)만 없앤다
    fare, start = cfg.base_won, cfg.base_km
    for end, unit_km, unit_won in cfg.steps:
        if km <= start:
            break
        stop = km if end is None else min(km, end)
        fare += math.ceil((stop - start) / unit_km) * unit_won
        if end is None:
            break
        start = end
    return fare


def shortest_km_to(graph: Graph, dest: str) -> dict[str, float]:
    """역마다 dest까지 최단거리(km). 운임은 걸린 시간이 아니라 최단거리로 매긴다(위 출처).

    도달할 수 없는 역은 결과에 없다.
    """
    incoming: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for e in graph.edges:
        incoming[e.dst].append((e.src, e.km))
    dist = {dest: 0.0}
    heap = [(0.0, dest)]
    while heap:
        d, v = heapq.heappop(heap)
        if d > dist[v]:
            continue
        for u, km in incoming[v]:
            if d + km < dist.get(u, math.inf):
                dist[u] = d + km
                heapq.heappush(heap, (d + km, u))
    return dist
