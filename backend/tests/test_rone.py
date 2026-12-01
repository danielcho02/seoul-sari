import json
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from sari.data.rone import load_rates
from sari.data.snapshot import write_snapshot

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
