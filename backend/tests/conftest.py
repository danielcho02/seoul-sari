"""DB 테스트 공용 픽스처.

TEST_DATABASE_URL(예: postgresql://postgres:postgres@localhost:5432/postgres)이 있으면
테스트마다 임시 데이터베이스를 만들고 지운다. 없으면 DB 테스트를 건너뛴다(CI는 항상 설정한다).
"""

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from sari.db.migrate import apply_migrations

ADMIN_DSN = os.environ.get("TEST_DATABASE_URL")


def _create_database() -> str:
    if not ADMIN_DSN:
        pytest.skip("TEST_DATABASE_URL이 없어 DB 테스트를 건너뛴다")
    name = f"sari_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return make_conninfo(ADMIN_DSN, dbname=name)


def _drop_database(dsn: str) -> None:
    name = conninfo_to_dict(dsn)["dbname"]
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        stmt = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)")
        conn.execute(stmt.format(sql.Identifier(name)))


@pytest.fixture
def empty_db() -> Iterator[str]:
    dsn = _create_database()
    yield dsn
    _drop_database(dsn)


@pytest.fixture
def migrated_db(empty_db: str) -> str:
    with psycopg.connect(empty_db) as conn:
        apply_migrations(conn)
    return empty_db
