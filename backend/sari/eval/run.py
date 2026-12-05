"""추천 엔진 개발 검증 실행기. 고정 페르소나에서 엔진과 기준선의 결과를 CSV/JSON으로 쓴다.

uv run python -m sari.eval.run --split tuning --seed 1 --out data/eval/tuning-1
    DATABASE_URL·SARI_COMMUTE_GRAPH·SARI_DONG_WALK는 API와 같다(읽기 전용 연결로만 읽는다).
    protocol.py에서 고정 입력을 읽는다. 검증용(--split heldout)은 한 번만
    돈다. 전용 작업 트리의 --commit과 사전 등록 시드가 필요하다. 출력 폴더는 매번 새로 만든다.

엔진은 API(_recommend)와 같은 함수(fetch_area_facts → commute_minutes → hard_filter → rank)를
같은 순서로 부른다. 목적지는 공공데이터 역 좌표이고 사용자 입력이 아니다.
"""

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from sari.api.areas import CommuteData, load_commute_data
from sari.api.schemas import MAX_DEPOSIT_MAN, MAX_RENT_MAN
from sari.commute.build import commute_paths, rep_points
from sari.commute.calc import CommuteResult, DongWalk, commute_minutes
from sari.commute.graph import Graph
from sari.eval import protocol
from sari.eval.baselines import (
    COMMUTE_PROXY_KMH,
    cheapest_near_gu,
    cheapest_on_line,
    cheapest_within_commute_radius,
    commute_sorted,
    nearest_in_budget,
    rent_sorted,
)
from sari.eval.diagnostics import ARMS, Outcome, PersonaResult, outcome
from sari.eval.fare import shortest_km_to
from sari.eval.personas import Budget, Persona, generate, resolve_destinations, seed_digest
from sari.eval.protocol import TOP_N, Settings
from sari.recommend import (
    HOUSING_TYPES,
    MIN_BUDGET_SHARE,
    SIZE_BAND,
    AreaFacts,
    EmptyReason,
    fetch_area_facts,
    hard_filter,
    rank,
)

ALL_HOUSING_TYPES = list(HOUSING_TYPES.values())  # API 기본값(4종 모두)과 같다
GU_TOUCH_DEG = 1e-5  # 경계 단순화로 생긴 약 1m 틈은 맞닿은 구로 본다
_CODE_DIR = Path(__file__).resolve().parent
# 검증용 실행 기록(추가만 한다). 저장소에 커밋해 다른 폴더·클론에서 다시 돌리는 것도 막는다.
HELDOUT_LOG = _CODE_DIR.parents[2] / "docs" / "eval" / "heldout-runs.tsv"
RESULT_FILES = ("personas.csv", "outcomes.csv", "diagnostics.json")
_SNAPSHOT_COLUMNS = ("graph_sha256", "dong_walk_sha256", "db_snapshot_sha256")
_RUN_COLUMNS = ("split", "git_sha", "seed")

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
) -> tuple[list[str], EmptyReason | None]:
    """API 하드 필터를 통과한 동의 순위와 빈 결과의 사유."""
    candidates, reason = hard_filter(facts, commutes, p.max_commute_min, MIN_BUDGET_SHARE)
    return [r.candidate.facts.adm_cd10 for r in rank(candidates, weights)], reason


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
        # 않게 한다. 엔진 1위와 기준선 ①~④은 지금처럼 값이 없으면 멈춘다.
        minutes = {
            c: r.minutes
            for c, r in batch.dongs.items()
            if math.isfinite(r.minutes) and (r.mode == "walk_only" or r.nearest_station in km)
        }
        ranking, empty_reason = engine_ranking(facts, batch.dongs, p, s.weights)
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
        results.append(PersonaResult(p, arms, top, frozenset(ranking), empty_reason))
    return results


_OUTCOME_COLUMNS = [
    "persona_id", "arm", "empty", "adm_cd10", "median_rent", "median_deposit", "budget_fit_share",
    "engine_filter_passed", "empty_reason", "minutes",
    "met_deposit", "met_rent", "met_commute", "has_dong_rent_stats", "fare_km", "fare_won",
]  # fmt: skip


def _outcome_rows(results: Iterable[PersonaResult]) -> list[dict[str, Any]]:
    rows = []
    for r in results:
        for arm in ARMS:
            o = r.arms[arm]
            row: dict[str, Any] = {"persona_id": r.persona.id, "arm": arm, "empty": int(o is None)}
            if arm == "engine" and r.empty_reason is not None:
                row["empty_reason"] = r.empty_reason
            if o is not None:
                deposit, rent, commute, dong_stats = (int(v) for v in o.met)
                row |= {
                    "adm_cd10": o.adm_cd10,
                    "median_rent": o.median_rent,
                    "median_deposit": o.median_deposit,
                    "budget_fit_share": o.budget_fit_share,
                    "engine_filter_passed": int(o.adm_cd10 in r.eligible),
                    "minutes": o.minutes,
                    "met_deposit": deposit,
                    "met_rent": rent,
                    "met_commute": commute,
                    "has_dong_rent_stats": dong_stats,
                    "fare_km": o.fare_km,
                    "fare_won": o.fare_won,
                }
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
    data: Mapping[str, Any],
    settings: Mapping[str, Any],
) -> None:
    """입력과 결과를 모두 직렬화한 뒤 diagnostics.json을 마지막에 게시한다."""
    metadata_columns = (*_SNAPSHOT_COLUMNS, *_RUN_COLUMNS)
    metadata = {key: data.get(key) for key in _SNAPSHOT_COLUMNS}
    metadata.update({key: settings.get(key) for key in _RUN_COLUMNS})
    rows = _outcome_rows(results)
    diagnostics = {
        "data": data,
        "settings": settings,
        "outcomes": rows,
        "rankings": [
            {
                "persona_id": r.persona.id,
                **{key: [o.adm_cd10 for o in values] for key, values in r.top.items()},
            }
            for r in results
        ],
    }
    files = {
        "personas.csv": _csv_text(
            [*(f.name for f in fields(Persona)), *metadata_columns],
            (asdict(p) | metadata for p in personas),
        ),
        "outcomes.csv": _csv_text(
            [*_OUTCOME_COLUMNS, *metadata_columns],
            (row | metadata for row in rows),
        ),
        "diagnostics.json": _json_text(diagnostics),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".sari-eval-", dir=out.parent) as tmp:
        staging = Path(tmp)
        for name, content in files.items():
            # CSV는 한국어 Windows Excel에서 바로 열리게 BOM을 붙인다.
            encoding = "utf-8-sig" if name.endswith(".csv") else "utf-8"
            (staging / name).write_text(content, encoding=encoding, newline="")
        out.mkdir()
        published = []
        try:
            for name in RESULT_FILES:
                published.append((staging / name).replace(out / name))
        except OSError:
            for path in published:
                path.unlink()
            out.rmdir()
            raise


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - 고정 인자, 셸 없음
        ["git", *args],  # noqa: S607 - PATH의 git
        cwd=repo,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
        check=True,
    ).stdout


def git_sha(repo: Path = _CODE_DIR) -> str:
    """실행한 코드의 커밋(추적하는 파일에 커밋 안 한 변경이 있으면 끝에 -dirty).

    추적하지 않는 파일(검증용 시작 표식, data/derived 그래프, 출력 폴더)은 dirty로 보지 않는다.

    git이 없거나 저장소 밖이면 "unknown"이다.
    """
    try:
        sha = _git(repo, "rev-parse", "HEAD").strip()
        dirty = _git(repo, "status", "--porcelain", "--untracked-files=no").strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if not sha:
        return "unknown"
    return f"{sha}-dirty" if dirty else sha


def _heldout_logged(digest: str, log: Path, commit: str | None = None) -> bool:
    if not log.is_file():
        return False
    with log.open(encoding="utf-8", newline="") as f:
        return any(
            len(row) == 4 and row[0] == digest and (commit is None or row[3] == commit)
            for row in csv.reader(f, delimiter="\t")
        )


def _log_heldout(digest: str, out: Path, sha: str) -> None:
    previous = HELDOUT_LOG.read_text(encoding="utf-8") if HELDOUT_LOG.exists() else ""
    if _heldout_logged(digest, HELDOUT_LOG):
        return
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    with tempfile.TemporaryDirectory(prefix=".sari-heldout-", dir=HELDOUT_LOG.parent) as tmp:
        staged_log = Path(tmp) / HELDOUT_LOG.name
        with staged_log.open("w", encoding="utf-8", newline="") as f:
            if previous:
                f.write(previous.rstrip("\n") + "\n")
            csv.writer(f, delimiter="\t", lineterminator="\n").writerow(
                [digest, stamp, out.name, sha]
            )
        staged_log.replace(HELDOUT_LOG)


def _heldout_marker(digest: str, repo: Path = _CODE_DIR) -> Path:
    common_dir = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return Path(common_dir) / "sari-eval" / f"heldout-{digest}.started"


def _claim_details(out: Path, sha: str) -> dict[str, str]:
    return {"out": str(out.resolve()), "git_sha": sha, "log": str(HELDOUT_LOG.resolve())}


def _claim_heldout(marker: Path, out: Path, sha: str) -> None:
    """같은 저장소에 연결된 작업 트리에서 독립 실행이 중복되지 않게 한다."""
    marker.parent.mkdir(exist_ok=True)
    try:
        with marker.open("x", encoding="utf-8") as f:
            f.write(_json_text(_claim_details(out, sha)) + "\n")
    except FileExistsError:
        raise SystemExit(
            f"검증용 실행이 이미 시작됐다({marker}). 검증용은 한 번만 돌린다."
            " 완료된 결과 폴더는 --record-only로 기록한다."
            " 중단된 실행은 개발 검증 문서의 복구 순서를 따른다."
        ) from None


def _recover_record(marker: Path, out: Path, sha: str, seed: int) -> None:
    """같은 실행의 완료된 파일만 확인하고 TSV 기록을 복구한다."""
    try:
        claim = json.loads(marker.read_text(encoding="utf-8"))
        completion = out / "diagnostics.json"
        if not completion.exists():
            completion = out / "summary.json"  # 이전 형식의 완료 기록
        summary = json.loads(completion.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise SystemExit(f"시작 표식과 완료된 요약을 읽을 수 없다: {err}") from err
    expected = {"split": "heldout", "seed": seed, "git_sha": sha}
    settings = summary.get("settings") if isinstance(summary, dict) else None
    if (
        claim != _claim_details(out, sha)
        or not isinstance(settings, dict)
        or any(settings.get(k) != v for k, v in expected.items())
        or not all((out / name).is_file() for name in ("personas.csv", "outcomes.csv"))
    ):
        raise SystemExit("시작 표식과 완료된 결과의 경로·시드·커밋이 일치해야 한다")
    _log_heldout(seed_digest(seed), out.resolve(), sha)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sari.eval.run")
    parser.add_argument("--split", choices=("tuning", "heldout"), required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--commit", help="기준 검증용 작업 트리의 전체 커밋 SHA")
    parser.add_argument(
        "--db-snapshot-sha256", help="복원에 사용한 DB 덤프의 SHA-256(실행자가 확인한 값)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--record-only", action="store_true", help="기준 검증의 완료 기록만 복구")
    mode.add_argument("--reproduce-from", type=Path, help="이미 완료한 기준 검증의 TSV")
    args = parser.parse_args(argv)
    if args.db_snapshot_sha256 is not None and not re.fullmatch(
        "[0-9a-f]{64}", args.db_snapshot_sha256
    ):
        parser.error("--db-snapshot-sha256는 소문자 16진수 SHA-256(64자)이어야 한다")

    heldout = args.split == "heldout"
    digest = seed_digest(args.seed)
    if (args.record_only or args.reproduce_from) and not heldout:
        parser.error("--record-only와 --reproduce-from에는 --split heldout이 필요하다")
    first_heldout = heldout and not args.record_only and args.reproduce_from is None
    if not args.record_only and (
        args.out.exists() or (first_heldout and _heldout_logged(digest, HELDOUT_LOG))
    ):
        raise SystemExit(
            f"결과 폴더 또는 완료 기록이 이미 있다({args.out}). 기준 검증은 한 번만 돌린다"
        )
    s = protocol.settings()  # 사전 등록 값이 비어 있으면 여기서 멈춘다
    sha = git_sha()
    if heldout:
        if args.commit != sha or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise SystemExit(
                "변경 사항이 없는 Git 작업 트리에서 --commit에 전체 실행 커밋을 지정한다"
            )
        if digest != protocol.HELDOUT_SEED_SHA256:
            raise SystemExit("검증용 시드가 사전 등록 해시와 일치하지 않는다")
        if args.reproduce_from is not None:
            if not _heldout_logged(digest, args.reproduce_from, sha):
                raise SystemExit("재현에 사용할 완료 TSV에 해당 검증 시드와 커밋이 없다")
        elif args.record_only:
            _recover_record(_heldout_marker(digest), args.out, sha, args.seed)
            return 0
    graph_path, walk_path = commute_paths()
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.read_only = True
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        data = data_vintage(conn)
        expected_rates = {
            band: {"month": s.rate_month, "pct": rate} for band, rate in s.rate_pct.items()
        }
        if data["engine_rate"] != expected_rates:
            raise ValueError(
                "엔진 전환율이 사전 등록 값과 일치하지 않는다. "
                f"사전 등록 {expected_rates}, DB {data['engine_rate']}"
            )
        # 실행 중 원본 경로가 바뀌어도 계산과 해시가 같은 바이트를 사용한다.
        graph_bytes = graph_path.read_bytes()
        walk_bytes = walk_path.read_bytes()
        with tempfile.TemporaryDirectory(prefix="sari-eval-commute-") as tmp:
            saved_graph = Path(tmp) / "graph.json"
            saved_walk = Path(tmp) / "walk.json"
            saved_graph.write_bytes(graph_bytes)
            saved_walk.write_bytes(walk_bytes)
            commute = load_commute_data(saved_graph, saved_walk, rep_points(conn))
        world = load_world(conn, commute)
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
        if first_heldout:
            _claim_heldout(_heldout_marker(digest), args.out, sha)
        results = evaluate(conn, world, personas, s)
        data.update(
            budget_pool=len(budgets),
            graph_sha256=hashlib.sha256(graph_bytes).hexdigest(),
            dong_walk_sha256=hashlib.sha256(walk_bytes).hexdigest(),
        )
    if args.db_snapshot_sha256 is not None:
        data["db_snapshot_sha256"] = args.db_snapshot_sha256
    settings = asdict(s) | {
        "split": args.split,
        "seed": args.seed,
        "git_sha": sha,
        "min_budget_share": MIN_BUDGET_SHARE,
        "commute_proxy_kmh": COMMUTE_PROXY_KMH,
        "top_n": TOP_N,
    }
    if heldout and git_sha() != sha:
        raise SystemExit("검증 중 Git 작업 트리 또는 실행 커밋이 바뀌어 결과를 게시하지 않았다")
    write_results(args.out, personas, results, data, settings)
    if first_heldout:
        _log_heldout(digest, args.out.resolve(), sha)
    print(f"{args.split} seed={args.seed}: 페르소나 {len(personas)}명 → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
