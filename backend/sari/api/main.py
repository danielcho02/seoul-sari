"""API 앱 조립(앱 팩토리)과 Lambda 핸들러."""

import logging
import os

import psycopg
from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse
from mangum import Mangum

from sari.api import areas, buildings, explanations, safety_facilities
from sari.api.errors import register_error_handlers
from sari.db.env import database_url
from sari.db.rows import fetch_one

logger = logging.getLogger(__name__)
health_router = APIRouter()


@health_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@health_router.get("/health/db", response_model=None)
def health_db() -> dict[str, str] | JSONResponse:
    try:
        with psycopg.connect(database_url(), connect_timeout=3) as conn:
            # 마이그레이션 전이면 쓸 수 없는 DB다. 읽기 전용 사용자도 to_regclass는 볼 수 있다.
            (migrated,) = fetch_one(conn, "SELECT to_regclass('public.adm_dong') IS NOT NULL")
            if not migrated:
                return JSONResponse({"status": "not_migrated"}, status_code=503)
            (version,) = fetch_one(conn, "SELECT postgis_lib_version()")
    except (psycopg.Error, LookupError, RuntimeError):
        # 접속 정보가 응답에 새지 않게 로그에만 남긴다.
        logger.exception("db health check failed")
        return JSONResponse({"status": "error"}, status_code=503)
    # PostGIS 버전은 plan S1a 수락 기준이라 남긴다. 행 수 같은 데이터 상태는 공개하지 않는다.
    return {"status": "ok", "postgis": version}


def create_app() -> FastAPI:
    # 스키마·Swagger UI는 로컬에서만 연다(SARI_ENABLE_DOCS=1). 배포본은 docs/api/openapi.json.
    docs = os.environ.get("SARI_ENABLE_DOCS") == "1"
    # CORS·스로틀은 API Gateway(infra/template.yaml)가 처리한다. 로컬 개발은 Vite 프록시를 쓴다.
    app = FastAPI(
        title="seoul-sari API",
        version="0.1.0",
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
        redirect_slashes=False,  # 307은 봉투 밖 응답이다. 끝 슬래시는 404 봉투로 답한다
    )
    # Lambda 루트 로거는 WARNING이라 그대로 두면 요청 로그(지연시간·결과 수)가 빠진다.
    logging.getLogger("sari").setLevel(logging.INFO)
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(areas.router)
    app.include_router(buildings.router)
    app.include_router(safety_facilities.router)
    app.include_router(explanations.router)
    return app


app = create_app()
handler = Mangum(app, lifespan="off")
