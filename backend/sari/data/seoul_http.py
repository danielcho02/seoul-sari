"""서울시 Open API 공통 HTTP 전송 및 보안 정책."""

import os
import urllib.request
from threading import local
from urllib.parse import urlsplit

RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # 허용되지 않은 호스트와 전송 방식으로 이동하지 않는다.
        return None


_THREAD_LOCAL = local()


def get_opener():
    """각 작업 스레드에서 독립적인 HTTP opener를 사용한다."""
    if not hasattr(_THREAD_LOCAL, "opener"):
        _THREAD_LOCAL.opener = urllib.request.build_opener(_NoRedirect)

    return _THREAD_LOCAL.opener


def validate_seoul_url(url: str) -> None:
    """서울시 API의 허용된 주소 및 전송 방식만 사용한다."""
    parsed = urlsplit(url)

    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname != "openapi.seoul.go.kr"
        or (parsed.port if parsed.port is not None else 443)
        != (8088 if parsed.scheme == "http" else 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("허용되지 않은 서울시 API 주소")

    if parsed.scheme == "http" and os.environ.get("SARI_ALLOW_INSECURE_SEOUL_API") != "1":
        raise RuntimeError(
            "서울시 API가 HTTP를 사용합니다. "
            "docs/deploy.md의 로컬 전월세 수집 조건과 "
            "인증키 노출 위험을 확인한 뒤 "
            "SARI_ALLOW_INSECURE_SEOUL_API=1을 설정하세요."
        )
