"""합성 서울 크기 그래프(노선 25개, 승강장 약 700개)에서 427개 동 계산 시간을 잰다.

uv run python -m sari.commute.bench [--repeats 50]

수락 기준(docs/plan.md S2)은 로컬 0.3초다. 그래프 적재와 dong_station_walk는 콜드 스타트·
사전 계산이라 재지 않고, 요청마다 하는 일(427개 동 commute_minutes + 상위 TOP_N개
route_legs)만 잰다.
"""

import argparse
import heapq
import json
import logging
import random
import statistics
import time
from typing import Any

from sari.commute.calc import commute_minutes, dong_station_walk, haversine_km, route_legs
from sari.commute.graph import GRAPH_VERSION, Graph, parse_graph

logger = logging.getLogger(__name__)

LAT0, LAT1, LNG0, LNG1 = 37.43, 37.70, 126.80, 127.18  # 서울을 덮는 경계 상자
ROWS, COLS = 24, 22  # 역 후보 격자(칸 약 1.3km)
LINES, STOPS_PER_LINE = 25, 28
DONGS = 427
TOP_N = 10  # API가 경로(legs)까지 돌려주는 동 수(부록 A limit 기본값)
SUBWAY_KMH = 33.0  # 정차 시간을 포함한 표정속도 근사


def _cell_point(rng: random.Random, r: int, c: int) -> tuple[float, float]:
    lat = LAT0 + (r + rng.random() * 0.6) * (LAT1 - LAT0) / ROWS
    lng = LNG0 + (c + rng.random() * 0.6) * (LNG1 - LNG0) / COLS
    return lat, lng


def _line_path(rng: random.Random, grid: dict) -> list[tuple[int, int]]:
    path = [(rng.randrange(ROWS), rng.randrange(COLS))]
    while len(path) < STOPS_PER_LINE:
        r, c = path[-1]
        options = [
            (r + dr, c + dc)
            for dr in (-1, 0, 1)
            for dc in (-1, 0, 1)
            if (r + dr, c + dc) in grid and (r + dr, c + dc) not in path
        ]
        if not options:
            break
        path.append(rng.choice(options))
    return path


def synthetic_graph(rng: random.Random) -> Graph:
    grid = {(r, c): _cell_point(rng, r, c) for r in range(ROWS) for c in range(COLS)}
    station_lines: dict[tuple[int, int], list[str]] = {}
    edges = []
    for i in range(LINES):
        line = f"L{i}"
        path = _line_path(rng, grid)
        for cell in path:
            station_lines.setdefault(cell, []).append(line)
        for a, b in zip(path, path[1:], strict=False):
            km = haversine_km(*grid[a], *grid[b])
            edges.append(
                {
                    "from": f"S{a}",
                    "to": f"S{b}",
                    "line": line,
                    "minutes": km / SUBWAY_KMH * 60,
                    "km": km,
                }
            )
    return parse_graph(
        {
            "version": GRAPH_VERSION,
            "lines": [
                {"id": f"L{i}", "name": f"L{i}", "operator": "synthetic", "headway_min": 5}
                for i in range(LINES)
            ],
            "stations": [
                {"id": f"S{cell}", "name": "", "lat": lat, "lng": lng, "lines": lines}
                for cell, lines in station_lines.items()
                for lat, lng in [grid[cell]]
            ],
            "edges": edges,
        }
    )


def run(repeats: int = 50, seed: int = 42) -> dict[str, Any]:
    rng = random.Random(seed)  # noqa: S311 — 재현 가능한 합성 데이터용, 보안과 무관
    graph = synthetic_graph(rng)
    reps = {f"D{i:03d}": (rng.uniform(LAT0, LAT1), rng.uniform(LNG0, LNG1)) for i in range(DONGS)}
    walks = dong_station_walk(reps, graph.stations.values())
    stations = list(graph.stations.values())
    times = []
    for _ in range(repeats):
        # 목적지는 역 근처(실제 직장·학교 대부분)로 두어 다익스트라가 늘 돌게 한다.
        dest = rng.choice(stations)
        lat, lng = dest.lat + rng.uniform(-0.004, 0.004), dest.lng + rng.uniform(-0.004, 0.004)
        start = time.perf_counter()
        batch = commute_minutes(graph, lat, lng, walks)
        top = heapq.nsmallest(TOP_N, batch.dongs, key=lambda code: batch.dongs[code].minutes)
        route_legs(graph, batch, top)
        times.append(time.perf_counter() - start)
    return {
        "platform_nodes": len(graph.platform),
        "stations": len(graph.stations),
        "lines": len(graph.lines),
        "dongs": len(walks),
        "repeats": repeats,
        "median_s": statistics.median(times),
        "max_s": max(times),
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.commute.bench")
    parser.add_argument("--repeats", type=int, default=50)
    args = parser.parse_args(argv)
    logger.info("commute bench: %s", json.dumps(run(args.repeats)))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
