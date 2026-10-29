from fastapi.testclient import TestClient

from sari.api.main import app, handler

client = TestClient(app)


def test_health_returns_ok():
    res = client.get("/health")

    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_health_db_returns_postgis_version(migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", migrated_db)

    res = client.get("/health/db")

    assert res.status_code == 200
    # 공개 응답에는 상태와 PostGIS 버전(plan S1a 수락 기준)만 둔다. 행 수는 내보내지 않는다.
    assert res.json().keys() == {"status", "postgis"}
    assert res.json()["status"] == "ok"
    assert res.json()["postgis"].startswith("3.")


def test_health_db_reports_an_unmigrated_database(empty_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", empty_db)

    res = client.get("/health/db")

    assert res.status_code == 503
    assert res.json() == {"status": "not_migrated"}


def test_health_db_returns_503_without_leaking_details(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:secret@127.0.0.1:1/none")

    res = client.get("/health/db")

    assert res.status_code == 503
    assert res.json() == {"status": "error"}


def test_health_db_returns_503_when_database_url_is_unset(monkeypatch):
    # 변수가 없을 때 libpq 기본값(로컬 소켓 등)으로 조용히 붙지 않고 오류 응답을 낸다.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)

    res = client.get("/health/db")

    assert res.status_code == 503
    assert res.json() == {"status": "error"}


def test_api_docs_are_not_public_by_default():
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_lambda_handler_serves_health():
    event = {
        "version": "2.0",
        "routeKey": "GET /health",
        "rawPath": "/health",
        "rawQueryString": "",
        "headers": {"host": "example.com"},
        "requestContext": {
            "http": {"method": "GET", "path": "/health", "sourceIp": "1.1.1.1"},
            "stage": "$default",
        },
        "isBase64Encoded": False,
    }

    res = handler(event, None)

    assert res["statusCode"] == 200
    assert res["body"] == '{"status":"ok"}'
