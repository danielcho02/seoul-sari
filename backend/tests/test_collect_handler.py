"""수집 Lambda 뼈대: 키가 없으면 아무것도 부르지 않는다."""

import socket
import urllib.request

import pytest

from sari.jobs.collect_handler import handler

EVENT = {"source": "seoul-rent"}


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("네트워크를 부르면 안 된다")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.mark.parametrize("key", [None, ""])
def test_without_key_calls_nothing(monkeypatch, no_network, key):
    if key is None:
        monkeypatch.delenv("SEOUL_OPEN_API_KEY", raising=False)
    else:
        monkeypatch.setenv("SEOUL_OPEN_API_KEY", key)  # 템플릿 기본값은 빈 문자열이다

    assert handler(EVENT, None) == {"status": "skipped", "reason": "no_api_key"}


def test_with_key_fails_loudly_until_collection_code_exists(monkeypatch, no_network):
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "test-only-key")
    with pytest.raises(NotImplementedError, match="S1b"):
        handler(EVENT, None)
