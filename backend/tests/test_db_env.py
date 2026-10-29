import pytest

from sari.db.env import database_url


def test_database_url_raises_when_no_connection_settings(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        database_url()


def test_database_url_treats_empty_value_as_unset(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.delenv("PGHOST", raising=False)

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        database_url()


def test_database_url_returns_the_variable(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/db")

    assert database_url() == "postgresql://u@h/db"


def test_database_url_allows_pg_variables_used_by_lambda(monkeypatch):
    # infra/template.yaml은 Lambda에 PGHOST 등 PG* 변수만 준다. 빈 DSN이면 libpq가 그걸 읽는다.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PGHOST", "db.example")

    assert database_url() == ""
