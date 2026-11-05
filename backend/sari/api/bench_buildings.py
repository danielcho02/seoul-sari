"""S6b 요청 경로 지연 벤치마크(로컬). 배포본 기준(plan S6b: 웜 p95 ≤ 1초)은 RDS에서 사람이 잰다.

TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres \\
  uv run python -m sari.api.bench_buildings [--rows 1000000] [--per-dong 100] [--repeats 50]

S4 벤치(sari.api.bench)의 합성 서울(행정동 427개, 법정동 854개, 월세 계약 rows건, rent_stats·
전환율·dong_score) 위에 행정동마다 건물 per-dong개를 넣는다(유형 셋을 돌아가며, 아파트는 좌표·
가까운 역 도보·building_score까지). 요청은 늘 최대 대상 동 10개다.
POST /v1/recommendations/buildings 전체 경로(검증 → 동 확인 → 통계·건물 SQL → 동 + 좌표 건물
통근 → 퍼널 → 순위 → 직렬화, 요청마다 DB 접속 포함)를 배포본과 같은 Mangum 핸들러로 부르고,
건물 SQL만의 시간도 잰다. 끝나면 DB를 지운다.
"""

import argparse
import json
import logging
import os
import random
import time
from typing import Any

import psycopg
from psycopg import sql

from sari.api import bench as area_bench
from sari.api.areas import CommuteData, CommuteStore, get_commute_store
from sari.api.buildings import PredictionStore, get_prediction_store
from sari.api.main import app, handler
from sari.api.schemas import MAX_TARGET_DONGS
from sari.commute.calc import dong_station_walk, haversine_km
from sari.commute.graph import Graph
from sari.db.migrate import apply_migrations
from sari.recommend import connect_read_only
from sari.recommend_buildings import BUILDING_TYPES, fetch_building_rows

logger = logging.getLogger(__name__)

URL = "/v1/recommendations/buildings"
GRAPH_SHA = "b" * 64
_TYPES = (("아파트", "apt"), ("오피스텔", "off"), ("연립다세대", "row"))
_BANDS = ("le33", "33to60", "gt60")
_BUILDING_COLS = (
    "building_key", "beop_cd10", "san", "main_no", "sub_no", "housing_type", "display_name",
    "adm_cd10", "adm_source", "geom", "match_method", "match_confidence", "match_miss",
)  # fmt: skip
_STATS_COLS = (
    "building_key", "area_band", "rent_p25", "rent_p50", "rent_p75", "deposit_p25", "deposit_p50",
    "deposit_p75", "n", "latest_contract", "build_year", "period_start", "period_end",
    "area_m2_p50",
)  # fmt: skip
_WALK_COLS = ("building_key", "rank", "station_id", "walk_min", "straight_km")
_SCORE_COLS = (
    "building_key", "amenity_score", "transit_score", "amenity_counts", "transit_inputs",
    "inputs_version", "graph_sha256",
)  # fmt: skip


def _copy(
    conn: psycopg.Connection, table: str, cols: tuple[str, ...], rows: list[tuple[Any, ...]]
) -> None:
    stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, cols))
    )
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)


def seed_buildings(
    conn: psycopg.Connection,
    reps: list[tuple[str, float, float]],
    graph: Graph,
    per_dong: int,
    rng: random.Random,
) -> int:
    """행정동마다 건물 per_dong개(아파트·오피스텔·연립다세대 차례)와 통계·도보·점수. 커밋한다."""
    beops: dict[str, list[str]] = {}
    for adm, beop in conn.execute(
        "SELECT adm_cd10, beop_cd10 FROM adm_beop_map ORDER BY 1, 2"
    ).fetchall():
        beops.setdefault(adm, []).append(beop)
    buildings, dongs, stats, points = [], [], [], {}
    for i, (adm, lat, lng) in enumerate(reps):
        level = i % 40  # S4 벤치 계약과 비슷한 가격 수준
        for g in range(1, per_dong + 1):
            name, code = _TYPES[g % 3]
            beop = beops[adm][g % len(beops[adm])]
            key = f"{beop}1{g:04d}0000-{code}"
            point = None
            if code == "apt":
                point = (lat + rng.uniform(-0.004, 0.004), lng + rng.uniform(-0.005, 0.005))
                points[key] = point
            geom = None if point is None else f"SRID=4326;POINT({point[1]} {point[0]})"
            buildings.append(
                (key, beop, False, g, 0, name, f"건물{g}", adm, "beop_map_unique", geom,
                 "oa15818_jibun" if point else None, "high" if point else None, None)
            )  # fmt: skip
            dongs.append((key, adm))
            for band in _BANDS[: 1 + g % 3]:
                rent = 25 + level + rng.randint(0, 40) + 20 * _BANDS.index(band)
                deposit = (300 + level * 50) * rng.choice((1, 2, 3, 4))
                stats.append(
                    (key, band, rent - 5, rent, rent + 5, deposit * 0.8, deposit, deposit * 1.2,
                     rng.randint(3, 40), "2026-08-12", rng.randint(1985, 2024), "2025-09-01",
                     "2026-08-31", 20 + 25 * _BANDS.index(band) + rng.uniform(0, 10))
                )  # fmt: skip
    walks = dong_station_walk(points, graph.stations.values())
    walk_rows = [
        (key, rank, sid, minutes,
         haversine_km(w.lat, w.lng, graph.stations[sid].lat, graph.stations[sid].lng))
        for key, w in walks.items()
        for rank, (sid, minutes) in enumerate(w.stations, 1)
    ]  # fmt: skip
    scores = [
        (key, rng.uniform(0, 100), rng.uniform(0, 100), '{"cafe": 5}', "{}", "bench", GRAPH_SHA)
        for key in points
    ]
    _copy(conn, "building", _BUILDING_COLS, buildings)
    _copy(conn, "building_dong", ("building_key", "adm_cd10"), dongs)
    _copy(conn, "building_stats", _STATS_COLS, stats)
    _copy(conn, "building_station_walk", _WALK_COLS, walk_rows)
    _copy(conn, "building_score", _SCORE_COLS, scores)
    conn.execute("ANALYZE")
    conn.commit()
    return len(buildings)


def _request(rng: random.Random, graph: Graph, codes: list[str]) -> dict[str, Any]:
    body = area_bench.request_body(rng, graph)  # S4 벤치와 같은 조건 분포
    body["adm_cd10s"] = rng.sample(codes, MAX_TARGET_DONGS)
    body["housing_types"] = rng.sample(sorted(BUILDING_TYPES), rng.randint(1, 3))
    body["min_build_year"] = rng.choice([None, 2000, 2010])
    # 절반은 거의 모두 통과시켜 순위·직렬화가 무거운 경우(동마다 20개)를 잰다
    if rng.random() < 0.5:
        body.update(budget={"max_deposit": 100_000, "max_rent": 1000}, max_commute_min=120,
                    min_build_year=None, limit=20)  # fmt: skip
    return body


def measure(
    dsn: str, commute: CommuteData, codes: list[str], repeats: int, rng: random.Random
) -> dict[str, Any]:
    """웜 상태(첫 3번 버림)의 전체 요청 경로(Mangum 핸들러)와 건물 SQL만의 시간."""
    requests = [_request(rng, commute.graph, codes) for _ in range(repeats + 3)]
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = dsn
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(commute)
    app.dependency_overrides[get_prediction_store] = lambda: PredictionStore()
    try:
        full, statuses, results = [], [], []
        for i, body in enumerate(requests):
            event = area_bench.lambda_event(body, URL)
            start = time.perf_counter()
            res = handler(event, None)  # type: ignore[arg-type]  # Lambda 컨텍스트는 쓰지 않는다
            if i >= 3:
                full.append(time.perf_counter() - start)
                statuses.append(res["statusCode"])
                if res["statusCode"] == 200:
                    dongs = json.loads(res["body"])["data"]["dongs"]
                    results.append(sum(len(d["buildings"]) for d in dongs))
        sql = []
        for body in requests[3:]:
            types = [BUILDING_TYPES[t] for t in body["housing_types"]]
            start = time.perf_counter()
            with connect_read_only() as conn:
                fetch_building_rows(
                    conn, body["adm_cd10s"], types, body["area_band"], GRAPH_SHA,
                    commute.graph.stations,
                )  # fmt: skip
            sql.append(time.perf_counter() - start)
    finally:
        app.dependency_overrides.pop(get_commute_store, None)
        app.dependency_overrides.pop(get_prediction_store, None)
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    return {
        "full_request": area_bench.summary(full),
        "building_sql_with_connect": area_bench.summary(sql),
        "statuses": {str(s): statuses.count(s) for s in sorted(set(statuses))},
        "buildings_returned_mean": round(sum(results) / len(results), 1) if results else 0,
    }


def run(
    admin_dsn: str,
    rows: int = 1_000_000,
    per_dong: int = 100,
    repeats: int = 50,
    seed_: int = 42,
) -> dict[str, Any]:
    rng = random.Random(seed_)  # noqa: S311 — 재현 가능한 합성 데이터용, 보안과 무관
    dsn = area_bench.create_database(admin_dsn)
    try:
        started = time.perf_counter()
        graph = area_bench.frontend_graph(rng)
        with psycopg.connect(dsn) as conn:
            apply_migrations(conn)
            reps = area_bench.seed(conn, rows, rng)
            buildings = seed_buildings(conn, reps, graph, per_dong, rng)
        seed_s = time.perf_counter() - started
        walks = dong_station_walk({c: (lat, lng) for c, lat, lng in reps}, graph.stations.values())
        codes = [c for c, _, _ in reps]
        result = measure(dsn, CommuteData(graph, walks, GRAPH_SHA), codes, repeats, rng)
    finally:
        area_bench.drop_database(admin_dsn, dsn)
    return {
        "rent_contract_rows": rows,
        "dongs": len(reps),
        "buildings": buildings,
        "target_dongs_per_request": MAX_TARGET_DONGS,
        "stations": len(graph.stations),
        "repeats": repeats,
        "seed_s": round(seed_s, 1),
        **result,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.api.bench_buildings")
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--per-dong", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=50)
    args = parser.parse_args(argv)
    admin_dsn = os.environ.get("TEST_DATABASE_URL")
    if not admin_dsn:
        raise SystemExit("TEST_DATABASE_URL(임시 DB를 만들 관리자 접속)이 필요하다")
    result = run(admin_dsn, args.rows, args.per_dong, args.repeats)
    logger.info("buildings bench: %s", json.dumps(result))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
