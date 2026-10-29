import os

from fastapi import FastAPI
from mangum import Mangum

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


handler = Mangum(app, lifespan="off")
