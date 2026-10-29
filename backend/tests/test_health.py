from fastapi.testclient import TestClient

from sari.api.main import app, handler

client = TestClient(app)


def test_health_returns_ok():
    res = client.get("/health")

    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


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
