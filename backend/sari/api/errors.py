"""오류 봉투: 422를 포함한 모든 오류를 {success, data, error, meta}로 감싼다(plan S4).

FastAPI 기본 {"detail": …}는 내보내지 않는다. 메시지는 고정 문구이고 입력값·예외 메시지는
돌려주지도 로그에 남기지도 않는다(목적지 좌표가 섞일 수 있다, 데이터 규칙 1).
"""

import logging
import traceback
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sari.api.schemas import ErrorBody, ErrorCode, ErrorEnvelope

logger = logging.getLogger(__name__)

RETRY_MESSAGE = "잠시 후 다시 시도해 주세요."
RETRY_AFTER_S = 30  # 503(DB·데이터 준비 중) 응답의 Retry-After
MAX_ERROR_FIELDS = 20  # 모르는 필드 이름을 끝없이 되돌려주지 않는다
# 정상 요청은 1KB 안쪽이다. 크게 받으면 모르는 키마다 검증 오류를 만들다 메모리(Lambda 512MB)와
# 시간을 태운다. 넘으면 파싱 전에 413으로 끊는다.
MAX_BODY_BYTES = 4096


class AppError(Exception):
    def __init__(
        self,
        status: int,
        code: ErrorCode,
        message: str = RETRY_MESSAGE,
        fields: list[str] | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code: ErrorCode = code
        self.message = message
        self.fields = (fields or [])[:MAX_ERROR_FIELDS]


VALIDATION_MESSAGE = "입력값을 확인해 주세요."


def validation_error(fields: list[str]) -> AppError:
    """DB를 봐야 아는 입력 오류(모르는 행정동 코드 등)도 Pydantic 검증 실패와 같은 422 봉투로."""
    return AppError(422, "VALIDATION_ERROR", VALIDATION_MESSAGE, fields)


def error_response(
    status: int,
    code: ErrorCode,
    message: str,
    fields: list[str] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """계약 모델(ErrorEnvelope)로 만들어 봉투 모양이 계약과 어긋날 수 없게 한다."""
    body = ErrorEnvelope(
        success=False,
        data=None,
        error=ErrorBody(code=code, message=message, fields=fields or []),
        meta=None,
    )
    headers = dict(headers or {})
    if status == 503:
        headers["Retry-After"] = str(RETRY_AFTER_S)
    return JSONResponse(body.model_dump(mode="json"), status_code=status, headers=headers)


def log_failure(what: str, exc: BaseException) -> None:
    """예외 메시지·지역 변수에는 요청 값이 섞일 수 있어 종류·SQLSTATE·위치(파일:줄)만 남긴다."""
    frames = traceback.extract_tb(exc.__traceback__)[-3:]
    where = " < ".join(f"{Path(f.filename).name}:{f.lineno}" for f in reversed(frames))
    sqlstate = getattr(exc, "sqlstate", None)
    logger.error("%s: %s sqlstate=%s at %s", what, type(exc).__name__, sqlstate, where)


def _field(error: Any) -> str:
    if error["type"] == "json_invalid":  # loc가 ("body", 글자 위치)라 경로가 아니다
        return "body"
    return ".".join(str(p) for p in error["loc"][1:]) or "body"


async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # 입력값과 Pydantic 메시지는 돌려주지 않는다. 필드 경로만 준다.
    fields = sorted({_field(e) for e in exc.errors()})[:MAX_ERROR_FIELDS]
    return error_response(422, "VALIDATION_ERROR", VALIDATION_MESSAGE, fields)


_HTTP_CODES: dict[int, tuple[ErrorCode, str]] = {
    404: ("NOT_FOUND", "없는 경로입니다."),
    405: ("METHOD_NOT_ALLOWED", "허용하지 않는 메서드입니다."),
}


async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code, message = _HTTP_CODES.get(exc.status_code, ("HTTP_ERROR", "요청을 처리할 수 없습니다."))
    # 405의 Allow 같은 헤더는 그대로 넘긴다.
    return error_response(exc.status_code, code, message, headers=exc.headers)


async def _app_error(request: Request, exc: AppError) -> JSONResponse:
    return error_response(exc.status, exc.code, exc.message, exc.fields)


async def _db_error(request: Request, exc: psycopg.Error) -> JSONResponse:
    log_failure("db error", exc)
    return error_response(503, "DB_UNAVAILABLE", RETRY_MESSAGE)


async def _buffer_body(scope: Scope, receive: Receive) -> Receive | None:
    """본문을 MAX_BODY_BYTES까지만 읽어 두고 앱에 그대로 다시 주는 receive를 돌려준다.

    선언된 Content-Length나 실제로 읽은 크기가 한도를 넘으면 None(413)이다.
    """
    declared = dict(scope["headers"]).get(b"content-length", b"")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        return None
    messages: list[Message] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
            break
        size += len(message.get("body", b""))
        if size > MAX_BODY_BYTES:
            return None
        if not message.get("more_body", False):
            break
    pending = iter(messages)

    async def replay() -> Message:
        return next(pending, None) or await receive()

    return replay


class CatchAllMiddleware:
    """요청 앞뒤를 지킨다: 큰 본문은 파싱 전에 413, 처리기가 없는 예외는 500 봉투.

    Starlette ServerErrorMiddleware는 500을 보낸 뒤 예외를 다시 던지고, 그러면 Mangum·uvicorn이
    메시지와 트레이스백(요청 값이 섞일 수 있다)을 로그에 남긴다. 그 안쪽에서 먼저 잡는다.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        buffered = await _buffer_body(scope, receive)
        if buffered is None:
            response = error_response(413, "HTTP_ERROR", "요청 본문이 너무 큽니다.")
            await response(scope, receive, send)
            return
        receive = buffered
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            log_failure("unhandled error", exc)
            if not started:  # 이미 응답을 보내기 시작했으면 바꿀 수 없다
                response = error_response(500, "INTERNAL_ERROR", RETRY_MESSAGE)
                await response(scope, receive, send)


def register_error_handlers(app: FastAPI) -> None:
    app.exception_handler(RequestValidationError)(_validation_error)
    app.exception_handler(StarletteHTTPException)(_http_error)
    app.exception_handler(AppError)(_app_error)
    app.exception_handler(psycopg.Error)(_db_error)
    app.add_middleware(CatchAllMiddleware)
