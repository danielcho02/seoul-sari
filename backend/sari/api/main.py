import logging
import os

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from mangum import Mangum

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


handler = Mangum(app, lifespan="off")
