"""infra/template.yaml의 점검 Lambda 인라인 코드를 뽑아 로컬 HTTP 서버로 확인한다."""

import http.server
import re
import sys
import threading
import types
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[2] / "infra" / "template.yaml"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "http://evil.example.com/x")
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK-BODY")

    def log_message(self, *args):
        pass


@pytest.fixture
def env_check(monkeypatch):
    src = TEMPLATE.read_text(encoding="utf-8")
    block = re.search(r"InlineCode: \|\n(.*?)\n  SiteBucket:", src, re.S).group(1)
    code = "\n".join(line[8:] for line in block.splitlines())
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda name: None))
    mod = types.ModuleType("index")
    exec(code, mod.__dict__)  # noqa: S102 — 저장소의 템플릿 코드만 실행한다
    mod.HOSTS = {"127.0.0.1"}
    return mod


@pytest.fixture
def base_url():
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_redirect_is_not_followed(env_check, base_url):
    r = env_check.handler({"check": "http", "url": base_url + "/redir"}, None)
    assert r == {"ok": False, "status": 302, "location_host": "evil.example.com"}


def test_allowed_host_returns_body_head(env_check, base_url):
    r = env_check.handler({"check": "http", "url": base_url + "/ok"}, None)
    assert r == {"ok": True, "status": 200, "head": "OK-BODY"}


def test_other_host_is_refused(env_check):
    r = env_check.handler({"check": "http", "url": "https://evil.example.com/"}, None)
    assert r["ok"] is False
    assert "evil.example.com" in r["error"]
