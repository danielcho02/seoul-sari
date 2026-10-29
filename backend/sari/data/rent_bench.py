"""S1b rent_stats 새로 고침·예산 쿼리 벤치마크(로컬, 합성 데이터).

TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres \\
  uv run python -m sari.data.rent_bench [--rows 1000000] [--repeats 3]

임시 DB를 만들어 행정동 427개·법정동 467개(40개는 두 동이 공유)·24개월 계약 rows건을 넣고
refresh_rent_stats의 벽시계 시간, 예산 비율 쿼리와 rent_stats 조회의 서버 실행 시간
(EXPLAIN ANALYZE 7회 중 최솟값)을 잰 뒤 DB를 지운다. 적재 최대 메모리는 재지 않는다.
"""

import argparse
import os
import re
import time
import uuid
from datetime import date
from typing import LiteralString

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from sari.data.rent import SOURCE, refresh_rent_stats, stats_period, type_mask
from sari.db.migrate import apply_migrations

DONGS, SHARED = 427, 40
AS_OF = date(2026, 10, 19)  # 통계 기간 2025-09-01 ~ 2026-08-31
FIRST = date(2024, 10, 1)  # 24개월
EXPLAIN_RUNS = 7

# 법정동마다 가격 수준이 다르고 10건에 1건은 전세(월세 0)다. 면적 15~94㎡(세 구간 모두).
_CONTRACTS = """
INSERT INTO rent_contract (natural_key, contract_month, beop_cd10, housing_type, area_m2,
                           deposit_man, rent_man, contract_date, new_renewal)
SELECT md5(g::text) || md5((-g)::text), to_char(x.d, 'YYYY-MM'), x.b,
       (ARRAY['아파트', '오피스텔', '연립다세대', '단독다가구'])[1 + (g / 7) %% 4],
       15 + (g * 13) %% 80, 300 * (1 + g %% 4),
       CASE WHEN g %% 10 = 0 THEN 0 ELSE 25 + (g * 31) %% 41 END, x.d, '신규'
FROM generate_series(1, %(rows)s) AS g
CROSS JOIN LATERAL (
  SELECT %(first)s::date + (g * 7) %% 730 AS d, (%(beops)s::text[])[1 + g %% %(nb)s] AS b
) x
"""
BUDGET = """
SELECT m.adm_cd10,
       count(*) FILTER (WHERE c.deposit_man <= 1000 AND c.rent_man <= 60), count(*)
FROM rent_contract c JOIN adm_beop_map m USING (beop_cd10)
WHERE c.rent_kind = 'wolse' AND c.area_band = 'le33'
  AND c.housing_type = ANY(ARRAY['오피스텔', '연립다세대', '단독다가구'])
  AND c.contract_date BETWEEN %(start)s AND %(end)s
GROUP BY m.adm_cd10
"""
LOOKUP = "SELECT * FROM rent_stats WHERE type_mask = %(mask)s AND area_band = 'le33'"


def seed(conn: psycopg.Connection, rows: int) -> None:
    dongs = [(f"11{110 + i * 25 // DONGS * 10:03d}{i:05d}", i) for i in range(DONGS)]
    conn.execute(
        "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom, rep_point,"
        " code_base_date) SELECT c, right(c, 8), left(c, 5), left(c, 5), c,"
        " ST_Multi(ST_MakeEnvelope(127, 37.5, 127.01, 37.51, 4326)),"
        " ST_SetSRID(ST_MakePoint(127.005, 37.505), 4326), '2026-07-01' FROM unnest(%s::text[]) c",
        ([c for c, _ in dongs],),
    )
    # 동마다 제 법정동 하나. 법정동 40개를 더 만들어 이웃한 두 동이 함께 쓴다(공유 법정동).
    pairs = [(c, f"{c[:5]}{i:05d}") for c, i in dongs]
    for i in range(SHARED):
        shared = f"{dongs[i][0][:5]}9{i:04d}"
        pairs += [(dongs[i][0], shared), (dongs[i + 1][0], shared)]
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO adm_beop_map VALUES (%s, %s, 'x', '2026-07-01')", pairs)
    beops = sorted({b for _, b in pairs})
    conn.execute(_CONTRACTS, {"rows": rows, "first": FIRST, "beops": beops, "nb": len(beops)})
    conn.execute(
        "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
        " SELECT %s, contract_month, count(*), '', 'bench' FROM rent_contract GROUP BY 2",
        (SOURCE,),
    )
    conn.commit()
    conn.autocommit = True  # VACUUM은 트랜잭션 밖에서만 돈다
    conn.execute("VACUUM ANALYZE")


def _server_ms(conn: psycopg.Connection, query: LiteralString, params: dict) -> float:
    times = []
    for _ in range(EXPLAIN_RUNS):
        plan = conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + query, params).fetchall()
        found = re.search(r"Execution Time: ([\d.]+)", plan[-1][0])
        if not found:
            raise LookupError(f"EXPLAIN ANALYZE 출력에 실행 시간이 없다: {plan[-1][0]!r}")
        times.append(float(found.group(1)))
    return min(times)


def run(dsn: str, rows: int, repeats: int) -> None:
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        seed(conn, rows)
        start, end = stats_period(AS_OF, 2, 12)
        refresh = []
        for _ in range(repeats):
            t0 = time.perf_counter()
            with conn.transaction():
                refresh_rent_stats(conn, AS_OF)
            refresh.append(time.perf_counter() - t0)
        conn.execute("VACUUM ANALYZE rent_stats")
        print(f"rows={rows} refresh_rent_stats s: {', '.join(f'{t:.1f}' for t in refresh)}")
        budget = _server_ms(conn, BUDGET, {"start": start, "end": end})
        print(f"budget query ms (min of {EXPLAIN_RUNS}): {budget:.1f}")
        mask = type_mask(["오피스텔", "연립다세대"])
        print(f"rent_stats lookup ms: {_server_ms(conn, LOOKUP, {'mask': mask}):.1f}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.data.rent_bench")
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    admin = os.environ["TEST_DATABASE_URL"]
    db = f"sari_bench_{uuid.uuid4().hex[:8]}"
    dsn, name = make_conninfo(admin, dbname=db), sql.Identifier(db)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))
    try:
        run(dsn, args.rows, args.repeats)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))


if __name__ == "__main__":
    main()
