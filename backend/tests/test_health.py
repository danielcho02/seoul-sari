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
    assert res.json()["status"] == "ok"
    assert res.json()["postgis"].startswith("3.")
    # 적재 전에도 200이다. 행정동 수는 상태 판단이 아니라 보고용이다.
    assert res.json()["adm_dong"] == 0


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
