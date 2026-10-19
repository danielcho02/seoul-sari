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
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mangum import Mangum
from starlette.exceptions import HTTPException as StarletteHTTPException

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

# 스키마·Swagger UI는 로컬에서만 연다(SARI_ENABLE_DOCS=1). 배포본은 docs/api/openapi.json을 본다.
_docs = os.environ.get("SARI_ENABLE_DOCS") == "1"

# CORS는 API Gateway(infra/template.yaml)가 처리한다. 로컬 개발은 Vite 프록시를 쓴다.
app = FastAPI(
    title="seoul-sari API",
    version="0.1.0",
    docs_url="/docs" if _docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _docs else None,
)


# ── 오류 봉투: 422를 포함한 모든 오류를 success/data/error/meta로 감싼다 ─────────


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str, fields: list[str] | None = None) -> JSONResponse:
    error = {"code": code, "message": message, "fields": fields or []}
    return JSONResponse(
        {"success": False, "data": None, "error": error, "meta": None}, status_code=status
    )


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # 입력값과 Pydantic 메시지는 돌려주지 않는다(목적지 좌표가 섞일 수 있다). 필드 경로만 준다.
    fields = sorted({".".join(str(p) for p in e["loc"][1:]) or "body" for e in exc.errors()})
    return _error(422, "VALIDATION_ERROR", "입력값을 확인해 주세요.", fields)


_HTTP_CODES = {
    404: ("NOT_FOUND", "없는 경로입니다."),
    405: ("METHOD_NOT_ALLOWED", "허용하지 않는 메서드입니다."),
}


@app.exception_handler(StarletteHTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code, message = _HTTP_CODES.get(exc.status_code, ("HTTP_ERROR", "요청을 처리할 수 없습니다."))
    return _error(exc.status_code, code, message)


@app.exception_handler(AppError)
async def _app_error(request: Request, exc: AppError) -> JSONResponse:
    return _error(exc.status, exc.code, exc.message)


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    logger.error("unhandled error: %s", type(exc).__name__)
    return _error(500, "INTERNAL_ERROR", "잠시 후 다시 시도해 주세요.")


# ── 상태 확인 ─────────────────────────────────────────────


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db", response_model=None)
def health_db() -> dict[str, str] | JSONResponse:
    try:
        with psycopg.connect(os.environ.get("DATABASE_URL", ""), connect_timeout=3) as conn:
            version = conn.execute("SELECT postgis_lib_version()").fetchone()[0]
    except psycopg.Error:
        # 접속 정보가 응답에 새지 않게 로그에만 남긴다.
        logger.exception("db health check failed")
        return JSONResponse({"status": "error"}, status_code=503)
    return {"status": "ok", "postgis": version}


# ── 통근 그래프: 콜드 스타트 때 한 번 읽는다 ───────────────────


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
    """S2b 산출물(SARI_COMMUTE_GRAPH, SARI_DONG_WALK)을 읽는다. 실패는 캐시하지 않는다.

    shortcut: 로컬 파일 경로만 읽는다. 배포 때 S3 derived/에서 받는 방법은 인프라(S5b)에서 정한다.
    """
    graph_path = Path(os.environ.get("SARI_COMMUTE_GRAPH", DEFAULT_OUT))
    walk_path = Path(os.environ.get("SARI_DONG_WALK", graph_path.parent / DONG_WALK_FILE))
    try:
        return load_commute_data(graph_path, walk_path)
    except (OSError, ValueError, KeyError, TypeError) as e:
        logger.error("commute data load failed: %s", type(e).__name__)
        raise AppError(503, "COMMUTE_DATA_UNAVAILABLE", "잠시 후 다시 시도해 주세요.") from None


# ── 지역 추천 ─────────────────────────────────────────────

_ERRORS: dict[int | str, dict] = {s: {"model": ErrorEnvelope} for s in (422, 500, 503)}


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


@app.post("/v1/recommendations/areas", response_model=AreaEnvelope, responses=_ERRORS)
def recommend_areas(
    req: AreaRequest, commute: Annotated[CommuteData, Depends(get_commute_data)]
) -> AreaEnvelope:
    """예산·통근 하드 필터를 통과한 행정동을 중요도 가중합 순으로 돌려준다."""
    started = time.perf_counter()
    try:
        result = _recommend(req, commute)
    except psycopg.Error as e:
        logger.error("areas db error: %s", type(e).__name__)
        raise AppError(503, "DB_UNAVAILABLE", "잠시 후 다시 시도해 주세요.") from None
    except Exception as e:
        # 메시지·트레이스백에는 요청 값이 섞일 수 있어 예외 종류만 남긴다.
        logger.error("areas failed: %s", type(e).__name__)
        raise AppError(500, "INTERNAL_ERROR", "잠시 후 다시 시도해 주세요.") from None
    latency_ms = (time.perf_counter() - started) * 1000
    logger.info("areas ok latency_ms=%.0f results=%d", latency_ms, len(result.data.areas))
    return result


handler = Mangum(app, lifespan="off")
