import json
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from sari.data import rone_collect
from sari.data.rone import load_rates, publish_rates
from sari.data.snapshot import read_snapshot, write_snapshot

SOURCE = "rone-a_2024_00160"
OTHER_SOURCE = "rone-a_2024_00161"
COLLECTED = date(2026, 12, 1)


def _row(size="500001", rate="4.63", **changes):
    row = {
        "STATBL_ID": "A_2024_00160",
        "GRP_ID": "900006",
        "GRP_NM": "서울",
        "DTACYCLE_CD": "MM",
        "ITM_ID": "100001",
        "UI_NM": "%",
        "CLS_ID": size,
        "WRTTIME_IDTFR_ID": "202609",
        "DTA_VAL": rate,
    }

    row.update(changes)
    return row


def _rows():
    return [
        _row("500001", "4.63"),
        _row("500002", "4.56"),
        _row("500003", "4.55"),
    ]


def _snapshot(root, rows, *, total=None, source=SOURCE, collected=COLLECTED):
    raw = {
        "SttsApiTblData": [
            {
                "head": [
                    {"list_total_count": (len(rows) if total is None else total)},
                    {"RESULT": {"CODE": "INFO-000"}},
                ]
            },
            {"row": rows},
        ]
    }

    return write_snapshot(
        root,
        source,
        collected,
        {"page_0001.json": json.dumps(raw, ensure_ascii=False).encode()},
        source_url="https://example.test",
        base_date="2026-09-30",
        row_count=len(rows),
    )


def _stored(conn):
    return conn.execute("""
        SELECT source, month, size_band, rate_pct, collected
        FROM rone_conversion_rate
        ORDER BY source, month, size_band
    """).fetchall()


def test_rone_loads_seoul_rates_idempotently(migrated_db, tmp_path):
    rows = _rows()

    # 다른 지역은 적재하지 않는다.
    rows.append(
        _row(
            GRP_ID="900099",
            GRP_NM="테스트지역",
        )
    )

    folder = _snapshot(tmp_path, rows)

    with psycopg.connect(migrated_db) as conn:
        assert load_rates(conn, folder) == 3

        before = _stored(conn)

        assert load_rates(conn, folder) == 0
        assert before == _stored(conn)

    assert before == [
        (SOURCE, date(2026, 9, 1), "30to60", Decimal("4.56"), COLLECTED),
        (SOURCE, date(2026, 9, 1), "gt60", Decimal("4.55"), COLLECTED),
        (SOURCE, date(2026, 9, 1), "le30", Decimal("4.63"), COLLECTED),
    ]


def test_rone_keeps_sources_and_newer_revisions_separate_from_published_rates(
    migrated_db, tmp_path
):
    current = _snapshot(tmp_path, _rows())
    old_rows = _rows()
    old_rows[0]["DTA_VAL"] = "4.11"
    old = _snapshot(tmp_path, old_rows, collected=date(2026, 11, 30))
    other_rows = [dict(row, STATBL_ID="A_2024_00161", DTA_VAL="7.35") for row in _rows()]
    other = _snapshot(tmp_path, other_rows, source=OTHER_SOURCE)

    with psycopg.connect(migrated_db) as conn:
        conn.execute("""
            INSERT INTO conversion_rate (month, size_band, rate_pct, snapshot)
            VALUES ('2026-09-01', 'le30', 5.10, 'approved')
        """)
        conn.execute("SET LOCAL ROLE sari_write")
        assert load_rates(conn, current) == 3
        assert load_rates(conn, other) == 3
        assert load_rates(conn, old) == 0

        assert conn.execute("""
            SELECT source, rate_pct, collected FROM rone_conversion_rate
            WHERE size_band = 'le30' ORDER BY source
        """).fetchall() == [
            (SOURCE, Decimal("4.63"), COLLECTED),
            (OTHER_SOURCE, Decimal("7.35"), COLLECTED),
        ]
        assert conn.execute("SELECT rate_pct, snapshot FROM conversion_rate").fetchall() == [
            (Decimal("5.10"), "approved"),
        ]


@pytest.mark.parametrize(
    "case",
    [
        "missing_size",
        "duplicate",
        "wrong_table",
        "month_suffix",
        "invalid_month",
        "invalid_rate",
        "wrong_total",
    ],
)
def test_rone_rejects_invalid_snapshot_and_preserves_rates(migrated_db, tmp_path, case):
    original = _snapshot(tmp_path / "original", _rows())

    rows = _rows()
    total = None

    if case == "missing_size":
        rows.pop()

    elif case == "duplicate":
        rows.append(dict(rows[0]))

    elif case == "wrong_table":
        rows[0]["STATBL_ID"] = "WRONG_TABLE"

    elif case == "month_suffix":
        rows[0]["WRTTIME_IDTFR_ID"] = "202609-extra"

    elif case == "invalid_month":
        rows[0]["WRTTIME_IDTFR_ID"] = "202613"

    elif case == "invalid_rate":
        rows[0]["DTA_VAL"] = "-1"

    elif case == "wrong_total":
        total = len(rows) + 1

    invalid = _snapshot(
        tmp_path / "invalid",
        rows,
        total=total,
    )

    with psycopg.connect(migrated_db) as conn:
        assert load_rates(conn, original) == 3

        before = _stored(conn)

        with pytest.raises(ValueError):
            with conn.transaction():
                load_rates(conn, invalid)

        assert before == _stored(conn)


def _published(conn):
    return conn.execute("""
        SELECT month, size_band, rate_pct, snapshot
        FROM conversion_rate
        WHERE region = '서울'
        ORDER BY month, size_band
    """).fetchall()


def test_publish_rone_rates_idempotently(migrated_db, tmp_path):
    folder = _snapshot(tmp_path, _rows())

    with psycopg.connect(migrated_db) as conn:
        conn.execute("SET LOCAL ROLE sari_write")

        assert load_rates(conn, folder) == 3
        assert _published(conn) == []

        assert publish_rates(conn, SOURCE) == 3

        before = _published(conn)

        assert publish_rates(conn, SOURCE) == 0
        assert _published(conn) == before

    snapshot = f"raw/{SOURCE}/{COLLECTED.isoformat()}"

    assert before == [
        (date(2026, 9, 1), "30to60", Decimal("4.56"), snapshot),
        (date(2026, 9, 1), "gt60", Decimal("4.55"), snapshot),
        (date(2026, 9, 1), "le30", Decimal("4.63"), snapshot),
    ]


def test_publish_rone_rates_updates_newer_revision(migrated_db, tmp_path):
    original = _snapshot(tmp_path, _rows())

    revised_rows = _rows()
    revised_rows[0]["DTA_VAL"] = "4.75"

    revised = _snapshot(
        tmp_path,
        revised_rows,
        collected=date(2026, 12, 2),
    )

    with psycopg.connect(migrated_db) as conn:
        assert load_rates(conn, original) == 3
        assert publish_rates(conn, SOURCE) == 3

        assert load_rates(conn, revised) == 3
        assert publish_rates(conn, SOURCE) == 3

        assert conn.execute("""
            SELECT rate_pct, snapshot
            FROM conversion_rate
            WHERE size_band = 'le30'
        """).fetchone() == (
            Decimal("4.75"),
            f"raw/{SOURCE}/2026-12-02",
        )


def test_publish_rone_preserves_previous_month(migrated_db, tmp_path):
    previous_rows = [dict(row, WRTTIME_IDTFR_ID="202608") for row in _rows()]

    previous = _snapshot(
        tmp_path,
        previous_rows,
        collected=date(2026, 11, 30),
    )

    current = _snapshot(tmp_path, _rows())

    with psycopg.connect(migrated_db) as conn:
        assert load_rates(conn, previous) == 3
        assert publish_rates(conn, SOURCE) == 3

        before = _published(conn)

        assert load_rates(conn, current) == 3
        assert publish_rates(conn, SOURCE) == 3

        after = _published(conn)

        assert len(after) == 6
        assert after[:3] == before


def test_publish_rone_rejects_empty_source(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="후보가 없다"):
            publish_rates(conn, SOURCE)

        assert _published(conn) == []


def test_publish_rone_rejects_other_published_source(migrated_db, tmp_path):
    folder = _snapshot(tmp_path, _rows())

    other_rows = [dict(row, STATBL_ID="A_2024_00161") for row in _rows()]

    other = _snapshot(
        tmp_path,
        other_rows,
        source=OTHER_SOURCE,
    )

    with psycopg.connect(migrated_db) as conn:
        assert load_rates(conn, folder) == 3
        assert load_rates(conn, other) == 3
        assert publish_rates(conn, SOURCE) == 3

        before = _published(conn)

        with pytest.raises(ValueError, match="다른 원천"):
            publish_rates(conn, OTHER_SOURCE)

        assert _published(conn) == before


def test_publish_rone_rejects_incomplete_month(migrated_db, tmp_path):
    folder = _snapshot(tmp_path, _rows())

    with psycopg.connect(migrated_db) as conn:
        assert load_rates(conn, folder) == 3

        conn.execute("""
            DELETE FROM rone_conversion_rate
            WHERE size_band = 'gt60'
        """)

        with pytest.raises(ValueError, match="규모별 전환율 누락"):
            publish_rates(conn, SOURCE)

        assert _published(conn) == []


def test_publish_rone_rejects_older_revision(migrated_db, tmp_path):
    folder = _snapshot(tmp_path, _rows())

    with psycopg.connect(migrated_db) as conn:
        assert load_rates(conn, folder) == 3

        conn.execute(
            """
            INSERT INTO conversion_rate
                (month, size_band, rate_pct, snapshot)
            VALUES ('2026-09-01', 'le30', 4.80, %s)
            """,
            (f"raw/{SOURCE}/2026-12-02",),
        )

        before = _published(conn)

        with pytest.raises(ValueError, match="이전 수집본"):
            publish_rates(conn, SOURCE)

        assert _published(conn) == before


def _api_response(rows, total):
    return json.dumps(
        {
            "SttsApiTblData": [
                {
                    "head": [
                        {"list_total_count": total},
                        {"RESULT": {"CODE": "INFO-000"}},
                    ]
                },
                {"row": rows},
            ]
        },
        ensure_ascii=False,
    ).encode()


def _collect_test_rates(tmp_path):
    return rone_collect.collect_rates(
        key="test-key",
        source=SOURCE,
        start_month=date(2026, 8, 1),
        end_month=date(2026, 11, 1),
        collected=COLLECTED,
        root=tmp_path,
    )


def test_rone_collects_multiple_pages(monkeypatch, tmp_path):
    rows = _rows()
    calls = []

    monkeypatch.setattr(rone_collect, "PAGE_SIZE", 2)

    def fetch(key, source, start_month, end_month, page):
        calls.append(page)

        assert source == SOURCE
        assert start_month == date(2026, 8, 1)
        assert end_month == date(2026, 11, 1)

        start = (page - 1) * 2
        return _api_response(rows[start : start + 2], len(rows))

    monkeypatch.setattr(rone_collect, "fetch_page", fetch)

    folder = _collect_test_rates(tmp_path)
    manifest, files = read_snapshot(folder)

    assert calls == [1, 2]
    assert manifest["row_count"] == 3
    assert manifest["source"] == SOURCE
    assert manifest["base_date"] == "2026-09-30"
    assert len(files) == 2
    assert "test-key" not in manifest["source_url"]


@pytest.mark.parametrize(
    "case",
    [
        "changed_total",
        "short_page",
        "missing_band",
        "outside_period",
    ],
)
def test_rone_collect_rejects_invalid_response(monkeypatch, tmp_path, case):
    rows = _rows()

    monkeypatch.setattr(rone_collect, "PAGE_SIZE", 2)

    if case == "missing_band":
        rows.pop()

    elif case == "outside_period":
        rows = [dict(row, WRTTIME_IDTFR_ID="202607") for row in rows]

    def fetch(key, source, start_month, end_month, page):
        start = (page - 1) * 2
        page_rows = rows[start : start + 2]
        total = len(rows)

        if case == "changed_total" and page == 2:
            total += 1

        elif case == "short_page" and page == 1:
            page_rows = page_rows[:1]

        return _api_response(page_rows, total)

    monkeypatch.setattr(rone_collect, "fetch_page", fetch)

    with pytest.raises(ValueError):
        _collect_test_rates(tmp_path)

    assert not (tmp_path / "raw" / SOURCE / COLLECTED.isoformat()).exists()


def test_rone_collect_requires_api_key(tmp_path):
    with pytest.raises(ValueError, match="RONE_API_KEY"):
        rone_collect.collect_rates(
            key="",
            source=SOURCE,
            start_month=date(2026, 8, 1),
            end_month=date(2026, 11, 1),
            collected=COLLECTED,
            root=tmp_path,
        )


def test_rone_collect_preserves_existing_snapshot(monkeypatch, tmp_path):
    original = _snapshot(tmp_path, _rows())
    before = read_snapshot(original)

    def unexpected_fetch(*args):
        pytest.fail("기존 스냅샷이 있으면 API를 호출하지 않아야 한다")

    monkeypatch.setattr(rone_collect, "fetch_page", unexpected_fetch)

    with pytest.raises(FileExistsError):
        _collect_test_rates(tmp_path)

    assert read_snapshot(original) == before
