"""SQL 마이그레이션 적용기.

로컬·CI: `uv run python -m sari.db.migrate` (DATABASE_URL, 또는 Lambda처럼 PGHOST 등 PG* 환경변수).
AWS: VPC 안 Lambda(handler)로 실행한다. RDS는 밖에서 접속할 수 없다.

모든 미적용 파일과 로그인 사용자 설정을 한 트랜잭션에서 돌린다. 그래서 트랜잭션 안에서
못 쓰는 문(`CREATE INDEX CONCURRENTLY` 등)은 마이그레이션에 쓸 수 없다. `ALTER TYPE ... ADD VALUE`는
되지만(PG 12+), 새 값은 커밋 전에 쓸 수 없으므로 같은 실행의 뒤 파일에서도 쓰지 않는다.
"""

import hashlib
import logging
import os
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from sari.db.env import database_url

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_LOCK_KEY = 0x5A_41_52_49  # "SARI", 마이그레이션 동시 실행 방지용 advisory lock 키

# 로그인 사용자 → (권한 그룹, 비밀번호 환경변수). 비밀번호는 로그에 남기지 않는다.
LOGIN_ROLES = {
    "sari_api": ("sari_read", "SARI_API_DB_PASSWORD"),
    "sari_loader": ("sari_write", "SARI_LOADER_DB_PASSWORD"),
}


def apply_migrations(
    conn: psycopg.Connection,
    migrations_dir: Path = MIGRATIONS_DIR,
    allow_unordered: bool = False,
) -> list[str]:
    """미적용 파일을 이름순으로 한 트랜잭션에서 적용한다. 하나라도 실패하면 모두 되돌린다.

    전진 전용이다(되돌림 파일이 없다). 되돌릴 때는 새 마이그레이션을 쓴다(docs/deploy.md).
    """
    files = sorted(migrations_dir.glob("*.sql"))
    if not files:
        raise RuntimeError(f"마이그레이션 파일이 없다: {migrations_dir}")
    with conn.transaction():
        # 동시에 두 번 실행되면 두 번째는 첫 번째가 끝날 때까지 기다린다(테이블 생성 전부터).
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY,"
            " sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = dict(conn.execute("SELECT name, sha256 FROM schema_migrations").fetchall())
        missing = sorted(done.keys() - {p.name for p in files})
        if missing:
            raise RuntimeError(f"적용한 마이그레이션 파일이 사라졌다: {', '.join(missing)}")
        # 병렬 PR이 늦게 합쳐지면 이미 적용한 최신 파일보다 앞 순서 파일이 생긴다.
        # 환경마다 적용 순서가 달라지므로 기본은 거부하고, 개발 DB에서만 명시적으로 허용한다.
        newest = max(done, default="")
        unordered = [p.name for p in files if p.name not in done and p.name < newest]
        if unordered and not allow_unordered:
            raise RuntimeError(
                f"이미 적용한 {newest}보다 앞 순서 마이그레이션: {', '.join(unordered)}"
                " (개발 DB면 SARI_ALLOW_UNORDERED_MIGRATIONS=1)"
            )
        applied = []
        for path in files:
            text = path.read_text(encoding="utf-8")
            digest = hashlib.sha256(text.encode()).hexdigest()
            if path.name in done:
                if done[path.name] != digest:
                    raise RuntimeError(f"이미 적용한 마이그레이션이 바뀌었다: {path.name}")
                continue
            conn.execute(text)  # type: ignore[arg-type]
            conn.execute(
                "INSERT INTO schema_migrations (name, sha256) VALUES (%s, %s)", (path.name, digest)
            )
            applied.append(path.name)
    return applied


def ensure_login_role(conn: psycopg.Connection, name: str, group: str, password: str) -> None:
    """로그인 사용자를 만들거나 비밀번호를 갱신하고 권한 그룹에 넣는다."""
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    stmt = "ALTER ROLE {} LOGIN PASSWORD {}" if exists else "CREATE ROLE {} LOGIN PASSWORD {}"
    conn.execute(sql.SQL(stmt).format(sql.Identifier(name), sql.Literal(password)))
    conn.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(group), sql.Identifier(name)))


def run() -> dict[str, Any]:
    # 변수가 없으면(로컬) 로그인 사용자를 만들지 않는다. 있는데 비어 있으면 배포 설정 오류다.
    empty = [env for _, env in LOGIN_ROLES.values() if os.environ.get(env) == ""]
    if empty:
        raise ValueError(f"비밀번호 환경변수가 비어 있다: {', '.join(empty)}")
    allow_unordered = os.environ.get("SARI_ALLOW_UNORDERED_MIGRATIONS") == "1"
    with psycopg.connect(database_url()) as conn, conn.transaction():
        # 바깥 트랜잭션이 advisory lock을 끝까지 쥔다.
        # 사용자 설정이 실패하면 마이그레이션도 되돌린다.
        applied = apply_migrations(conn, allow_unordered=allow_unordered)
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
    # 배포 환경에서는 두 로그인 사용자가 반드시 있어야 한다. 조용히 건너뛰지 않는다.
    missing = [env for _, env in LOGIN_ROLES.values() if not os.environ.get(env)]
    if missing:
        raise ValueError(f"비밀번호 환경변수가 없거나 비어 있다: {', '.join(missing)}")
    return run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
