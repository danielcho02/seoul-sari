import psycopg
import pytest

from sari.safety_scores import (
    insufficient_districts,
    measure_safety_points,
    safety_band,
    safety_score,
    sort_safety_reference,
)


def test_insufficient_districts():
    counts = {str(i): {"cctv": 100, "bell": 10} for i in range(25)}

    counts["0"] = {"cctv": 19, "bell": 0}
    counts["1"] = {"cctv": 20, "bell": 10}

    assert insufficient_districts(counts) == {
        "cctv": {"0"},
        "bell": {"0"},
    }


def test_zero_cctv_median_blocks_publication():
    counts = {
        str(i): {
            "cctv": 0 if i < 13 else 100,
            "bell": 10,
        }
        for i in range(25)
    }

    with pytest.raises(ValueError, match="중앙값"):
        insufficient_districts(counts)


def test_reference_excludes_missing_values():
    rows = [
        {"cctv": 0, "bell": None},
        {"cctv": 10, "bell": 5},
        {"cctv": 20, "bell": 10},
    ]

    assert sort_safety_reference(rows) == {
        "cctv": [0, 10, 20],
        "bell": [5, 10],
    }


def test_safety_score():
    reference = {
        "cctv": [0, 10, 20, 30],
        "bell": [0, 5, 10, 15],
    }

    assert safety_score({"cctv": 20, "bell": 5}, reference) == 62.5

    assert safety_score({"cctv": 20, "bell": None}, reference) == 75.0

    assert safety_score({"cctv": None, "bell": None}, reference) is None

    assert safety_score({"cctv": 0, "bell": 0}, reference) == 0.0


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (None, None),
        (0.0, "low"),
        (32.9, "low"),
        (33.0, "medium"),
        (66.9, "medium"),
        (67.0, "high"),
        (100.0, "high"),
    ],
)
def test_safety_band(score, expected):
    assert safety_band(score) == expected


def test_safety_radius(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        conn.execute(
            """
            INSERT INTO safety_facility (
                source,
                source_id,
                kind,
                purpose,
                camera_count,
                geom,
                base_date
            )
            SELECT
                'safety-cctv',
                meters::text,
                'cctv',
                '방범',
                1,
                ST_Project(
                    ST_SetSRID(
                        ST_MakePoint(127.0, 37.5), 4326
                    )::geography,
                    meters,
                    0
                )::geometry,
                DATE '2026-12-01'
            FROM unnest(
                ARRAY[599, 600, 600.001, 601]
            ) AS m(meters)
            """
        )

        counts = measure_safety_points(
            conn,
            [
                ("dong-test", "11110", 127.0, 37.5),
                ("building-test", "11110", 127.0, 37.5),
            ],
            {"cctv": set(), "bell": set()},
        )

        assert counts["dong-test"] == {
            "cctv": 2,
            "bell": 0,
        }

        assert counts["building-test"] == counts["dong-test"]

        missing = measure_safety_points(
            conn,
            [("dong-test", "11110", 127.0, 37.5)],
            {"cctv": {"11110"}, "bell": set()},
        )

        assert missing["dong-test"] == {
            "cctv": None,
            "bell": 0,
        }
