"""한 행을 돌려줘야 하는 조회(집계·체크섬·버전)를 위한 도우미."""

from typing import Any

import psycopg
from psycopg.abc import Params, QueryNoTemplate


def fetch_one(
    conn: psycopg.Connection, query: QueryNoTemplate, params: Params | None = None
) -> tuple[Any, ...]:
    """행이 없으면 None을 인덱싱하다 터지는 대신 무엇이 비었는지 알리는 오류를 낸다."""
    row = conn.execute(query, params).fetchone()
    if row is None:
        raise LookupError(f"행이 없다: {query!r}")
    return row
