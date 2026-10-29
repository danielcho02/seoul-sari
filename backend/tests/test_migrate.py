import uuid

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from sari.db import migrate
from sari.db.migrate import MIGRATIONS_DIR, apply_migrations, ensure_login_role, handler, run


def test_out_of_order_pending_migration_is_refused_unless_allowed(empty_db, tmp_path):
    (tmp_path / "202601010000_a.sql").write_text("CREATE TABLE a (id int);")
    (tmp_path / "202601010200_c.sql").write_text("CREATE TABLE c (id int);")
    with psycopg.connect(empty_db) as conn:
        apply_migrations(conn, tmp_path)
        # 병렬 PR이 늦게 합쳐져 이미 적용한 최신 파일보다 앞 순서 파일이 생긴 경우
        (tmp_path / "202601010100_b.sql").write_text("CREATE TABLE b (id int);")
        with pytest.raises(RuntimeError, match="202601010100_b.sql"):
            apply_migrations(conn, tmp_path)

        assert apply_migrations(conn, tmp_path, allow_unordered=True) == ["202601010100_b.sql"]


def test_empty_migrations_dir_is_an_error(empty_db, tmp_path):
    with psycopg.connect(empty_db) as conn, pytest.raises(RuntimeError, match="마이그레이션 파일"):
        apply_migrations(conn, tmp_path)


def test_applied_migration_missing_from_disk_is_an_error(empty_db, tmp_path):
    first = tmp_path / "202601010000_a.sql"
    first.write_text("CREATE TABLE a (id int);")
    (tmp_path / "202601010100_b.sql").write_text("CREATE TABLE b (id int);")
    with psycopg.connect(empty_db) as conn:
        apply_migrations(conn, tmp_path)
        first.unlink()
        with pytest.raises(RuntimeError, match="202601010000_a.sql"):
            apply_migrations(conn, tmp_path)


def test_run_refuses_a_set_but_empty_password(migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    monkeypatch.setenv("SARI_API_DB_PASSWORD", "")

    with pytest.raises(ValueError, match="SARI_API_DB_PASSWORD"):
        run()


def _migrated(dsn: str) -> bool:
    with psycopg.connect(dsn) as conn:
        (table,) = conn.execute("SELECT to_regclass('public.schema_migrations')").fetchone()
    return table is not None


@pytest.mark.parametrize("env", ["SARI_API_DB_PASSWORD", "SARI_LOADER_DB_PASSWORD"])
def test_handler_requires_both_passwords(empty_db, monkeypatch, env):
    monkeypatch.setenv("DATABASE_URL", empty_db)
    monkeypatch.setenv("SARI_API_DB_PASSWORD", "test-only-password")
    monkeypatch.setenv("SARI_LOADER_DB_PASSWORD", "test-only-password")
    monkeypatch.delenv(env)

    with pytest.raises(ValueError, match=env):
        handler({}, None)
    assert not _migrated(empty_db)


def test_failed_role_setup_rolls_back_migrations_and_roles(empty_db, monkeypatch):
    ok_role = f"sari_test_{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("DATABASE_URL", empty_db)
    monkeypatch.setenv("OK_PW", "test-only-password")
    monkeypatch.setenv("BAD_PW", "test-only-password")
    # 두 번째 사용자의 권한 그룹이 없어서 GRANT가 실패한다.
    monkeypatch.setattr(
        migrate,
        "LOGIN_ROLES",
        {ok_role: ("sari_read", "OK_PW"), f"{ok_role}_x": ("no_such_group", "BAD_PW")},
    )
    try:
        with pytest.raises(psycopg.Error):
            run()
        with psycopg.connect(empty_db) as conn:
            role = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ok_role,)).fetchone()
        assert role is None
        assert not _migrated(empty_db)
    finally:
        with psycopg.connect(empty_db, autocommit=True) as conn:
            conn.execute(f'DROP ROLE IF EXISTS "{ok_role}"')


def test_apply_migrations_twice_is_harmless(empty_db):
    with psycopg.connect(empty_db) as conn:
        first = apply_migrations(conn)
        second = apply_migrations(conn)
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            ).fetchall()
        }

    assert first == sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql"))
    assert second == []
    assert {"adm_dong", "adm_beop_map", "load_unit", "schema_migrations"} <= tables


def test_failed_migration_rolls_back_everything(empty_db, tmp_path):
    (tmp_path / "202601010000_ok.sql").write_text("CREATE TABLE ok_table (id int);")
    (tmp_path / "202601010001_bad.sql").write_text("CREATE TABLE broken (;")

    with psycopg.connect(empty_db) as conn:
        with pytest.raises(psycopg.errors.SyntaxError):
            apply_migrations(conn, tmp_path)
        exists = conn.execute("SELECT to_regclass('ok_table') IS NOT NULL").fetchone()[0]

    assert exists is False


def test_api_role_can_read_but_not_write(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        ensure_login_role(conn, "sari_api", "sari_read", "test-only-password")
        conn.commit()

    api_dsn = make_conninfo(migrated_db, user="sari_api", password="test-only-password")
    with psycopg.connect(api_dsn, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM adm_dong").fetchone()[0] == 0
        for stmt in (
            "DELETE FROM load_unit",
            "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
            " VALUES ('t', 'u', 1, 'x', 's')",
            "UPDATE adm_dong SET dong_name = 'x'",
            "CREATE TABLE public.sneaky (id int)",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(stmt)


def test_loader_role_cannot_touch_migrations_or_srid_table(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        ensure_login_role(conn, "sari_loader", "sari_write", "test-only-password")
        conn.commit()

    loader_dsn = make_conninfo(migrated_db, user="sari_loader", password="test-only-password")
    with psycopg.connect(loader_dsn, autocommit=True) as conn:
        for stmt in (
            "DELETE FROM schema_migrations",
            "UPDATE spatial_ref_sys SET srtext = 'x' WHERE srid = 4326",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(stmt)


def test_edited_applied_migration_is_rejected(empty_db, tmp_path):
    migration = tmp_path / "202601010000_a.sql"
    migration.write_text("CREATE TABLE a (id int);")
    with psycopg.connect(empty_db) as conn:
        apply_migrations(conn, tmp_path)
        migration.write_text("CREATE TABLE a (id bigint);")
        with pytest.raises(RuntimeError, match="202601010000_a.sql"):
            apply_migrations(conn, tmp_path)


def test_loader_role_can_write(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        ensure_login_role(conn, "sari_loader", "sari_write", "test-only-password")
        conn.commit()

    loader_dsn = make_conninfo(migrated_db, user="sari_loader", password="test-only-password")
    with psycopg.connect(loader_dsn) as conn:
        conn.execute(
            "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
            " VALUES ('t', 'u', 1, 'x', 's')"
        )
