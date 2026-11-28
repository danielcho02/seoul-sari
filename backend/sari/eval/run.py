"""S8a 시뮬레이션 실행기: 페르소나 → 엔진 1위·기준선 6개(헤드라인 ①~④, 보조 ⑤⑥)·상위 5 목록
→ KPI 1·2·조건 충족률 → 요약·CSV/JSON·차트 명세.
S8b 하위 명령: 참가자 원자료 검증, 보고서 렌더링(K2 판정 스크립트 포함, 아래 "S8b" 절).

uv run python -m sari.eval.run --split tuning --seed 1 --out data/eval/tuning-1
    DATABASE_URL·SARI_COMMUTE_GRAPH·SARI_DONG_WALK는 API와 같다(읽기 전용 연결로만 읽는다).
    protocol.py의 빈 값(TODO)을 모두 채워야 돈다. 검증용(--split heldout)은 결과 보고 때 한 번만
    돈다: 시드가 사전 등록 해시와 맞아야 하고, 출력 폴더가 이미 있거나 그 해시가 실행 기록
    (HELDOUT_LOG, 커밋한다)에 있으면 멈춘다.

엔진은 API(_recommend)와 같은 함수(fetch_area_facts → commute_minutes → hard_filter → rank)를
같은 순서로 부른다. 목적지는 공공데이터 역 좌표이고 사용자 입력이 아니다.
"""

import argparse
import csv
import io
import json
import math
import os
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from sari.api.areas import CommuteData, load_commute_data
from sari.api.schemas import MAX_DEPOSIT_MAN, MAX_RENT_MAN
from sari.commute.build import DEFAULT_OUT, DONG_WALK_FILE, file_sha256, rep_points
from sari.commute.calc import CommuteResult, DongWalk, commute_minutes
from sari.commute.graph import Graph, Station
from sari.eval import protocol
from sari.eval.baselines import (
    cheapest_near_gu,
    cheapest_on_line,
    cheapest_within_commute_radius,
    commute_sorted,
    in_budget,
    nearest_in_budget,
    rent_sorted,
)
from sari.eval.charts import THEMES, chart_specs, participant_chart_specs
from sari.eval.fare import shortest_km_to
from sari.eval.kpi import ARMS, Outcome, PersonaResult, outcome, summarize
from sari.eval.participant_kpi import Validity, analyze
from sari.eval.participants import (
    COLUMNS,
    TOOLS,
    Participant,
    ParticipantDataError,
    expected_order,
    load_participants,
    task_of,
)
from sari.eval.personas import Budget, Persona, generate, resolve_destinations, seed_digest
from sari.eval.protocol import TOP_N, Settings, Task
from sari.eval.report import render
from sari.eval.synthetic import synthetic_analysis, synthetic_summary
from sari.recommend import (
    HOUSING_TYPES,
    MIN_BUDGET_SHARE,
    SIZE_BAND,
    AreaFacts,
    fetch_area_facts,
    hard_filter,
    rank,
)

ALL_HOUSING_TYPES = list(HOUSING_TYPES.values())  # API 기본값(4종 모두)과 같다
GU_TOUCH_DEG = 1e-5  # 경계 단순화로 생긴 약 1m 틈은 맞닿은 구로 본다
# 검증용 실행 기록(추가만 한다). 저장소에 커밋해 다른 폴더·클론에서 다시 돌리는 것도 막는다.
HELDOUT_LOG = Path(__file__).resolve().parents[3] / "docs" / "eval" / "heldout-runs.tsv"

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
# API 입력 상한 밖 계약은 뺀다(그 예산의 페르소나는 실제 서비스에서 422를 받는다).
_BUDGETS = """
SELECT area_band, deposit_man, rent_man FROM rent_contract
WHERE rent_kind = 'wolse'
  AND contract_date BETWEEN (SELECT min(period_start) FROM rent_stats)
                        AND (SELECT max(period_end) FROM rent_stats)
  AND deposit_man <= %(max_deposit)s AND rent_man <= %(max_rent)s
ORDER BY natural_key
"""
# 실행에 쓴 데이터의 기준(재현용). 엔진 전환율은 recommend와 같이 규모 구간별 최신 달이다.
_VINTAGE = """
SELECT (SELECT min(period_start) FROM rent_stats), (SELECT max(period_end) FROM rent_stats),
       (SELECT max(computed_at)::date FROM rent_stats),
       (SELECT max(computed_at)::date FROM dong_score)
"""
_ENGINE_RATES = """
SELECT DISTINCT ON (size_band) size_band, month, rate_pct FROM conversion_rate
WHERE region = '서울' ORDER BY size_band, month DESC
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
    bounds = {"max_deposit": MAX_DEPOSIT_MAN, "max_rent": MAX_RENT_MAN}
    budgets = [Budget(*row) for row in conn.execute(_BUDGETS, bounds)]
    if not budgets:
        raise ValueError("통계 기간의 신규 월세 계약이 없다(S1b 적재 먼저)")
    return budgets


def _day(value: Any) -> str | None:
    return None if value is None else value.isoformat()


def data_vintage(conn: psycopg.Connection) -> dict[str, Any]:
    """어떤 데이터로 돌렸는지(페르소나 예산·엔진 결과가 DB 내용에 달려 있다)."""
    start, end, rent_computed, scores_computed = conn.execute(_VINTAGE).fetchone() or (None,) * 4
    rates = {band: (month, pct) for band, month, pct in conn.execute(_ENGINE_RATES)}
    return {
        "rent_period": [_day(start), _day(end)],
        "rent_computed": _day(rent_computed),
        "scores_computed": _day(scores_computed),
        "engine_rate": {
            band: {"month": f"{rates[size][0]:%Y-%m}", "pct": float(rates[size][1])}
            for band, size in SIZE_BAND.items()
            if size in rates
        },
    }


def engine_ranking(
    facts: Mapping[str, AreaFacts],
    commutes: Mapping[str, CommuteResult],
    p: Persona,
    weights: Mapping[str, float],
) -> list[str]:
    """API와 같은 하드 필터·가중합 순위(1위가 엔진 팔). 통과한 동이 없으면 빈 목록(실패)."""
    candidates, _ = hard_filter(facts, commutes, p.max_commute_min, MIN_BUDGET_SHARE)
    return [r.candidate.facts.adm_cd10 for r in rank(candidates, weights)] if candidates else []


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
        if src.rate_pct is None:  # 엔진의 주거비 점수가 조용히 예산 비율만으로 바뀐다
            raise ValueError(f"엔진 전환율이 없다({p.area_band}). R-ONE 전환율을 먼저 적재한다")
        dest_gu = world.station_dong[p.station][0][:5]
        km = shortest_km_to(world.graph, p.station)
        # ⑤⑥·상위 5 목록은 통근 값과 운임 거리가 다 나오는 동만 본다. 가장 가까운 역은 승차역이
        # 아니라 통근 값이 있어도 운임 거리가 없을 수 있다. 보조 계산 하나로 (검증용) 실행이 멈추지
        # 않게 한다. 헤드라인 팔(엔진 1위, ①~④)은 지금처럼 값이 없으면 멈춘다.
        minutes = {
            c: r.minutes
            for c, r in batch.dongs.items()
            if math.isfinite(r.minutes) and (r.mode == "walk_only" or r.nearest_station in km)
        }
        ranking = engine_ranking(facts, batch.dongs, p, s.weights)
        lists = {
            "engine": [c for c in ranking if c in minutes],
            "rent": rent_sorted(p, facts, minutes),
            "commute": commute_sorted(p, facts, minutes),
        }
        picks = {
            "engine": next(iter(ranking), None),
            "B1": nearest_in_budget(p, facts, points),
            "B2": cheapest_near_gu(facts, world.gu_neighbors[dest_gu]),
            "B3": cheapest_on_line(p, facts, _line_dongs(world, p.station)),
            "B4": cheapest_within_commute_radius(p, facts, points),
            "B5": next(iter(lists["rent"]), None),
            "B6": next(iter(lists["commute"]), None),
        }
        arms: dict[str, Outcome | None] = {}
        for arm, code in picks.items():
            rent = None if code is None else facts[code].rent
            if code is None or rent is None or code not in batch.dongs:
                if code is not None:  # 고른 동의 시세·통근이 없으면 결과가 틀린다
                    raise ValueError(f"{arm}이 고른 동 {code}에 시세나 통근 값이 없다")
                arms[arm] = None
            else:
                arms[arm] = outcome(code, p, rent, batch.dongs[code], km, s)
        top = {
            key: tuple(
                outcome(code, p, rent, batch.dongs[code], km, s)
                for code in codes[:TOP_N]
                if (rent := facts[code].rent) is not None  # 세 목록 모두 시세가 있는 동만 담는다
            )
            for key, codes in lists.items()
        }
        results.append(PersonaResult(p, arms, top))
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


def _csv_text(columns: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, restval="")  # 빈 추천 행의 값 칸은 비운다
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _json_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)


def write_results(
    out: Path,
    personas: Sequence[Persona],
    results: Sequence[PersonaResult],
    summary: Mapping[str, Any],
) -> None:
    """personas.csv · outcomes.csv(페르소나 × 7방법) · summary.json · charts.json(라이트·다크).

    내용을 모두 만든 뒤에 폴더를 만든다. 중간에 실패하면 반쯤 쓴 검증용 폴더가 남지 않는다.
    """
    files = {
        "personas.csv": _csv_text([f.name for f in fields(Persona)], [asdict(p) for p in personas]),
        "outcomes.csv": _csv_text(_OUTCOME_COLUMNS, _outcome_rows(results)),
        "summary.json": _json_text(summary),
        "charts.json": _json_text({theme: chart_specs(summary, theme) for theme in THEMES}),
    }
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        # CSV는 한국어 Windows Excel에서 바로 열리게 BOM을 붙인다.
        encoding = "utf-8-sig" if name.endswith(".csv") else "utf-8"
        (out / name).write_text(text, encoding=encoding, newline="")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - 고정 인자, 셸 없음
        ["git", *args],  # noqa: S607 - PATH의 git
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    ).stdout


def git_sha(repo: Path = Path(__file__).parent) -> str:
    """실행한 코드의 커밋(추적하는 파일에 커밋 안 한 변경이 있으면 끝에 -dirty).

    추적하지 않는 파일(검증용 시작 표식, data/derived 그래프, 출력 폴더)은 dirty로 보지 않는다.

    git이 없거나 저장소 밖이면 "unknown"이고 실행은 막지 않는다.
    """
    try:
        sha = _git(repo, "rev-parse", "HEAD").strip()
        dirty = _git(repo, "status", "--porcelain", "--untracked-files=no").strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if not sha:
        return "unknown"
    return f"{sha}-dirty" if dirty else sha


def _heldout_logged(digest: str) -> bool:
    if not HELDOUT_LOG.exists():
        return False
    lines = HELDOUT_LOG.read_text(encoding="utf-8").splitlines()
    return any(line.split("\t")[0] == digest for line in lines)


def _log_heldout(digest: str, out: Path, sha: str) -> None:
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    with HELDOUT_LOG.open("a", encoding="utf-8", newline="") as f:
        f.write(f"{digest}\t{stamp}\t{out}\t{sha}\n")


def _claim_heldout(digest: str) -> None:
    """검증용 시작 표식을 배타적으로 만든다. 겹쳐 시작한 두 번째 실행은 계산 전에 멈춘다.

    표식은 지우지 않는다. 계산 중 실패해 결과가 없으면 사람이 확인하고 지운 뒤 다시 돌린다.
    """
    marker = HELDOUT_LOG.parent / f"heldout-{digest}.started"
    try:
        with marker.open("x", encoding="utf-8") as f:
            f.write(datetime.now(UTC).isoformat(timespec="seconds") + "\n")
    except FileExistsError:
        raise SystemExit(
            f"검증용 실행이 이미 시작됐다({marker}). 검증용은 한 번만 돌린다. 앞 실행이 실패했다면"
            " 결과 폴더가 없는지 확인하고, 이 표식을 지우고, 그 사실을 S8b 보고서에 적은 뒤"
            " 다시 돌린다"
        ) from None


# ── S8b: 참가자 원자료와 보고서 ─────────────────────────────
#
# uv run python -m sari.eval.run participants-template --out <빈 원자료.csv>
# uv run python -m sari.eval.run check-participants <원자료.csv>
# uv run python -m sari.eval.run report --sim <시뮬레이션 출력 폴더> [--participants <원자료.csv>]
#     [--changes <팀이 적은 변경.md>] --out <보고서.md>
# uv run python -m sari.eval.run report --synthetic <시드> --out <예시.md>   (합성 데이터 예시)
#
# 보고서 옆에 같은 이름의 .charts.json(시뮬레이션·참가자 차트, 라이트·다크)을 쓴다.
# 참가자가 집·통근을 적었으면 통근 외부 정답에 통근 모델이 필요하다
# (DATABASE_URL·SARI_COMMUTE_GRAPH·SARI_DONG_WALK, 읽기 전용). 모델 값은 메모리에서 오차
# 통계로만 쓰고 파일에 남기지 않는다.

_DONG_NAMES = "SELECT gu_name, dong_name, adm_cd10::text FROM adm_dong"


def _dong_codes(conn: psycopg.Connection) -> dict[tuple[str | None, str | None], str]:
    rows = [((gu, dong), code) for gu, dong, code in conn.execute(_DONG_NAMES)]
    codes = dict(rows)
    if len(codes) != len(rows):  # 같은 구·동 이름이 둘이면 어느 동인지 모른다
        raise ValueError("adm_dong에 같은 (구, 행정동) 이름이 둘 이상 있다")
    return codes


def participant_model_minutes(
    conn: psycopg.Connection, data: CommuteData, people: Sequence[Participant]
) -> dict[str, float | None]:
    """참가자 집(구·행정동 이름) 대표점 → 평소 가는 역의 통근 모델 분. 닿지 않으면 None.

    구·행정동 이름이 2026-07-01 기준 행정동에 없으면 멈춘다(오타는 원자료를 고친다). 역 이름이
    통근 그래프의 역 하나로 풀리지 않으면(서울 밖, 같은 이름 여럿, 없는 역) None이고 보고서의
    "모델이 값을 내지 못한 참가자"로 센다. 오류·경고에 역 칸의 글을 옮겨 적지 않는다.
    """
    reported = [p for p in people if p.commute_minutes is not None]
    codes = _dong_codes(conn)
    unknown = sorted(p.id for p in reported if (p.home_gu, p.home_dong) not in codes)
    if unknown:
        raise ValueError(f"구·행정동 이름이 adm_dong(2026-07-01 기준)에 없는 참가자: {unknown}")
    stations: dict[str, Station | None] = {}
    for name in {p.commute_station or "" for p in reported}:
        try:
            stations[name] = resolve_destinations(data.graph, [name])[0]
        except ValueError:  # 서울 밖(판교 등)·같은 이름 여럿·없는 역: 모델 값 없음으로 센다
            stations[name] = None
    out: dict[str, float | None] = {}
    for p in reported:
        code = codes[(p.home_gu, p.home_dong)]
        station = stations[p.commute_station or ""]
        walk = data.dongs.get(code)
        result = (
            None
            if walk is None or station is None
            else commute_minutes(data.graph, station.lat, station.lng, {code: walk}).dongs.get(code)
        )
        out[p.id] = result.minutes if result is not None and math.isfinite(result.minutes) else None
    return out


def candidate_validity(
    conn: psycopg.Connection,
    data: CommuteData,
    people: Sequence[Participant],
    tasks: Mapping[str, Task],
) -> tuple[Validity, dict[str, int], list[str | None] | None]:
    """K2 판정 스크립트(#56 2행). 과제마다 유효 동 = 그 동의 보증금·월세 중앙값이 둘 다 예산 안
    (시뮬레이션과 같은 값, 표본이 적으면 구·서울 대체값)이고 통근 모델 ≤ 최대 통근인 동.

    참가자가 고른 후보는 (구, 행정동) 이름으로 찾고 그 도구로 푼 과제(순서 번호)로 판정한다.
    이름이 2026-07-01 기준 행정동에 없으면 멈춘다(원자료를 고친다). 과제별 유효 동 수도 돌려준다
    (#56 3행: 5곳 미만이면 그 과제를 K2에서 뺀다)와 판정에 쓴 월세 통계 기간 [시작, 끝]도
    돌려준다(tasks가 비면 기간은 None). 목적지 역이 풀리지 않거나 월세 통계가 없으면 None을 돌려주지
    않고 ValueError로 멈춘다. 판정 결과는 메모리에서 집계에만 쓴다.
    """
    codes = _dong_codes(conn)
    unknown = sorted(
        {
            p.id
            for p in people
            for t in TOOLS
            for c in getattr(p, f"{t}_candidates")
            if c is not None and c not in codes
        }
    )
    if unknown:
        raise ValueError(
            f"후보 구·행정동 이름이 adm_dong(2026-07-01 기준)에 없는 참가자: {unknown}"
        )
    valid: dict[str, set[str]] = {}
    period: list[str | None] | None = None
    for name, task in tasks.items():
        try:
            station = resolve_destinations(data.graph, [task.station or ""])[0]
        except ValueError as err:
            raise ValueError(f"과제 {name}의 목적지 역({task.station}): {err}") from None
        facts, src = fetch_area_facts(
            conn, task.area_band, ALL_HOUSING_TYPES, task.max_deposit, task.max_rent
        )
        # 빈 DB를 "유효 동 5곳 미만"(과제 설계 탓)으로 세지 않는다. evaluate()와 같은 멈춤
        if src.period_start is None or src.period_end is None:
            raise ValueError("월세 통계가 없다(S1b 적재 먼저)")
        period = [_day(src.period_start), _day(src.period_end)]  # rent_stats 전체라 과제마다 같다
        commutes = commute_minutes(data.graph, station.lat, station.lng, data.dongs).dongs
        valid[name] = {
            code
            for code, f in facts.items()
            if in_budget(f.rent, task)
            and code in commutes
            and commutes[code].minutes <= task.max_commute_min
        }
    validity = {
        p.id: {
            t: tuple(
                None if c is None else codes[c] in valid[task_of(p.order, t)]
                for c in getattr(p, f"{t}_candidates")
            )
            for t in TOOLS
        }
        for p in people
    }
    return validity, {name: len(v) for name, v in valid.items()}, period


def _load_checked(path: Path) -> tuple[Participant, ...]:
    try:
        return load_participants(path)
    except ParticipantDataError as err:
        raise SystemExit(str(err)) from None


def _participant_inputs(
    people: Sequence[Participant],
) -> tuple[
    dict[str, float | None], Validity | None, dict[str, int] | None, list[str | None] | None
]:
    """통근 모델 값(K5)과 K2 판정 스크립트 결과(유효 여부, 과제별 유효 동 수, 월세 통계 기간).
    과제 목적지 역이 하나라도 미정이면 K2 스크립트 판정은 None(보류)이고, 집·통근을 적은
    참가자도 없으면 DB를 열지 않는다."""
    reported = any(p.commute_minutes is not None for p in people)
    judge = all(task.station is not None for task in protocol.TASKS.values())
    if not reported and not judge:
        return {}, None, None, None
    if "DATABASE_URL" not in os.environ:
        raise SystemExit(
            "참가자 통근 모델 값·K2 판정 스크립트에 DB가 필요하다: DATABASE_URL"
            "(·SARI_COMMUTE_GRAPH·SARI_DONG_WALK)을 API와 같게 둔다"
        )
    graph_path = Path(os.environ.get("SARI_COMMUTE_GRAPH", DEFAULT_OUT))
    walk_path = Path(os.environ.get("SARI_DONG_WALK", graph_path.parent / DONG_WALK_FILE))
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.read_only = True
        data = load_commute_data(graph_path, walk_path, rep_points(conn))
        try:
            model = participant_model_minutes(conn, data, people) if reported else {}
            if not judge:
                return model, None, None, None
            validity, valid_dongs, period = candidate_validity(conn, data, people, protocol.TASKS)
        except ValueError as err:
            raise SystemExit(str(err)) from None
    return model, validity, valid_dongs, period


def _report_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m sari.eval.run report")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sim", type=Path, help="시뮬레이션 출력 폴더(summary.json)")
    source.add_argument("--synthetic", type=int, metavar="SEED", help="합성 데이터 예시")
    parser.add_argument("--participants", type=Path, help="참가자 원자료 CSV")
    parser.add_argument("--changes", type=Path, help="계획서와 달라진 점(팀이 적은 Markdown)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    sim: Path | None = args.sim
    inputs = [args.participants, None if sim is None else sim / "summary.json"]
    if any(i is not None and args.out.resolve() == i.resolve() for i in inputs):
        raise SystemExit(f"--out이 입력 파일과 같다({args.out}, 입력을 덮어쓰지 않는다)")
    synthetic = args.synthetic is not None
    if synthetic:
        if args.participants is not None:
            parser.error("--synthetic은 합성 참가자만 쓴다(--participants와 함께 쓰지 않는다)")
        summary, analysis = synthetic_summary(args.synthetic), synthetic_analysis(args.synthetic)
    else:
        assert sim is not None  # noqa: S101 - 상호 배타 그룹(required)이 보장한다
        summary = json.loads((sim / "summary.json").read_text(encoding="utf-8"))
        analysis = None
        if args.participants is not None:
            people = _load_checked(args.participants)
            model, validity, valid_dongs, period = _participant_inputs(people)
            analysis = analyze(
                people,
                model,
                validity=validity,
                valid_dongs=valid_dongs,
                rent_period=period,
                n_boot=protocol.N_BOOT,
                seed=protocol.BOOT_SEED,
                satisfaction_min=protocol.SATISFACTION_MIN,
                sus_min=protocol.SUS_MIN,
            )
    changes = None if args.changes is None else args.changes.read_text(encoding="utf-8")
    text = render(summary, analysis, synthetic=synthetic, changes=changes)
    charts = {
        "simulation": {theme: chart_specs(summary, theme) for theme in THEMES},
        "participants": {}
        if analysis is None
        else {theme: participant_chart_specs(analysis, theme) for theme in THEMES},
    }
    charts_text = _json_text(charts)  # 둘 다 만든 뒤에 쓴다
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8", newline="")
    args.out.with_name(f"{args.out.stem}.charts.json").write_text(charts_text, encoding="utf-8")
    kind = "합성 데이터 예시(실제 결과 아님)" if synthetic else "보고서"
    print(f"{kind} → {args.out}")
    return 0


def _check_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m sari.eval.run check-participants")
    parser.add_argument("path", type=Path)
    people = _load_checked(parser.parse_args(argv).path)
    off = [p.id for p in people if p.order != expected_order(p.id)]
    print(
        f"참가자 원자료 형식 통과: {len(people)}명"
        + (f" (번호대로의 순서와 다른 참가자: {', '.join(off)})" if off else "")
    )
    return 0


def _template_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m sari.eval.run participants-template")
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args(argv).out
    if out.exists():
        raise SystemExit(f"{out}이 이미 있다(원자료를 덮어쓰지 않는다)")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_csv_text(COLUMNS, []), encoding="utf-8-sig", newline="")
    print(f"빈 참가자 원자료 → {out}")
    return 0


SUBCOMMANDS = {
    "report": _report_main,
    "check-participants": _check_main,
    "participants-template": _template_main,
}


def main(argv: Sequence[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in SUBCOMMANDS:
        return SUBCOMMANDS[argv[0]](argv[1:])
    parser = argparse.ArgumentParser(
        prog="python -m sari.eval.run",
        epilog=f"S8b 하위 명령: {', '.join(SUBCOMMANDS)} (각각 --help)",
    )
    parser.add_argument("--split", choices=("tuning", "heldout"), required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    s = protocol.settings()  # 사전 등록 값이 비어 있으면 여기서 멈춘다
    digest = seed_digest(args.seed)
    if args.split == "heldout" and (args.out.exists() or _heldout_logged(digest)):
        raise SystemExit(
            f"검증용 결과가 이미 있다({args.out} 또는 {HELDOUT_LOG}). 검증용은 한 번만 돌린다"
        )
    sha = git_sha()  # 표식을 만들기 전에 읽어 요약과 실행 기록에 같은 값을 쓴다
    if args.split == "heldout" and digest == protocol.HELDOUT_SEED_SHA256:
        _claim_heldout(digest)  # 틀린 시드는 표식을 남기지 않고 generate가 거부한다
    graph_path = Path(os.environ.get("SARI_COMMUTE_GRAPH", DEFAULT_OUT))
    walk_path = Path(os.environ.get("SARI_DONG_WALK", graph_path.parent / DONG_WALK_FILE))
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.read_only = True
        world = load_world(conn, load_commute_data(graph_path, walk_path, rep_points(conn)))
        lonely = sorted(gu for gu, near in world.gu_neighbors.items() if near == {gu})
        if lonely:  # 실데이터에서는 0개여야 한다. 있으면 기준선 ②가 목적지 구만 본다
            print(f"경고: 맞닿은 구가 없는 구 {lonely} (GU_TOUCH_DEG 확인)", file=sys.stderr)
        budgets = load_budgets(conn)
        personas = generate(
            args.split,
            args.seed,
            s.n_personas,
            resolve_destinations(world.graph, protocol.DESTINATIONS),
            budgets,
            s.max_commute_choices,
            heldout_sha256=protocol.HELDOUT_SEED_SHA256,
        )
        results = evaluate(conn, world, personas, s)
        data = data_vintage(conn) | {
            "budget_pool": len(budgets),
            "graph_sha256": file_sha256(graph_path),
            "dong_walk_sha256": file_sha256(walk_path),
        }
    summary = summarize(results, s) | {"data": data}
    summary["settings"] |= {"split": args.split, "seed": args.seed, "git_sha": sha}
    write_results(args.out, personas, results, summary)
    if args.split == "heldout":  # 결과를 다 쓴 뒤에 남긴다. 중간 실패는 시작 표식이 막는다
        _log_heldout(digest, args.out, sha)
    print(f"{args.split} seed={args.seed}: 페르소나 {len(personas)}명 → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
