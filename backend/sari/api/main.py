import logging
import os

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from mangum import Mangum

from sari.db.env import database_url
from sari.db.rows import fetch_one

logger = logging.getLogger(__name__)

# 스키마·Swagger UI는 로컬에서만 연다(SARI_ENABLE_DOCS=1).
# 배포본 스키마는 S4부터 docs/api/openapi.json에 둔다.
_docs = os.environ.get("SARI_ENABLE_DOCS") == "1"

# CORS는 API Gateway(infra/template.yaml)가 처리한다. 로컬 개발은 Vite 프록시를 쓴다.
app = FastAPI(
    title="seoul-sari API",
    version="0.1.0",
    docs_url="/docs" if _docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _docs else None,
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db", response_model=None)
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


handler = Mangum(app, lifespan="off")
