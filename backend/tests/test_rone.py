import json
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from sari.data.rone import load_rates
from sari.data.snapshot import write_snapshot

SOURCE = "rone-a_2024_00160"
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


def _snapshot(root, rows, *, total=None):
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
        SOURCE,
        COLLECTED,
        {"page_0001.json": json.dumps(raw, ensure_ascii=False).encode()},
        source_url="https://example.test",
        base_date="2026-09-30",
        row_count=len(rows),
    )


def _stored(conn):
    return conn.execute("""
        SELECT month, size_band, rate_pct, snapshot
        FROM conversion_rate
        WHERE region = '서울'
        ORDER BY month, size_band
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

        assert load_rates(conn, folder) == 3
        assert before == _stored(conn)

    snapshot = f"raw/{SOURCE}/2026-12-01"

    assert before == [
        (date(2026, 9, 1), "30to60", Decimal("4.56"), snapshot),
        (date(2026, 9, 1), "gt60", Decimal("4.55"), snapshot),
        (date(2026, 9, 1), "le30", Decimal("4.63"), snapshot),
    ]


@pytest.mark.parametrize(
    "case",
    [
        "missing_size",
        "duplicate",
        "wrong_table",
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
