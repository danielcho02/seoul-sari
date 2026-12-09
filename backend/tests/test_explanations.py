"""설명 Lambda 검증. Secrets Manager와 Claude Messages는 모두 대역을 사용한다."""

import asyncio
import json
import logging
import time
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from sari.api import explanations as ex
from sari.api.main import app as recommendation_app

PATH = "/v1/explanations"
FACTS = {
    "adm_cd10": "1111051500",
    "station_id": "0150",
    "median_rent": 55.5,
    "commute_min": 34,
    "walk_min": 6,
    "budget_fit_share": 0.42,
}
DRAFT = (
    "목적지까지 통근에는 [통근] 정도가 걸리고 [역]까지 걷는 데에는 [역도보]이 듭니다. "
    "[동]에서 거래된 월세의 중앙값은 [월세]이며 예산에 들어오는 거래 비율은 [예산비율]입니다."
)


def payload(*ids):
    return {"items": [{"id": i, "facts": dict(FACTS)} for i in ids]}


def reply(text=DRAFT, reason="end_turn"):
    return httpx.Response(
        200,
        json={
            "content": [{"type": "text", "text": text}],
            "stop_reason": reason,
            "usage": {"input_tokens": 20, "output_tokens": 41},
        },
    )


@pytest.fixture
def mocked_lambda(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_SECRET_ARN", "test-secret-reference")
    key = Mock(return_value="test-only-value")
    monkeypatch.setattr(ex, "_api_key", key)
    ex.app.dependency_overrides[ex.generation_enabled] = lambda: True
    real_client = httpx.AsyncClient

    def api(handler):
        def client(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", client)
        return TestClient(ex.app)

    yield api, key
    ex.app.dependency_overrides.clear()


def test_generates_new_korean_prose_and_sends_only_four_numeric_facts(mocked_lambda, caplog):
    api, key = mocked_lambda
    calls = []

    def messages(req):
        calls.append(req)
        return reply()

    with caplog.at_level(logging.INFO, logger=ex.__name__):
        response = api(messages).post(PATH, json=payload("0", "1111051500"))
    assert response.status_code == 200 and len(calls) == 2
    for req in calls:
        assert str(req.url) == ex.MESSAGES_URL and req.headers["x-api-key"] == key.return_value
        body = json.loads(req.content)
        assert body["model"] == "claude-haiku-5-5"
        assert body["max_tokens"] == 256
        assert body["thinking"] == {"type": "disabled"}
        assert body["system"] == ex._SYSTEM
        assert body["system"].startswith("Write exactly two natural Korean sentences")
        assert "Correct output example A:" in body["system"]
        assert "Correct output example B:" in body["system"]
        assert json.loads(body["messages"][0]["content"]) == {
            "월세": "55.5만원",
            "예산비율": "42%",
            "통근": "34분",
            "역도보": "6분",
        }
    assert key.call_count == 1
    body = response.json()
    assert body["success"] and body["meta"] is None and body["error"] is None
    results = body["data"]["items"]
    assert [r["id"] for r in results] == ["0", "1111051500"]
    assert all(r["source"] == "llm" for r in results)
    assert results[0]["text"] == (
        "목적지까지 통근에는 34분 정도가 걸리고 서울역까지 걷는 데에는 6분이 듭니다. "
        "종로구 청운효자동에서 거래된 월세의 중앙값은 55.5만원이며 "
        "예산에 들어오는 거래 비율은 42%입니다."
    )
    assert [r.getMessage() for r in caplog.records if r.name == ex.__name__] == [
        "explanation_tokens input_tokens=40 output_tokens=82"
    ]


@pytest.mark.parametrize("code", [401, 403, 429, 500, 529])
def test_service_failure_replaces_only_failed_card_without_retry(mocked_lambda, code):
    api, _ = mocked_lambda
    count = 0

    def messages(_):
        nonlocal count
        count += 1
        return httpx.Response(code) if count == 1 else reply()

    res = api(messages).post(PATH, json=payload("0", "1"))
    assert res.status_code == 200 and count == 2
    first, second = res.json()["data"]["items"]
    assert [first["source"], second["source"]] == ["template", "llm"]
    assert "월세 중앙값은 55.5만원" in first["text"]


@pytest.mark.parametrize(
    "provider_reply",
    [
        lambda: reply(DRAFT.replace("[월세]", "55.5만원")),
        lambda: reply(reason="max_tokens"),
        lambda: httpx.Response(200, content=b"not json"),
        lambda: httpx.Response(200, json={"content": []}),
    ],
)
def test_invalid_or_truncated_provider_response_returns_template(mocked_lambda, provider_reply):
    api, _ = mocked_lambda
    res = api(lambda _: provider_reply()).post(PATH, json=payload("0"))
    assert res.status_code == 200
    assert res.json()["data"]["items"][0]["source"] == "template"


@pytest.mark.parametrize(
    "draft",
    [
        DRAFT.replace("월세의 중앙값은", "월세 중앙값과 보증금의 합은"),
        DRAFT.replace("월세의 중앙값은", "월세 중앙값과의 차이는"),
        DRAFT.replace("[동]에서 거래된", "[동]이 속한 구 전체에서 거래된"),
        DRAFT.replace("목적지까지 통근에는", "목적지까지 왕복 통근에는"),
        ex._TEMPLATE.replace(
            "목적지까지는 [통근] 걸립니다", "목적지까지의 통근 시간이 [통근] 줄었습니다"
        ),
        DRAFT.replace("[동]에서 거래된", "참고로 이곳은 조용하고 [동]에서 거래된"),
    ],
)
def test_unverified_fact_or_scope_returns_exact_template(mocked_lambda, draft):
    api, _ = mocked_lambda
    response = api(lambda _: reply(draft)).post(PATH, json=payload("0"))
    assert response.status_code == 200
    expected = ex.fill_slots(ex._TEMPLATE, ex.fact_values(ex.ExplanationFacts(**FACTS)))
    assert response.json()["data"]["items"] == [{"id": "0", "source": "template", "text": expected}]


def test_only_enabled_nonlocal_gateway_event_allows_generation(monkeypatch):
    event = Request({"type": "http", "aws.event": {"version": "2.0"}})
    monkeypatch.delenv("SARI_ENABLE_EXPLANATIONS", raising=False)
    assert not ex.generation_enabled(event)
    monkeypatch.setenv("SARI_ENABLE_EXPLANATIONS", "true")
    monkeypatch.delenv("AWS_SAM_LOCAL", raising=False)
    assert ex.generation_enabled(event)
    monkeypatch.setenv("AWS_SAM_LOCAL", "true")
    assert not ex.generation_enabled(event)


def test_reads_expected_json_key_from_configured_secret_without_retry(monkeypatch):
    import boto3

    manager = Mock()
    manager.get_secret_value.return_value = {
        "SecretString": json.dumps({"ANTHROPIC_API_KEY": "test-value"})
    }
    factory = Mock(return_value=manager)
    monkeypatch.setattr(boto3, "client", factory)
    assert ex._api_key("test-reference") == "test-value"
    assert factory.call_args.args == ("secretsmanager",)
    assert factory.call_args.kwargs["config"].retries["total_max_attempts"] == 1
    manager.get_secret_value.assert_called_once_with(SecretId="test-reference")
    manager.close.assert_called_once_with()


@pytest.mark.parametrize(
    "draft",
    [
        DRAFT.replace("[월세]", "55만원"),
        DRAFT.replace("[월세]", ""),
        DRAFT.replace("[월세]", "[예산비율]"),
        DRAFT.replace("[통근]", "[swap]")
        .replace("[역도보]", "[통근]")
        .replace("[swap]", "[역도보]"),
        DRAFT.replace("[예산비율]", "[예산비율]만원"),
        DRAFT + " 추가로 7분입니다.",
        DRAFT + " 십분이면 도착합니다.",
        DRAFT + " 이곳은 안전합니다.",
        DRAFT + " 수익을 보장합니다.",
        DRAFT.replace("중앙값", "평균"),
        DRAFT.replace("들어오는 거래", "들어오지 않는 거래"),
        DRAFT.replace("들어오는 거래", "벗어나는 거래"),
        DRAFT.replace("예산에 들어오는 거래", "예산 밖 거래"),
        DRAFT.replace("예산에 들어오는 거래", "예산보다 비싼 거래"),
        DRAFT.replace("예산에 들어오는 거래", "예산을 웃도는 거래"),
        DRAFT.replace("[예산비율]입니다.", "[예산비율]이 아닙니다."),
        DRAFT.replace("[역]까지 걷는 데에는", "[역]까지 자동차로"),
        DRAFT.replace("[역]까지 걷는 데에는", "[역]까지 도보 대신 버스로"),
        DRAFT.replace("[역도보]이 듭니다.", "[역도보]이 아닙니다."),
        DRAFT.replace("[동]에서 거래된", "앞서 말한 도보 시간은 그 반대이며 [동]에서 거래된"),
        DRAFT + " 주변에 공원이 있습니다.",
        DRAFT + "<p>공원</p>",
        " ",
    ],
)
def test_rejects_missing_swapped_or_additional_claims(draft):
    assert ex.verified_text(draft, ex.fact_values(ex.ExplanationFacts(**FACTS))) is None


@pytest.mark.parametrize(
    ("budget", "walk"),
    [
        ("예산에 맞는 거래 비율은", "[역]까지의 도보 시간은 [역도보]이고"),
        ("예산에 맞는 거래의 비율은", "[역]까지 걷는 시간은 [역도보]이고"),
        ("예산에 들어오는 거래의 비율은", "[역]까지는 걸어서 [역도보]이 걸리고,"),
        (
            "예산에 맞는 거래, 즉 예산 안에 드는 거래의 비율은",
            "[역]까지 도보로는 [역도보]이 걸리고",
        ),
    ],
)
def test_accepts_explicit_budget_fit_and_station_walk_clauses(budget, walk):
    draft = (
        f"[동]의 월세 중앙값은 [월세]이며 {budget} [예산비율]입니다. "
        f"{walk} 목적지까지는 [통근]입니다."
    )
    values = ex.fact_values(ex.ExplanationFacts(**FACTS))
    assert ex.verified_text(draft, values) == ex.fill_slots(draft, values)


@pytest.mark.parametrize(
    "body",
    [
        {"items": []},
        payload(*map(str, range(11))),
        payload("0", "0"),
        payload("address"),
        payload("1111053000"),  # 등록된 다른 행정동
        payload("0000000000"),  # 미등록 코드
        {"items": [{"id": "0", "facts": {**FACTS, "lat": 37.5}}]},
        {"items": [{"id": "0", "facts": {**FACTS, "adm_cd10": "0000000000"}}]},
        {"items": [{"id": "0", "facts": {**FACTS, "station_id": "arbitrary station"}}]},
        {"items": [{"id": "0", "facts": {**FACTS, "median_rent": "55"}}]},
        {"items": [{"id": "0", "facts": {**FACTS, "budget_fit_share": 1.1}}]},
        {"items": [{"id": "0", "facts": {**FACTS, "commute_min": 121}}]},
    ],
)
def test_invalid_inputs_are_rejected_before_secret_access(monkeypatch, body):
    key = Mock()
    monkeypatch.setattr(ex, "_api_key", key)
    res = TestClient(ex.app).post(PATH, json=body)
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"
    key.assert_not_called()


@pytest.mark.parametrize("enabled", ["false", "true"])
def test_local_http_cannot_read_a_secret_or_call_provider(monkeypatch, enabled):
    monkeypatch.setenv("SARI_ENABLE_EXPLANATIONS", enabled)
    monkeypatch.setenv("ANTHROPIC_SECRET_ARN", "test-reference")
    secret = Mock()
    client = Mock()
    monkeypatch.setattr(ex, "_api_key", secret)
    monkeypatch.setattr(httpx, "AsyncClient", client)
    for app in (recommendation_app, ex.app):
        result = TestClient(app).post(PATH, json=payload("0"))
        assert result.status_code == 200
        assert result.json()["data"]["items"][0]["source"] == "template"
    secret.assert_not_called()
    client.assert_not_called()


def test_secret_denied_and_absent_arn_keep_template(mocked_lambda, monkeypatch):
    api, secret = mocked_lambda
    messages = Mock()
    secret.side_effect = RuntimeError("denied")
    client = api(messages)
    for _ in range(2):
        result = client.post(PATH, json=payload("0"))
        assert result.status_code == 200
        assert result.json()["data"]["items"][0]["source"] == "template"
        monkeypatch.delenv("ANTHROPIC_SECRET_ARN", raising=False)
    assert secret.call_count == 1
    messages.assert_not_called()


@pytest.mark.parametrize(("card", "batch"), [(0.05, 1.0), (1.0, 0.05)])
def test_card_and_batch_deadlines_cancel_slow_requests_and_preserve_completed_cards(
    mocked_lambda, monkeypatch, card, batch
):
    api, _ = mocked_lambda
    monkeypatch.setattr(ex, "CARD_TIMEOUT", card)
    monkeypatch.setattr(ex, "BATCH_TIMEOUT", batch)
    cancelled = False
    count = 0

    async def messages(_):
        nonlocal count, cancelled
        count += 1
        if count == 1:
            try:
                await asyncio.sleep(10)
            finally:
                cancelled = True
        return reply()

    started = time.monotonic()
    response = api(messages).post(PATH, json=payload("0", "1"))
    assert time.monotonic() - started < 1.0
    assert response.status_code == 200
    assert count == 2 and cancelled
    assert [i["source"] for i in response.json()["data"]["items"]] == ["template", "llm"]
