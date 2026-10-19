import psycopg
import pytest

from sari.db.rows import fetch_one


def test_fetch_one_returns_the_row(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        assert fetch_one(conn, "SELECT %s::int, 'x'", (7,)) == (7, "x")


def test_fetch_one_raises_when_the_query_returns_no_row(migrated_db):
    with psycopg.connect(migrated_db) as conn, pytest.raises(LookupError, match="행이 없다"):
        fetch_one(conn, "SELECT 1 WHERE false")
