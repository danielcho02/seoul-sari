"""POST /v1/recommendations/areas (S4). 계산은 sari.recommend가 하고 여기서는 입출력만 바꾼다."""

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends

from sari.api.errors import AppError
from sari.api.schemas import (
    Area,
    AreaData,
    AreaEnvelope,
    AreaMeta,
    AreaRequest,
    Breakdown,
    Commute,
    ConversionRateSource,
    ErrorEnvelope,
    NearestStation,
    Reason,
    Rent,
    Sources,
)
from sari.commute.build import DEFAULT_OUT, DONG_WALK_FILE, load_dong_walk
from sari.commute.calc import DongWalk, commute_minutes
from sari.commute.graph import Graph, parse_graph
from sari.recommend import (
    FACTORS,
    HOUSING_TYPES,
    MIN_BUDGET_SHARE,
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


# ── 의존성 ────────────────────────────────────────────────


@dataclass(frozen=True)
class CommuteData:
    graph: Graph
    dongs: dict[str, DongWalk]


def load_commute_data(graph_path: Path, walk_path: Path) -> CommuteData:
    raw = graph_path.read_bytes()
    walk_sha = json.loads(walk_path.read_text(encoding="utf-8")).get("graph_sha256")
    if walk_sha != hashlib.sha256(raw).hexdigest():
        raise ValueError("dong_station_walk가 다른 그래프 빌드로 만들어졌다")
    return CommuteData(parse_graph(json.loads(raw)), load_dong_walk(walk_path))


@lru_cache(maxsize=1)
def get_commute_data() -> CommuteData:
    """S2b 산출물(SARI_COMMUTE_GRAPH, SARI_DONG_WALK)을 콜드 스타트 때 한 번 읽는다.

    실패는 캐시하지 않는다(다음 요청이 다시 읽는다).
    shortcut: 로컬 파일 경로만 읽는다. 배포 때 S3 derived/에서 받는 방법은 인프라(S5b)에서 정한다.
    """
    graph_path = Path(os.environ.get("SARI_COMMUTE_GRAPH", DEFAULT_OUT))
    walk_path = Path(os.environ.get("SARI_DONG_WALK", graph_path.parent / DONG_WALK_FILE))
    try:
        return load_commute_data(graph_path, walk_path)
    except (OSError, ValueError, KeyError, TypeError) as e:
        logger.error("commute data load failed: %s", type(e).__name__)
        raise AppError(503, "COMMUTE_DATA_UNAVAILABLE") from None


# DB 연결은 의존성으로 두지 않는다. FastAPI는 본문 검증 오류를 내기 전에 의존성을 먼저 풀어서,
# 잘못된 요청마다 DB에 접속하고 DB가 내려가 있으면 422 대신 503을 낸다. 검증을 통과한 뒤
# _recommend 안에서 연다(접속·쿼리 오류는 psycopg.Error 처리기가 503으로 바꾼다).
CommuteDep = Annotated[CommuteData, Depends(get_commute_data)]


# ── 응답 조립 ──────────────────────────────────────────────


def _area(position: int, r: Ranked, graph: Graph) -> Area:
    f, rent, cm = r.candidate.facts, r.candidate.facts.rent, r.candidate.commute
    station = graph.stations[cm.nearest_station]
    return Area(
        rank=position,
        adm_cd10=f.adm_cd10,
        name=f.name,
        score=round(r.score, 1),
        breakdown=Breakdown(**{k: round(r.breakdown[k], 1) for k in FACTORS}),
        rent=Rent(
            median_rent=round(rent.median_rent, 1),
            median_deposit=round(rent.median_deposit, 1),
            median_converted_rent=None
            if rent.median_converted_rent is None
            else round(rent.median_converted_rent, 1),
            budget_fit_share=round(rent.budget_fit_share, 4),
            n=rent.n,
            fallback=rent.fallback,
            source="median",
        ),
        commute=Commute(minutes=round(cm.minutes), transfers=cm.transfers),
        nearest_station=NearestStation(
            id=station.id,
            name=station.name,
            lines=list(station.lines),
            walk_min=round(cm.nearest_walk_min),
            far_from_station=cm.far_from_station,
        ),
        amenity=f.amenity_counts,
        reason=Reason(text=reason_text(r, station.name), source="template"),
    )


def _meta(src: SourceMeta, candidates: int, empty: str | None) -> AreaMeta:
    period = None
    if src.period_start and src.period_end:
        period = f"{src.period_start:%Y-%m}~{src.period_end:%Y-%m}"
    return AreaMeta(
        rent_period=period,
        sources=Sources(
            rent=src.rent_computed and src.rent_computed.isoformat(),
            conversion_rate=ConversionRateSource(
                as_of=src.rate_month and f"{src.rate_month:%Y-%m}",
                stale=src.rate_stale,
                rate_pct=src.rate_pct,
            ),
            scores=src.scores_computed and src.scores_computed.isoformat(),
        ),
        candidates=candidates,
        empty_reason=empty,
    )


def _recommend(req: AreaRequest, commute: CommuteData) -> AreaEnvelope:
    # 목적지는 메모리 그래프 계산에만 쓰고 DB·로그로 보내지 않는다(데이터 규칙 1).
    dest = req.destination
    commutes = commute_minutes(commute.graph, dest.lat, dest.lng, commute.dongs)
    with connect_read_only() as conn:
        facts, src = fetch_area_facts(
            conn,
            req.area_band,
            [HOUSING_TYPES[t] for t in req.housing_types],
            req.budget.max_deposit,
            req.budget.max_rent,
        )
    candidates, empty = hard_filter(facts, commutes, req.max_commute_min, MIN_BUDGET_SHARE)
    ranked = rank(candidates, req.weights.model_dump())[: req.limit]
    return AreaEnvelope(
        success=True,
        data=AreaData(areas=[_area(i, r, commute.graph) for i, r in enumerate(ranked, 1)]),
        error=None,
        meta=_meta(src, len(candidates), empty),
    )


_ERRORS: dict[int | str, dict] = {s: {"model": ErrorEnvelope} for s in (422, 500, 503)}


@router.post("/v1/recommendations/areas", response_model=AreaEnvelope, responses=_ERRORS)
def recommend_areas(req: AreaRequest, commute: CommuteDep) -> AreaEnvelope:
    """예산·통근 하드 필터를 통과한 행정동을 중요도 가중합 순으로 돌려준다."""
    started = time.perf_counter()
    try:
        result = _recommend(req, commute)
    except psycopg.Error:
        raise
    except Exception as e:
        # 메시지·트레이스백에는 요청 값이 섞일 수 있어 예외 종류만 남긴다.
        logger.error("areas failed: %s", type(e).__name__)
        raise AppError(500, "INTERNAL_ERROR") from None
    latency_ms = (time.perf_counter() - started) * 1000
    logger.info("areas ok latency_ms=%.0f results=%d", latency_ms, len(result.data.areas))
    return result
