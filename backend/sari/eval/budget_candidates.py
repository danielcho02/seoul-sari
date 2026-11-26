"""#92 PRD 5.3 측정: 부록 B 페르소나 3명 × 상위 3동, 동마다 예산 안 건물 후보 수.

규칙은 새로 만들지 않는다. 상위 동은 S4 엔진(fetch_area_facts → commute_minutes → hard_filter →
rank)이, 후보 수는 S6b 퍼널(fetch_building_rows → run_funnel)이 정한다. "예산 안 후보"는 하드
필터를 모두 통과한 건물 수(FunnelCounts.commute)다. 모자란 동의 판정은 shortage_reason과 같다.

uv run python -m sari.eval.budget_candidates
    DATABASE_URL·SARI_COMMUTE_GRAPH·SARI_DONG_WALK는 API와 같다(읽기 전용 연결로만 읽는다).
"""

import sys
from typing import NamedTuple

import psycopg

from sari.api.areas import CommuteData, CommuteStore
from sari.api.errors import AppError
from sari.commute.calc import commute_minutes
from sari.commute.graph import Graph
from sari.eval.personas import Persona, resolve_destinations
from sari.recommend import (
    FACTORS,
    HOUSING_TYPES,
    MIN_BUDGET_SHARE,
    connect_read_only,
    fetch_area_facts,
    hard_filter,
    rank,
)
from sari.recommend_buildings import (
    BUILDING_TYPES,
    MIN_CANDIDATES,
    Filters,
    FunnelCounts,
    ShortageReason,
    fetch_building_rows,
    run_funnel,
    shortage_reason,
)

TOP_DONGS = 3
TARGET = 7  # PRD 5.3 측정 목표: 9곳 가운데 7곳 이상
# docs/plan.md 부록 B: (id, 목적지 역, 보증금, 월세, 최대 통근, 면적, 중요도 주거비/통근/역/편의)
_APPENDIX_B = (
    ("P1", "서울대입구", 1000, 60, 40, "le33", (40, 35, 15, 10)),
    ("P2", "강남", 3000, 80, 45, "33to60", (20, 50, 20, 10)),
    ("P3", "광화문", 2000, 70, 50, "le33", (25, 25, 25, 25)),
)


class DongCount(NamedTuple):
    adm_cd10: str
    name: str
    counts: FunnelCounts
    reason: ShortageReason | None


def appendix_b(graph: Graph) -> list[tuple[Persona, dict[str, int]]]:
    """부록 B 페르소나와 중요도. 목적지는 통근 그래프의 역 좌표다."""
    stations = resolve_destinations(graph, [row[1] for row in _APPENDIX_B])
    return [
        (
            Persona(pid, s.id, s.name, s.lat, s.lng, deposit, rent, commute, band),
            dict(zip(FACTORS, weights, strict=True)),
        )
        for (pid, _, deposit, rent, commute, band, weights), s in zip(
            _APPENDIX_B, stations, strict=True
        )
    ]


def measure_persona(
    conn: psycopg.Connection, data: CommuteData, p: Persona, weights: dict[str, int]
) -> list[DongCount]:
    """API와 같은 순서로 상위 동을 고르고(주거유형 4종), 그 동의 건물 퍼널을 센다(건물 3종)."""
    batch = commute_minutes(data.graph, p.lat, p.lng, data.dongs)
    facts, _ = fetch_area_facts(
        conn, p.area_band, list(HOUSING_TYPES.values()), p.max_deposit, p.max_rent
    )
    candidates, _ = hard_filter(facts, batch.dongs, p.max_commute_min, MIN_BUDGET_SHARE)
    top = rank(candidates, weights)[:TOP_DONGS]
    codes = [r.candidate.facts.adm_cd10 for r in top]
    rows = fetch_building_rows(
        conn, codes, list(BUILDING_TYPES.values()), p.area_band, data.graph_sha256,
        data.graph.stations,
    )  # fmt: skip
    walks = {code: data.dongs[code] for code in codes}
    walks.update({r.key: r.walk for rs in rows.values() for r in rs if r.walk is not None})
    by_point = commute_minutes(data.graph, p.lat, p.lng, walks).dongs
    filters = Filters(p.max_deposit, p.max_rent, None, p.max_commute_min)
    out = []
    for r in top:
        code = r.candidate.facts.adm_cd10
        # 건수만 세므로 동 점수(dong_scores)는 필요 없다
        _, counts = run_funnel(rows.get(code, []), by_point, by_point.get(code), None, filters)
        reason = shortage_reason(counts, building_types=True)
        out.append(DongCount(code, r.candidate.facts.name, counts, reason))
    return out


def count_enough(dongs: list[DongCount]) -> int:
    """후보가 MIN_CANDIDATES개 이상인 동 수."""
    return sum(d.reason is None for d in dongs)


def _measure_all() -> tuple[int, int]:
    enough = total = 0
    with connect_read_only() as conn:
        data = CommuteStore().get(conn)
        for persona, weights in appendix_b(data.graph):
            dongs = measure_persona(conn, data, persona, weights)
            for d in dongs:
                note = "" if d.reason is None else f" ({d.reason})"
                print(
                    f"{persona.id} {d.name} {d.adm_cd10}: 후보 {d.counts.commute}개{note}"
                    f" [건물 {d.counts.buildings} → 면적 {d.counts.area_band}"
                    f" → 예산 {d.counts.budget}]"
                )
            enough += count_enough(dongs)
            total += len(dongs)
    return enough, total


def main() -> int:
    try:
        enough, total = _measure_all()
    except (AppError, psycopg.Error, RuntimeError, ValueError) as e:
        print(f"측정 실패: {e}", file=sys.stderr)
        return 1
    if total == 0:
        # 상위 동이 없는 것과 데이터가 없는 것을 0/0으로 섞지 않는다.
        print("상위 동이 0곳이다. DB 적재 여부를 확인한다", file=sys.stderr)
        return 1
    print(f"{enough}/{total}곳에서 후보 {MIN_CANDIDATES}개 이상 (목표 {TARGET}/9)")
    if total != 9:
        print(f"주의: 상위 동이 9곳이 아니라 {total}곳이다(분모를 채우지 않는다)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
