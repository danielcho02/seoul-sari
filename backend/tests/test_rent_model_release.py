"""S7a 실데이터 예측 발행본과 DB/API 연결 검사."""

import csv
import io
import json
from datetime import date

import psycopg
import pytest
import s4_fixtures as fx
import s6b_fixtures as bx

from sari.api.predictions import load_published_predictions
from sari.data import rent_model_release as release
from sari.data.snapshot import write_snapshot
from sari.jobs import load_handler

AS_OF = date(2026, 10, 19)
BASE_DATE = date(2026, 8, 31)


def _csv(rows):
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(release.FIELDS)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def _rows(key, beop, housing_type, band):
    return [
        (
            key,
            beop,
            housing_type,
            band,
            deposit,
            90 - i * 10,
            "model",
            "False",
            "",
        )
        for i, deposit in enumerate(release.STEPS)
    ]


def _sample():
    return _rows(
        "1162059500100100000-apt",
        "1162059500",
        "아파트",
        "le33",
    )


def test_prediction_rows_are_valid():
    rows = release.parse_rows(_csv(_sample()), "model")

    assert len(rows) == 5
    assert [r[2] for r in rows] == list(release.STEPS)
    assert [r[3] for r in rows] == [90, 80, 70, 60, 50]


@pytest.mark.parametrize(
    "damage",
    (
        "missing",
        "duplicate",
        "increasing",
        "source",
        "key",
        "zero",
    ),
)
def test_invalid_prediction_rows_are_rejected(damage):
    rows = _sample()

    if damage == "missing":
        rows.pop()

    elif damage == "duplicate":
        rows[-1] = rows[0]

    else:
        row = list(rows[0])

        if damage == "increasing":
            row[5] = 1
        elif damage == "source":
            row[6] = "baseline"
        elif damage == "key":
            row[0] = "1162059500-0010-0000-아파트"
        elif damage == "zero":
            row[5] = 0

        rows[0] = tuple(row)

    with pytest.raises(ValueError):
        release.parse_rows(_csv(rows), "model")


def _snapshot(conn, root, *, wrong_input=False):
    groups = conn.execute("""
        SELECT b.building_key, b.beop_cd10,
               b.housing_type, s.area_band
        FROM building_stats s
        JOIN building b USING (building_key)
        ORDER BY b.building_key, s.area_band
    """).fetchall()

    rows = [row for group in groups for row in _rows(*group)]

    inputs = release.input_fingerprints(conn)

    if wrong_input:
        inputs["rent_contract"] = "0" * 64

    report = {
        "decision": "model",
        "periods": {
            "test_end": BASE_DATE.isoformat(),
        },
        "production": {
            "graph_sha256": bx.GRAPH_SHA,
            "input_fingerprints": inputs,
            "building_bands": len(groups),
        },
        "verification": {
            "same_seed_metrics": True,
            "monotonic_samples": 100,
        },
    }

    return write_snapshot(
        root,
        release.SOURCE,
        AS_OF,
        {
            "predictions.csv": _csv(rows),
            "evaluation.json": json.dumps(
                report,
                ensure_ascii=False,
            ).encode("utf-8"),
        },
        source_url="test",
        base_date=BASE_DATE.isoformat(),
        row_count=len(rows),
        area="derived",
    )


def test_publish_repeat_read_and_reject_wrong_input(
    migrated_db,
    tmp_path,
):
    with psycopg.connect(migrated_db) as conn:
        fx.seed(conn)
        bx.seed_buildings(conn)

        folder = _snapshot(conn, tmp_path / "good")
        conn.commit()

        first = release.load_release(
            conn,
            folder,
            bx.GRAPH_SHA,
        )

        second = release.load_release(
            conn,
            folder,
            bx.GRAPH_SHA,
        )

        assert first == second
        assert first["status"] == "loaded"

        key = "1162059500100100000-apt"

        got, status = load_published_predictions(
            conn,
            [key],
            "le33",
            BASE_DATE,
            bx.GRAPH_SHA,
        )

        assert status == "ok"
        assert got is not None
        assert set(got.by_key) == {(key, "le33")}
        assert got.by_key[(key, "le33")].source == "model"

        assert [d for d, _ in got.by_key[(key, "le33")].steps] == list(release.STEPS)

        stale, status = load_published_predictions(
            conn,
            [key],
            "le33",
            date(2026, 7, 31),
            bx.GRAPH_SHA,
        )

        assert stale is None
        assert status == "unavailable"

        stale, status = load_published_predictions(
            conn,
            [key],
            "le33",
            BASE_DATE,
            "0" * 64,
        )

        assert stale is None
        assert status == "unavailable"

        bad = _snapshot(
            conn,
            tmp_path / "bad",
            wrong_input=True,
        )
        conn.commit()

        with pytest.raises(
            ValueError,
            match="input fingerprint mismatch",
        ):
            release.load_release(
                conn,
                bad,
                bx.GRAPH_SHA,
            )

        count = conn.execute("""
            SELECT count(*)
            FROM rent_model_prediction
        """).fetchone()

        assert count == (first["row_count"],)


def test_internal_action_validates_request(monkeypatch):
    monkeypatch.setattr(
        load_handler,
        "load_rent_model_release",
        lambda collected, digest: {
            "collected": collected,
            "digest": digest,
        },
    )

    event = {
        "action": "load_rent_model_release",
        "collected": AS_OF.isoformat(),
        "manifest_sha256": "a" * 64,
    }

    result = load_handler._internal_action(event)

    assert result["collected"] == AS_OF
    assert result["digest"] == "a" * 64

    with pytest.raises(ValueError):
        load_handler._internal_action(
            {
                **event,
                "manifest_sha256": "invalid",
            }
        )

    with pytest.raises(ValueError):
        load_handler._internal_action(
            {
                **event,
                "bucket": "other",
            }
        )
