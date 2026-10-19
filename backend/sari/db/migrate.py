"""SQL 마이그레이션 적용기.

로컬·CI: `uv run python -m sari.db.migrate` (DATABASE_URL 또는 PG* 환경변수).
AWS: VPC 안 Lambda(handler)로 실행한다. RDS는 밖에서 접속할 수 없다.
"""

import logging
import os
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# 로그인 사용자 → (권한 그룹, 비밀번호 환경변수). 비밀번호는 로그에 남기지 않는다.
LOGIN_ROLES = {
    "sari_api": ("sari_read", "SARI_API_DB_PASSWORD"),
    "sari_loader": ("sari_write", "SARI_LOADER_DB_PASSWORD"),
}


def apply_migrations(conn: psycopg.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """미적용 파일을 이름순으로 한 트랜잭션에서 적용한다. 하나라도 실패하면 모두 되돌린다."""
    with conn.transaction():
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations"
            " (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        # 동시에 두 번 실행되면 두 번째는 첫 번째가 끝날 때까지 기다린다.
        conn.execute("LOCK TABLE schema_migrations IN EXCLUSIVE MODE")
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        applied = []
        for path in sorted(migrations_dir.glob("*.sql")):
            if path.name in done:
                continue
            conn.execute(path.read_text(encoding="utf-8"))  # type: ignore[arg-type]
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied


def ensure_login_role(conn: psycopg.Connection, name: str, group: str, password: str) -> None:
    """로그인 사용자를 만들거나 비밀번호를 갱신하고 권한 그룹에 넣는다."""
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    stmt = "ALTER ROLE {} LOGIN PASSWORD {}" if exists else "CREATE ROLE {} LOGIN PASSWORD {}"
    conn.execute(sql.SQL(stmt).format(sql.Identifier(name), sql.Literal(password)))
    conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(name)))


def run() -> dict[str, Any]:
    with psycopg.connect(os.environ.get("DATABASE_URL", "")) as conn:
        applied = apply_migrations(conn)
        roles = []
        for name, (group, env_var) in LOGIN_ROLES.items():
            password = os.environ.get(env_var)
            if password:
                ensure_login_role(conn, name, group, password)
                roles.append(name)
    result = {"applied": applied, "login_roles": roles}
    logger.info("migrations done: %s", result)
    return result


def handler(event: dict, context: object) -> dict[str, Any]:
    return run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
