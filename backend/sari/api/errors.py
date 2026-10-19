"""오류 봉투: 422를 포함한 모든 오류를 {success, data, error, meta}로 감싼다(plan S4).

FastAPI 기본 {"detail": …}는 내보내지 않는다. 메시지는 고정 문구이고 입력값·예외 메시지는
돌려주지도 로그에 남기지도 않는다(목적지 좌표가 섞일 수 있다, 데이터 규칙 1).
"""

import logging

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

RETRY_MESSAGE = "잠시 후 다시 시도해 주세요."


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str = RETRY_MESSAGE) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


def error_response(
    status: int, code: str, message: str, fields: list[str] | None = None
) -> JSONResponse:
    error = {"code": code, "message": message, "fields": fields or []}
    return JSONResponse(
        {"success": False, "data": None, "error": error, "meta": None}, status_code=status
    )


async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # 입력값과 Pydantic 메시지는 돌려주지 않는다. 필드 경로만 준다.
    fields = sorted({".".join(str(p) for p in e["loc"][1:]) or "body" for e in exc.errors()})
    return error_response(422, "VALIDATION_ERROR", "입력값을 확인해 주세요.", fields)


_HTTP_CODES = {
    404: ("NOT_FOUND", "없는 경로입니다."),
    405: ("METHOD_NOT_ALLOWED", "허용하지 않는 메서드입니다."),
}


async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code, message = _HTTP_CODES.get(exc.status_code, ("HTTP_ERROR", "요청을 처리할 수 없습니다."))
    return error_response(exc.status_code, code, message)


async def _app_error(request: Request, exc: AppError) -> JSONResponse:
    return error_response(exc.status, exc.code, exc.message)


async def _db_error(request: Request, exc: psycopg.Error) -> JSONResponse:
    logger.error("db error: %s", type(exc).__name__)
    return error_response(503, "DB_UNAVAILABLE", RETRY_MESSAGE)


async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    logger.error("unhandled error: %s", type(exc).__name__)
    return error_response(500, "INTERNAL_ERROR", RETRY_MESSAGE)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(psycopg.Error, _db_error)
    app.add_exception_handler(Exception, _unhandled)
