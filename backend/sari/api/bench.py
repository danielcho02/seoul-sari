"""S4 요청 경로 지연 벤치마크(로컬). 배포본 기준(plan S4: 웜 p95 ≤ 800ms)은 RDS에서 사람이 잰다.

TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres \\
  uv run python -m sari.api.bench [--rows 1000000] [--repeats 50]

임시 DB를 만들어 합성 서울 규모 데이터(행정동 427개, 법정동 854개, 24개월 월세 계약 rows건,
rent_stats·전환율·dong_score)를 넣고, POST /v1/recommendations/areas 전체 경로(검증 → 통근 →
월세 SQL → 순위 → 경로 legs → 직렬화, 요청마다 DB 접속 포함)와 월세 SQL만의 p50/p95를 잰 뒤
DB를 지운다. 통근 그래프는 S2b 벤치의 합성 그래프를 프런트 노선 id로 바꿔 쓴다.
"""

import argparse
import json
import logging
import os
import random
import statistics
import time
import uuid
from datetime import date
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from sari.api.areas import CommuteData, CommuteStore, get_commute_store
from sari.api.main import app, handler
from sari.commute.bench import synthetic_graph
from sari.commute.calc import dong_station_walk
from sari.commute.graph import GRAPH_VERSION, Graph, parse_graph
from sari.commute.sources import FRONTEND_LINE_IDS
from sari.data.rent import (
    EXCLUDE_RECENT_MONTHS,
    SOURCE,
    WINDOW_MONTHS,
    refresh_rent_stats,
    stats_period,
)
from sari.db.migrate import apply_migrations
from sari.recommend import HOUSING_TYPES, connect_read_only, fetch_area_facts

logger = logging.getLogger(__name__)

DONGS = 427
GUS = 25
GRID_COLS = 23  # 행정동 격자(칸 약 1.4km)
LAT0, LNG0, DLAT, DLNG = 37.45, 126.82, 0.0125, 0.0155
AS_OF = date(2026, 10, 19)  # 통계 기간 2025-09-01 ~ 2026-08-31
FIRST_CONTRACT = date(2024, 10, 1)  # 24개월 백필
URL = "/v1/recommendations/areas"

# 계약: 법정동마다 가격 수준이 다르고 10건에 1건은 전세(월세 0)다. 면적 15~94㎡(세 구간 모두).
_CONTRACTS = """
INSERT INTO rent_contract (natural_key, contract_month, beop_cd10, housing_type, area_m2,
                           deposit_man, rent_man, contract_date, new_renewal)
SELECT md5(g::text) || md5((-g)::text), to_char(x.d, 'YYYY-MM'), x.b,
       (ARRAY['아파트', '오피스텔', '연립다세대', '단독다가구'])[1 + (g / 7) %% 4],
       15 + (g * 13) %% 80,
       (300 + x.lvl * 50) * (1 + g %% 4),
       CASE WHEN g %% 10 = 0 THEN 0 ELSE 25 + x.lvl + (g * 31) %% 41 END,
       x.d, '신규'
FROM generate_series(1, %(rows)s) AS g
CROSS JOIN LATERAL (
  SELECT %(first)s::date + (g * 7) %% 730 AS d,
         (%(beops)s::text[])[1 + g %% %(nb)s] AS b,
         (g %% %(nb)s) %% 40 AS lvl
) x
"""


def create_database(admin_dsn: str) -> str:
    name = f"sari_bench_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return make_conninfo(admin_dsn, dbname=name)


def drop_database(admin_dsn: str, dsn: str) -> None:
    name = conninfo_to_dict(dsn)["dbname"]
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        stmt = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)")
        conn.execute(stmt.format(sql.Identifier(str(name))))


def _dongs() -> list[tuple[str, str, str, float, float]]:
    """(adm_cd10, adm_cd8, 구 이름, 대표점 위도, 경도). 구 25개에 고르게 나눈다."""
    out = []
    for i in range(DONGS):
        r, c = divmod(i, GRID_COLS)
        gu = i * GUS // DONGS
        code = f"11{110 + gu * 10:03d}{i:05d}"
        out.append((code, f"{gu:02d}{i:06d}", f"구{gu:02d}", LAT0 + r * DLAT, LNG0 + c * DLNG))
    return out


def seed(conn: psycopg.Connection, rows: int, rng: random.Random) -> list[tuple[str, float, float]]:
    """합성 데이터를 넣고 커밋한다. (adm_cd10, 위도, 경도) 대표점 목록을 돌려준다."""
    dongs = _dongs()
    beops: list[str] = []
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom, rep_point,"
            " code_base_date) VALUES (%s, %s, left(%s, 5), %s, %s,"
            " ST_Multi(ST_MakeEnvelope(%s, %s, %s, %s, 4326)),"
            " ST_SetSRID(ST_MakePoint(%s, %s), 4326), DATE '2026-07-01')",
            [
                (
                    code,
                    code8,
                    code,
                    gu,
                    f"동{code[-3:]}",
                    lng - DLNG / 2,
                    lat - DLAT / 2,
                    lng + DLNG / 2,
                    lat + DLAT / 2,
                    lng,
                    lat,
                )
                for code, code8, gu, lat, lng in dongs
            ],  # fmt: skip
        )
        for i, (code, *_rest) in enumerate(dongs):
            for j in (2 * i, 2 * i + 1):
                beops.append(f"{code[:5]}{j:05d}")
                cur.execute(
                    "INSERT INTO adm_beop_map VALUES (%s, %s, %s, DATE '2026-07-01')",
                    (code, beops[-1], f"법정동{j}"),
                )
        cur.executemany(
            "INSERT INTO dong_score (adm_cd10, amenity_score, transit_score, amenity_counts,"
            " transit_inputs, inputs_version) VALUES (%s, %s, %s, %s, '{}', 'bench')",
            [
                (code, rng.uniform(0, 100), rng.uniform(0, 100), '{"cafe": 10}')
                for code, *_ in dongs
            ],
        )
        cur.executemany(
            "INSERT INTO conversion_rate (month, size_band, rate_pct, snapshot)"
            " VALUES (DATE '2026-07-01', %s, %s, 'bench')",
            [("le30", 5.8), ("30to60", 5.2), ("gt60", 4.6)],
        )
    conn.execute(
        _CONTRACTS, {"rows": rows, "first": FIRST_CONTRACT, "beops": beops, "nb": len(beops)}
    )
    # S1b: 통계 기간의 모든 계약월이 적재(load_unit)돼 있어야 rent_stats를 만든다.
    start, end = stats_period(AS_OF, EXCLUDE_RECENT_MONTHS, WINDOW_MONTHS)
    conn.execute(
        "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
        " SELECT %s, to_char(m, 'YYYY-MM'),"
        " (SELECT count(*) FROM rent_contract WHERE contract_month = to_char(m, 'YYYY-MM')),"
        " '', 'bench'"
        " FROM generate_series(%s::date, %s::date, interval '1 month') m",
        (SOURCE, start, end),
    )
    conn.execute("ANALYZE")
    refresh_rent_stats(conn, AS_OF, expected_dongs=DONGS)
    conn.commit()
    return [(code, lat, lng) for code, _c8, _gu, lat, lng in dongs]


def frontend_graph(rng: random.Random) -> Graph:
    """S2b 합성 그래프(노선 L0…)의 노선 id를 프런트 id로 바꾼다(계약의 ride.line 열거값).

    노선이 프런트 id보다 많으면 몇 개가 한 id로 합쳐진다. 벤치에는 상관없다.
    """
    graph = synthetic_graph(rng)
    ids = sorted(FRONTEND_LINE_IDS)
    label = {lid: ids[i % len(ids)] for i, lid in enumerate(sorted(graph.lines))}
    lines: dict[str, dict[str, Any]] = {}
    for lid, line in graph.lines.items():
        lines.setdefault(label[lid], {"id": label[lid], "name": label[lid], "headway_min": 5})
        lines[label[lid]]["headway_min"] = line.headway_min or 5
    return parse_graph(
        {
            "version": GRAPH_VERSION,
            "lines": list(lines.values()),
            "stations": [
                {
                    "id": s.id,
                    "name": s.id,
                    "lat": s.lat,
                    "lng": s.lng,
                    "lines": [label[x] for x in s.lines],
                }
                for s in graph.stations.values()
            ],  # fmt: skip
            "edges": [
                {
                    "from": e.src,
                    "to": e.dst,
                    "line": label[e.line],
                    "minutes": e.minutes,
                    "km": e.km,
                    "oneway": True,
                }
                for e in graph.edges
            ],  # fmt: skip
        }
    )


def request_body(rng: random.Random, graph: Graph) -> dict[str, Any]:
    station = rng.choice(list(graph.stations.values()))
    return {
        "destination": {
            "lat": station.lat + rng.uniform(-0.003, 0.003),
            "lng": station.lng + rng.uniform(-0.003, 0.003),
        },
        "budget": {
            "max_deposit": rng.choice([500, 1000, 2000, 3000]),
            "max_rent": rng.choice([50, 60, 70, 80]),
        },
        "max_commute_min": rng.choice([30, 40, 50, 60]),
        "weights": {f: rng.randint(1, 100) for f in ("cost", "commute", "station", "amenity")},
        "area_band": rng.choice(["le33", "33to60", "gt60"]),
        "housing_types": rng.sample(sorted(HOUSING_TYPES), rng.randint(1, 4)),
        "limit": 10,
    }


def summary(times: list[float]) -> dict[str, float]:
    ms = sorted(t * 1000 for t in times)
    p95 = statistics.quantiles(ms, n=20)[18] if len(ms) >= 2 else ms[0]
    return {"p50_ms": round(statistics.median(ms), 1), "p95_ms": round(p95, 1),
            "max_ms": round(ms[-1], 1)}  # fmt: skip


def lambda_event(body: dict[str, Any], url: str = URL) -> dict[str, Any]:
    """API Gateway HTTP API(페이로드 2.0) 이벤트. 배포본과 같은 Mangum 경로로 부른다."""
    return {
        "version": "2.0",
        "routeKey": f"POST {url}",
        "rawPath": url,
        "rawQueryString": "",
        "headers": {"host": "bench.local", "content-type": "application/json"},
        "requestContext": {
            "http": {"method": "POST", "path": url, "sourceIp": "127.0.0.1"},
            "stage": "$default",
        },
        "body": json.dumps(body),
        "isBase64Encoded": False,
    }


def measure(dsn: str, commute: CommuteData, repeats: int, rng: random.Random) -> dict[str, Any]:
    """웜 상태(첫 3번 버림)의 전체 요청 경로(Mangum 핸들러)와 월세 SQL만의 시간."""
    requests = [request_body(rng, commute.graph) for _ in range(repeats + 3)]
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = dsn
    app.dependency_overrides[get_commute_store] = lambda: CommuteStore(commute)
    try:
        full, statuses = [], []
        for i, body in enumerate(requests):
            event = lambda_event(body)
            start = time.perf_counter()
            res = handler(event, None)  # type: ignore[arg-type]  # Lambda 컨텍스트는 쓰지 않는다
            if i >= 3:
                full.append(time.perf_counter() - start)
                statuses.append(res["statusCode"])
        facts = []
        for body in requests[3:]:
            types = [HOUSING_TYPES[t] for t in body["housing_types"]]
            budget = body["budget"]
            start = time.perf_counter()
            with connect_read_only() as conn:
                fetch_area_facts(
                    conn, body["area_band"], types, budget["max_deposit"], budget["max_rent"]
                )
            facts.append(time.perf_counter() - start)
    finally:
        app.dependency_overrides.pop(get_commute_store, None)
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    return {
        "full_request": summary(full),
        "rent_sql_with_connect": summary(facts),
        "statuses": {str(s): statuses.count(s) for s in sorted(set(statuses))},
    }


def run(admin_dsn: str, rows: int = 1_000_000, repeats: int = 50, seed_: int = 42) -> dict:
    rng = random.Random(seed_)  # noqa: S311 — 재현 가능한 합성 데이터용, 보안과 무관
    dsn = create_database(admin_dsn)
    try:
        started = time.perf_counter()
        with psycopg.connect(dsn) as conn:
            apply_migrations(conn)
            reps = seed(conn, rows, rng)
            contracts = conn.execute("SELECT count(*) FROM rent_contract").fetchone()
        seed_s = time.perf_counter() - started
        graph = frontend_graph(rng)
        walks = dong_station_walk({c: (lat, lng) for c, lat, lng in reps}, graph.stations.values())
        result = measure(dsn, CommuteData(graph, walks), repeats, rng)
    finally:
        drop_database(admin_dsn, dsn)
    return {
        "rent_contract_rows": contracts[0] if contracts else 0,
        "dongs": DONGS,
        "stations": len(graph.stations),
        "repeats": repeats,
        "seed_s": round(seed_s, 1),
        **result,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.api.bench")
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--repeats", type=int, default=50)
    args = parser.parse_args(argv)
    admin_dsn = os.environ.get("TEST_DATABASE_URL")
    if not admin_dsn:
        raise SystemExit("TEST_DATABASE_URL(임시 DB를 만들 관리자 접속)이 필요하다")
    logger.info("areas bench: %s", json.dumps(run(admin_dsn, args.rows, args.repeats)))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
