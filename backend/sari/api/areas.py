"""POST /v1/recommendations/areas (S4). 계산은 sari.recommend가 하고 여기서는 입출력만 바꾼다."""

import json
import logging
import math
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends
from pydantic import TypeAdapter

from sari.api.errors import AppError
from sari.api.safety_ranking import plan_ranking
from sari.api.safety_source import UNKNOWN, SafetyDep, SafetySource, SafetyValue
from sari.api.schemas import (
    Area,
    AreaData,
    AreaEnvelope,
    AreaMeta,
    AreaRequest,
    Breakdown,
    Commute,
    CommuteMeta,
    ConversionRateSource,
    ErrorEnvelope,
    Leg,
    NearestStation,
    Reason,
    Rent,
    Safety,
    Sources,
)
from sari.commute.build import (
    DEFAULT_OUT,
    DONG_WALK_FILE,
    file_sha256,
    load_dong_walk,
    rep_points,
)
from sari.commute.calc import CommuteBatch, DongWalk, commute_minutes, route_legs
from sari.commute.calc import Leg as RouteLeg
from sari.commute.graph import Graph, parse_graph
from sari.commute.sources import FRONTEND_LINE_IDS
from sari.recommend import (
    FACTORS,
    HOUSING_TYPES,
    MIN_BUDGET_SHARE,
    Candidate,
    Ranked,
    SourceMeta,
    connect_read_only,
    fetch_area_facts,
    hard_filter,
    rank,
    reason_text,
)

logger = logging.getLogger(__name__)
router = APIRouter()


# ── 통근 데이터: 콜드 스타트 때 한 번 읽는다 ───────────────────


@dataclass(frozen=True)
class CommuteData:
    graph: Graph
    dongs: dict[str, DongWalk]
    # 그래프 파일 sha256. S6b는 building_score.graph_sha256이 이 값과 같은 건물만 건물
    # 기준으로 계산한다(None이면 모든 건물이 동 기준).
    graph_sha256: str | None = None


def load_commute_data(
    graph_path: Path, walk_path: Path, points: Mapping[str, tuple[float, float]]
) -> CommuteData:
    """S2b 산출물. 대표점 도보 파일이 지금 그래프 파일·지금 adm_dong 대표점과 짝이 맞아야 한다
    (어긋나면 load_dong_walk가 StaleDongWalkError를 낸다).

    빌드는 프런트 id가 아닌 노선을 보고만 하지만 계약의 ride.line은 열거값이라, 그런 그래프는
    요청마다 500을 내는 대신 여기서 막는다.
    """
    sha = file_sha256(graph_path)
    walks = load_dong_walk(walk_path, graph_sha256=sha, rep_points=points)
    graph = parse_graph(json.loads(graph_path.read_bytes()))
    unknown = sorted(graph.lines.keys() - FRONTEND_LINE_IDS)
    if unknown:
        raise ValueError(
            f"프런트 노선 id가 아닌 노선 {unknown}: "
            "sources.LINE_ALIASES에 더하고 그래프를 다시 만든다"
        )
    return CommuteData(graph, walks, sha)


class CommuteStore:
    """통근 데이터를 처음 쓸 때 읽어 두고 재사용한다. 실패는 기억하지 않는다(다음 요청이 다시 읽음).

    FastAPI 의존성은 본문 검증 전에 풀리므로 의존성에서는 읽지 않는다. 검증을 통과한 요청의
    읽기 전용 연결로 대표점을 읽을 때 처음 읽는다.
    shortcut: 로컬 파일 경로만 읽는다(SARI_COMMUTE_GRAPH, SARI_DONG_WALK). S3 derived/에서 받는
    방법은 인프라(S5b)에서 정한다.
    """

    def __init__(self, data: CommuteData | None = None) -> None:
        self._data = data

    def get(self, conn: psycopg.Connection) -> CommuteData:
        if self._data is None:
            graph_path = Path(os.environ.get("SARI_COMMUTE_GRAPH", DEFAULT_OUT))
            walk_path = Path(os.environ.get("SARI_DONG_WALK", graph_path.parent / DONG_WALK_FILE))
            try:
                # 빈 adm_dong은 ValueError다. DB 오류(psycopg.Error)는 처리기가 503으로 바꾼다.
                points = rep_points(conn)
                self._data = load_commute_data(graph_path, walk_path, points)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                # 파일·코드 이야기라 요청 값이 섞이지 않는다. 다시 만드는 방법까지 남긴다.
                logger.error("commute data load failed: %s: %s", type(e).__name__, e)
                raise AppError(503, "COMMUTE_DATA_UNAVAILABLE") from None
        return self._data


_store = CommuteStore()


def get_commute_store() -> CommuteStore:
    return _store


CommuteDep = Annotated[CommuteStore, Depends(get_commute_store)]


# ── 응답 조립 ──────────────────────────────────────────────


def split_minutes(parts: Sequence[float], total: int) -> list[int]:
    """구간 분을 정수로 반올림하되 합이 total(화면의 통근 분)과 같게 한다(최대 나머지 방식).

    각자 반올림하면 합이 1~2분 어긋나 화면의 경로 합과 총 통근 분이 달라진다.
    """
    floors = [math.floor(p) for p in parts]
    short = total - sum(floors)
    by_remainder = sorted(range(len(parts)), key=lambda i: parts[i] - floors[i], reverse=True)
    for i in by_remainder[: max(short, 0)]:
        floors[i] += 1
    return floors


_LEGS = TypeAdapter(list[Leg])


def _legs(raw: list[RouteLeg], total: int) -> list[Leg]:
    """S2b route_legs(실수 분)를 계약 모양으로 바꾼다. 노선 id는 계약 열거값으로 검증된다."""
    minutes = split_minutes([leg["minutes"] for leg in raw], total)
    return _LEGS.validate_python(
        [{**leg, "minutes": m} for leg, m in zip(raw, minutes, strict=True)]
    )


def round_or_none(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _breakdown(r: Ranked) -> Breakdown:
    shown = {k: round_or_none(r.breakdown[k]) for k in FACTORS}
    return Breakdown.model_validate({**shown, "safety": round_or_none(r.safety)})


def _area(
    position: int,
    r: Ranked,
    graph: Graph,
    raw_legs: list[RouteLeg],
    period: str,
    safety: SafetyValue = UNKNOWN,
) -> Area:
    f, rent, cm = r.candidate.facts, r.candidate.rent, r.candidate.commute
    station = graph.stations[cm.nearest_station]
    converted = rent.median_converted_rent
    if cm.mode == "unreachable":  # hard_filter가 inf 통근을 빼므로 여기 오면 버그다
        raise RuntimeError(f"닿지 않는 동이 결과에 들어왔다: {f.adm_cd10}")
    minutes = round(cm.minutes)
    return Area(
        rank=position,
        adm_cd10=f.adm_cd10,
        name=f.name,
        score=round(r.score, 1),
        # 비용·통근은 모든 후보에 있다(없으면 하드 필터에서 빠진다)
        breakdown=_breakdown(r),
        rent=Rent(
            median_rent=round(rent.median_rent, 1),
            median_deposit=round(rent.median_deposit, 1),
            median_converted_rent=round_or_none(converted),
            budget_fit_share=round(rent.budget_fit_share, 4),
            n=rent.n,
            fallback=rent.fallback,
            source="median",
        ),
        commute=Commute(
            minutes=minutes,
            transfers=cm.transfers,
            mode=cm.mode,
            legs=_legs(raw_legs, minutes),
        ),
        nearest_station=NearestStation(
            id=station.id,
            name=station.name,
            lines=list(station.lines),
            walk_min=round(cm.nearest_walk_min),
            far_from_station=cm.far_from_station,
        ),
        amenity=f.amenity_counts,
        reason=Reason(text=reason_text(r, station.name, period), source="template"),
        # 표시용 값은 안심 중요도와 무관하게 SafetySource에서 온다(S10a 전에는 모두 모름)
        safety=Safety(band=safety.band, cctv_count=safety.cctv_count, bell_count=safety.bell_count),
    )


def build_sources(src: SourceMeta, rent_computed: str) -> Sources:
    return Sources(
        rent=rent_computed,
        conversion_rate=ConversionRateSource(
            as_of=None if src.rate_month is None else f"{src.rate_month:%Y-%m}",
            stale=src.rate_stale,
            rate_pct=src.rate_pct,
        ),
        scores=None if src.scores_computed is None else src.scores_computed.isoformat(),
    )


def _with_safety(
    candidates: Sequence[Candidate], source: SafetySource
) -> tuple[list[Candidate], dict[str, SafetyValue]]:
    """후보마다 그 동의 안심 원점수를 붙이고, 표시용 값(동 코드 → 값)도 함께 돌려준다.

    limit 전의 후보 전체에 붙인다(목록 상한 밖의 결측도 상태에 든다).
    """
    values = source.dongs([c.facts.adm_cd10 for c in candidates])
    scored = [
        replace(c, safety_score=values.get(c.facts.adm_cd10, UNKNOWN).score) for c in candidates
    ]
    return scored, values


def _recommend(req: AreaRequest, store: CommuteStore, safety: SafetySource) -> AreaEnvelope:
    # 목적지는 메모리 그래프 계산에만 쓰고 DB·로그로 보내지 않는다(데이터 규칙 1).
    dest = req.destination
    with connect_read_only() as conn:
        commute = store.get(conn)
        batch = commute_minutes(commute.graph, dest.lat, dest.lng, commute.dongs)
        facts, src = fetch_area_facts(
            conn,
            req.area_band,
            [HOUSING_TYPES[t] for t in req.housing_types],
            req.budget.max_deposit,
            req.budget.max_rent,
        )
    start, end, computed = src.period_start, src.period_end, src.rent_computed
    if start is None or end is None or computed is None:
        # 적재 전 DB다. "예산 안 동이 없다"로 답하면 사용자를 속인다.
        raise AppError(503, "RENT_DATA_UNAVAILABLE")
    missing = facts.keys() - batch.dongs.keys()
    if missing:  # 통근을 못 재는 동은 조용히 빠지지 않게 남긴다(그래프·대표점 재빌드 필요)
        logger.warning("통근 데이터에 없는 행정동 %d개", len(missing))
    candidates, empty = hard_filter(facts, batch.dongs, req.max_commute_min, MIN_BUDGET_SHARE)
    candidates, values = _with_safety(candidates, safety)
    scores = [c.safety_score for c in candidates]
    weights, safety_weight, safety_ranking = plan_ranking(req.weights, scores)
    ranked = rank(candidates, weights, safety_weight)[: req.limit]
    # 경로 복원은 돌려줄 상위 N개 동만 한다(427개 전체가 아니다).
    legs = route_legs(commute.graph, batch, [r.candidate.facts.adm_cd10 for r in ranked])
    period = f"{start:%Y-%m}~{end:%Y-%m}"
    areas = [
        _area(
            i,
            r,
            commute.graph,
            legs[r.candidate.facts.adm_cd10],
            period,
            values.get(r.candidate.facts.adm_cd10, UNKNOWN),
        )
        for i, r in enumerate(ranked, 1)
    ]
    meta = AreaMeta(
        rent_period=period,
        sources=build_sources(src, computed.isoformat()),
        commute=_commute_meta(areas, batch),
        candidates=len(candidates),
        scores_missing=sum(None in r.breakdown.values() for r in ranked),
        empty_reason=empty,
        safety_ranking=safety_ranking,
    )
    return AreaEnvelope(success=True, data=AreaData(areas=areas), error=None, meta=meta)


def _commute_meta(areas: list[Area], batch: CommuteBatch) -> CommuteMeta:
    """도보만으로 계산된 결과가 지하철 값처럼 보이지 않게 meta에 드러낸다."""
    return CommuteMeta(
        mode="subway",
        dest_far_from_station=batch.dest_far_from_station,
        walk_only=sum(a.commute.mode == "walk_only" for a in areas),
        unreachable=batch.unreachable,
    )


_ERRORS: dict[int | str, dict] = {s: {"model": ErrorEnvelope} for s in (413, 422, 500, 503)}


@router.post("/v1/recommendations/areas", response_model=AreaEnvelope, responses=_ERRORS)
def recommend_areas(req: AreaRequest, store: CommuteDep, safety: SafetyDep) -> AreaEnvelope:
    """예산·통근 하드 필터를 통과한 행정동을 중요도 가중합 순으로 돌려준다. 인증 없는 공개 API다.

    요청 로그에는 지연시간과 결과 수만 남긴다(목적지 없음).
    """
    started = time.perf_counter()
    result = _recommend(req, store, safety)
    latency_ms = (time.perf_counter() - started) * 1000
    logger.info("areas ok latency_ms=%.0f results=%d", latency_ms, len(result.data.areas))
    return result
