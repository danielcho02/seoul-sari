"""S8a 시뮬레이션 실행기: 페르소나 → 엔진 1위·기준선 3개 → KPI 1~3 → 요약·CSV/JSON·차트 명세.

uv run python -m sari.eval.run --split tuning --seed 1 --out data/eval/tuning-1
    DATABASE_URL·SARI_COMMUTE_GRAPH·SARI_DONG_WALK는 API와 같다(읽기 전용 연결로만 읽는다).
    protocol.py의 빈 값(TODO)을 모두 채워야 돈다. 검증용(--split heldout)은 결과 보고 때 한 번만
    돈다: 시드가 사전 등록 해시와 맞아야 하고, 출력 폴더가 이미 있으면 멈춘다.

엔진은 API(_recommend)와 같은 함수(fetch_area_facts → commute_minutes → hard_filter → rank)를
같은 순서로 부른다. 목적지는 공공데이터 역 좌표이고 사용자 입력이 아니다.
"""

import argparse
import csv
import json
import os
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

import psycopg

from sari.api.areas import CommuteData, load_commute_data
from sari.commute.build import DEFAULT_OUT, DONG_WALK_FILE, rep_points
from sari.commute.calc import CommuteResult, DongWalk, commute_minutes
from sari.commute.graph import Graph
from sari.eval import protocol
from sari.eval.baselines import cheapest_near_gu, cheapest_on_line, nearest_in_budget
from sari.eval.charts import THEMES, chart_specs
from sari.eval.fare import shortest_km_to
from sari.eval.kpi import ARMS, Outcome, PersonaResult, outcome, summarize
from sari.eval.personas import Budget, Persona, generate, resolve_destinations
from sari.eval.protocol import Settings
from sari.recommend import (
    HOUSING_TYPES,
    MIN_BUDGET_SHARE,
    AreaFacts,
    fetch_area_facts,
    hard_filter,
    rank,
)

ALL_HOUSING_TYPES = list(HOUSING_TYPES.values())  # API 기본값(4종 모두)과 같다
GU_TOUCH_DEG = 1e-5  # 경계 단순화로 생긴 약 1m 틈은 맞닿은 구로 본다

# 역마다 가장 가까운 행정동(폴리곤 안이면 거리 0)과 그 폴리곤 안에 있는지.
_STATION_DONG = """
SELECT s.id, n.adm_cd10, n.covers
FROM unnest(%(ids)s::text[], %(lats)s::float8[], %(lngs)s::float8[]) AS s(id, lat, lng)
CROSS JOIN LATERAL (
  SELECT d.adm_cd10::text AS adm_cd10, ST_Covers(d.geom, p.geom) AS covers
  FROM adm_dong d, (SELECT ST_SetSRID(ST_MakePoint(s.lng, s.lat), 4326) AS geom) p
  ORDER BY d.geom <-> p.geom, d.adm_cd10
  LIMIT 1
) n
"""
# 구 = 행정동 코드 앞 5자리(recommend의 구 대체와 같다). 자기 자신도 포함한다.
_GU_NEIGHBORS = """
WITH gu AS (SELECT left(adm_cd10, 5) AS gu, ST_Union(geom) AS geom FROM adm_dong GROUP BY 1)
SELECT a.gu, b.gu FROM gu a JOIN gu b ON ST_DWithin(a.geom, b.geom, %(tol)s)
"""
# 예산 표본: 통계 기간(rent_stats)의 신규 월세 계약 전체. 순서를 고정해 시드만으로 재현된다.
_BUDGETS = """
SELECT area_band, deposit_man, rent_man FROM rent_contract
WHERE rent_kind = 'wolse'
  AND contract_date BETWEEN (SELECT min(period_start) FROM rent_stats)
                        AND (SELECT max(period_end) FROM rent_stats)
ORDER BY natural_key
"""


@dataclass(frozen=True)
class World:
    graph: Graph
    dongs: dict[str, DongWalk]  # 통근 계산용 대표점·가까운 역
    station_dong: dict[str, tuple[str, bool]]  # 역 id → (가장 가까운 동, 그 동 폴리곤 안인가)
    gu_neighbors: dict[str, set[str]]  # 구 코드 → 맞닿은 구(자기 포함)


def load_world(conn: psycopg.Connection, data: CommuteData) -> World:
    stations = list(data.graph.stations.values())
    params = {
        "ids": [s.id for s in stations],
        "lats": [s.lat for s in stations],
        "lngs": [s.lng for s in stations],
    }
    station_dong = {
        sid: (code, covers) for sid, code, covers in conn.execute(_STATION_DONG, params)
    }
    neighbors: dict[str, set[str]] = defaultdict(set)
    for a, b in conn.execute(_GU_NEIGHBORS, {"tol": GU_TOUCH_DEG}):
        neighbors[a].add(b)
    if not station_dong or not neighbors:
        raise ValueError("adm_dong이 비어 있다(S1a 적재 먼저)")
    return World(data.graph, dict(data.dongs), station_dong, dict(neighbors))


def load_budgets(conn: psycopg.Connection) -> list[Budget]:
    budgets = [Budget(*row) for row in conn.execute(_BUDGETS)]
    if not budgets:
        raise ValueError("통계 기간의 신규 월세 계약이 없다(S1b 적재 먼저)")
    return budgets


def engine_pick(
    facts: Mapping[str, AreaFacts],
    commutes: Mapping[str, CommuteResult],
    p: Persona,
    weights: Mapping[str, float],
) -> str | None:
    """API와 같은 하드 필터·가중합 순위의 1위. 하드 필터를 통과한 동이 없으면 None(실패)."""
    candidates, _ = hard_filter(facts, commutes, p.max_commute_min, MIN_BUDGET_SHARE)
    return rank(candidates, weights)[0].candidate.facts.adm_cd10 if candidates else None


def _line_dongs(world: World, station: str) -> set[str]:
    """목적지 역과 같은 노선의 역이 폴리곤 안에 있는 행정동."""
    lines = set(world.graph.stations[station].lines)
    return {
        code
        for sid, (code, covers) in world.station_dong.items()
        if covers and lines & set(world.graph.stations[sid].lines)
    }


def evaluate(
    conn: psycopg.Connection, world: World, personas: Iterable[Persona], s: Settings
) -> list[PersonaResult]:
    points = {code: (d.lat, d.lng) for code, d in world.dongs.items()}
    results = []
    for p in personas:
        batch = commute_minutes(world.graph, p.lat, p.lng, world.dongs)
        facts, src = fetch_area_facts(
            conn, p.area_band, ALL_HOUSING_TYPES, p.max_deposit, p.max_rent
        )
        if src.period_start is None:  # 빈 DB를 "예산 안 동이 없다"로 세지 않는다
            raise ValueError("월세 통계가 없다(S1b 적재 먼저)")
        dest_gu = world.station_dong[p.station][0][:5]
        picks = {
            "engine": engine_pick(facts, batch.dongs, p, s.weights),
            "B1": nearest_in_budget(p, facts, points),
            "B2": cheapest_near_gu(facts, world.gu_neighbors[dest_gu]),
            "B3": cheapest_on_line(p, facts, _line_dongs(world, p.station)),
        }
        km = shortest_km_to(world.graph, p.station)
        arms: dict[str, Outcome | None] = {}
        for arm, code in picks.items():
            rent = None if code is None else facts[code].rent
            if code is None or rent is None or code not in batch.dongs:
                if code is not None:  # 고른 동의 시세·통근이 없으면 결과가 틀린다
                    raise ValueError(f"{arm}이 고른 동 {code}에 시세나 통근 값이 없다")
                arms[arm] = None
            else:
                arms[arm] = outcome(code, p, rent, batch.dongs[code], km, s)
        results.append(PersonaResult(p, arms))
    return results


_OUTCOME_COLUMNS = [
    "persona_id", "arm", "empty", "adm_cd10", "cost", "cost_cap", "minutes", "conditions",
    "met_deposit", "met_rent", "met_commute", "met_area", "fare_km", "fare_won",
]  # fmt: skip


def _outcome_rows(results: Iterable[PersonaResult]) -> list[dict[str, Any]]:
    rows = []
    for r in results:
        for arm in ARMS:
            o = r.arms[arm]
            row: dict[str, Any] = {"persona_id": r.persona.id, "arm": arm, "empty": int(o is None)}
            if o is not None:
                deposit, rent, commute, area = (int(v) for v in o.met)
                row |= {
                    "adm_cd10": o.adm_cd10, "cost": o.cost, "cost_cap": o.cost_cap,
                    "minutes": o.minutes, "conditions": o.conditions, "met_deposit": deposit,
                    "met_rent": rent, "met_commute": commute, "met_area": area,
                    "fare_km": o.fare_km, "fare_won": o.fare_won,
                }  # fmt: skip
            rows.append(row)
    return rows


def _write_csv(path: Path, columns: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> None:
    # 한국어 Windows Excel에서 바로 열리게 BOM을 붙인다. 빈 추천 행의 값 칸은 비운다.
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, restval="")
        writer.writeheader()
        writer.writerows(rows)


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), "utf-8")


def write_results(
    out: Path,
    personas: Sequence[Persona],
    results: Sequence[PersonaResult],
    summary: Mapping[str, Any],
) -> None:
    """personas.csv · outcomes.csv(페르소나 × 4방법) · summary.json · charts.json(라이트·다크)."""
    out.mkdir(parents=True, exist_ok=True)
    _write_csv(
        out / "personas.csv", [f.name for f in fields(Persona)], [asdict(p) for p in personas]
    )
    _write_csv(out / "outcomes.csv", _OUTCOME_COLUMNS, _outcome_rows(results))
    _write_json(out / "summary.json", summary)
    _write_json(out / "charts.json", {theme: chart_specs(summary, theme) for theme in THEMES})


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sari.eval.run")
    parser.add_argument("--split", choices=("tuning", "heldout"), required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    s = protocol.settings()  # 사전 등록 값이 비어 있으면 여기서 멈춘다
    if args.split == "heldout" and args.out.exists():
        raise SystemExit(f"검증용 결과가 이미 있다({args.out}). 검증용은 한 번만 돌린다")
    graph_path = Path(os.environ.get("SARI_COMMUTE_GRAPH", DEFAULT_OUT))
    walk_path = Path(os.environ.get("SARI_DONG_WALK", graph_path.parent / DONG_WALK_FILE))
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.read_only = True
        world = load_world(conn, load_commute_data(graph_path, walk_path, rep_points(conn)))
        personas = generate(
            args.split,
            args.seed,
            s.n_personas,
            resolve_destinations(world.graph, protocol.DESTINATIONS),
            load_budgets(conn),
            s.max_commute_choices,
            heldout_sha256=protocol.HELDOUT_SEED_SHA256,
        )
        results = evaluate(conn, world, personas, s)
    summary = summarize(results, s)
    summary["settings"] |= {"split": args.split, "seed": args.seed}
    write_results(args.out, personas, results, summary)
    print(f"{args.split} seed={args.seed}: 페르소나 {len(personas)}명 → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
