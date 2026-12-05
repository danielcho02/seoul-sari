"""S7a 예상 월세 발행본 검증 및 원자적 DB 적재."""

import csv
import hashlib
import io
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import LiteralString

import psycopg
from psycopg import sql

from sari.data.building_release import _digest, _session_format
from sari.data.jibun import TYPE_CODES
from sari.data.rent import (
    EXCLUDE_RECENT_MONTHS,
    WINDOW_MONTHS,
    stats_period,
)
from sari.data.snapshot import read_snapshot
from sari.db.rows import fetch_one

SOURCE = "rent-model"
STEPS = (500, 1000, 2000, 3000, 5000)
BANDS = ("le33", "33to60", "gt60")
FIELDS = (
    "building_key",
    "beop_cd10",
    "housing_type",
    "area_band",
    "deposit_man",
    "rent_pred_man",
    "source",
    "extrapolated",
    "baseline_level",
)
MAX_BYTES = 32 * 1024 * 1024

Row = tuple[str, str, int, Decimal, bool]

INPUTS: dict[str, LiteralString] = {
    "rent_contract": """
        SELECT * FROM rent_contract
        ORDER BY natural_key COLLATE "C"
    """,
    "conversion_rate": """
        SELECT region, month, size_band, rate_pct
        FROM conversion_rate
        ORDER BY region COLLATE "C", month, size_band COLLATE "C"
    """,
    "adm_beop_map": """
        SELECT beop_cd10, adm_cd10 FROM adm_beop_map
        ORDER BY beop_cd10 COLLATE "C", adm_cd10 COLLATE "C"
    """,
    "building": """
        SELECT building_key, adm_cd10 FROM building
        ORDER BY building_key COLLATE "C"
    """,
    "building_stats": """
        SELECT building_key, area_band, period_start, period_end
        FROM building_stats
        ORDER BY building_key COLLATE "C", area_band COLLATE "C"
    """,
    "building_station_walk": """
        SELECT w.building_key, w.rank, w.station_id,
               w.walk_min, s.graph_sha256
        FROM building_station_walk w
        JOIN building_score s USING (building_key)
        ORDER BY w.building_key COLLATE "C", w.rank
    """,
}


def input_fingerprints(conn: psycopg.Connection) -> dict[str, str]:
    """기존 건물 발행본의 COPY 및 SHA-256 계산 방식을 재사용한다."""
    _session_format(conn)

    return {name: _digest(conn, sql.SQL(query)) for name, query in INPUTS.items()}


def require_period(
    conn: psycopg.Connection,
    as_of: date,
) -> tuple[date, date]:
    """지역·건물 통계 기간이 모델 발행 기준과 일치해야 한다."""
    expected = stats_period(
        as_of,
        EXCLUDE_RECENT_MONTHS,
        WINDOW_MONTHS,
    )
    start, end = expected

    queries = (
        """
        SELECT min(period_start), max(period_start),
               min(period_end), max(period_end)
        FROM rent_stats
        """,
        """
        SELECT min(period_start), max(period_start),
               min(period_end), max(period_end)
        FROM building_stats
        """,
    )

    for query in queries:
        if fetch_one(conn, query) != (start, start, end, end):
            raise ValueError("Rent/building statistics period mismatch")

    return expected


def parse_rows(data: bytes, source: str) -> list[Row]:
    """CSV 구조, 건물 키, 출처, 보증금 단계, 단조성을 검증한다."""
    if source not in ("model", "baseline"):
        raise ValueError("Invalid prediction source")

    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))

    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError("Invalid prediction columns")

    rows: list[Row] = []
    groups: dict[tuple[str, str], list[tuple[int, Decimal]]] = {}

    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("Invalid prediction row")

        key = row["building_key"]
        band = row["area_band"]

        if (
            not re.fullmatch(
                r"11[0-9]{8}[12][0-9]{8}-(apt|off|row)",
                key,
            )
            or key[:10] != row["beop_cd10"]
            or TYPE_CODES.get(row["housing_type"]) != key[-3:]
            or band not in BANDS
            or row["source"] != source
        ):
            raise ValueError("Invalid prediction identity/source")

        dep = int(row["deposit_man"])
        rent = Decimal(row["rent_pred_man"])
        flag = row["extrapolated"].lower()

        if (
            dep not in STEPS
            or not rent.is_finite()
            or not 0 <= rent <= 1000000
            or rent != rent.quantize(Decimal("0.1"))
            or flag not in ("true", "false")
            or (flag == "true") != (rent == 0)
        ):
            raise ValueError("Invalid prediction value")

        level = row["baseline_level"]

        if (
            source == "model"
            and level
            or source == "baseline"
            and level not in ("beop", "gu", "seoul", "overall")
        ):
            raise ValueError("Invalid baseline level")

        groups.setdefault((key, band), []).append((dep, rent))

        rows.append((key, band, dep, rent, flag == "true"))

    if not rows:
        raise ValueError("Empty predictions")

    for steps in groups.values():
        steps.sort()

        if tuple(d for d, _ in steps) != STEPS:
            raise ValueError("Missing or duplicate deposit step")

        if any(
            a[1] < b[1]
            for a, b in zip(
                steps[:-1],
                steps[1:],
                strict=True,
            )
        ):
            raise ValueError("Prediction increases with deposit")

    return rows


def load_release(
    conn: psycopg.Connection,
    folder: Path,
    graph_sha256: str,
) -> dict[str, object]:
    """검증에 성공한 실데이터 예측 발행본만 운영 DB에 반영한다."""
    if (folder / "predictions.csv").stat().st_size > MAX_BYTES:
        raise ValueError("Prediction file too large")

    manifest, files = read_snapshot(folder)

    if manifest["source"] != SOURCE or set(files) != {"predictions.csv", "evaluation.json"}:
        raise ValueError("Invalid rent model snapshot")

    collected = date.fromisoformat(manifest["collected"])
    base = date.fromisoformat(manifest["base_date"])

    report = json.loads(files["evaluation.json"])
    source = report["decision"]
    production = report.get("production")

    if not isinstance(production, dict) or production.get("graph_sha256") != graph_sha256:
        raise ValueError("Missing production metadata or graph mismatch")

    if report.get("verification") != {
        "same_seed_metrics": True,
        "monotonic_samples": 100,
    }:
        raise ValueError("Missing real-data acceptance checks")

    if report["periods"]["test_end"] != base.isoformat():
        raise ValueError("Evaluation period mismatch")

    rows = parse_rows(files["predictions.csv"], source)

    if manifest["row_count"] != len(rows):
        raise ValueError("Prediction count mismatch")

    groups = {(r[0], r[1]) for r in rows}

    if production.get("building_bands") != len(groups):
        raise ValueError("Building band count mismatch")

    manifest_sha = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()

    with conn.transaction():
        for lock in ("seoul-rent", "building", SOURCE):
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))",
                (lock,),
            )

        conn.execute("""
            LOCK TABLE rent_contract, rent_stats,
                       conversion_rate, adm_beop_map,
                       building, building_stats,
                       building_station_walk, building_score
            IN SHARE MODE
        """)

        if require_period(conn, collected)[1] != base:
            raise ValueError("Prediction base date mismatch")

        expected_inputs = production.get("input_fingerprints")

        if not isinstance(expected_inputs, dict):
            raise ValueError("Missing model input fingerprints")

        actual = input_fingerprints(conn)

        if actual != expected_inputs:
            different = sorted(
                name
                for name in actual.keys() | expected_inputs.keys()
                if actual.get(name) != expected_inputs.get(name)
            )
            raise ValueError(f"Rent model input fingerprint mismatch: {different}")

        expected = set(
            conn.execute("""
                SELECT building_key, area_band
                FROM building_stats
            """).fetchall()
        )

        if groups != expected:
            raise ValueError("Prediction grid does not match building statistics")

        previous = conn.execute("""
            SELECT collected, manifest_sha256
            FROM rent_model_release
            WHERE active
        """).fetchone()

        if previous and (
            collected < previous[0] or (collected == previous[0] and manifest_sha != previous[1])
        ):
            raise ValueError("Older or changed same-day prediction release")

        conn.execute("DELETE FROM rent_model_prediction")

        with (
            conn.cursor() as cur,
            cur.copy("""
            COPY rent_model_prediction (
                building_key,
                area_band,
                deposit_man,
                rent_pred_man,
                extrapolated
            ) FROM STDIN
        """) as copy,
        ):
            for row in rows:
                copy.write_row(row)

        stored = conn.execute("""
            SELECT building_key, area_band, deposit_man,
                   rent_pred_man, extrapolated
            FROM rent_model_prediction
        """).fetchall()

        if sorted(stored) != sorted(rows):
            raise ValueError("Stored predictions do not match release")

        conn.execute(
            """
            INSERT INTO rent_model_release (
                active,
                collected,
                base_date,
                manifest_sha256,
                graph_sha256,
                source,
                row_count
            )
            VALUES (true, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (active) DO UPDATE SET
                collected = EXCLUDED.collected,
                base_date = EXCLUDED.base_date,
                manifest_sha256 = EXCLUDED.manifest_sha256,
                graph_sha256 = EXCLUDED.graph_sha256,
                source = EXCLUDED.source,
                row_count = EXCLUDED.row_count
            """,
            (
                collected,
                base,
                manifest_sha,
                graph_sha256,
                source,
                len(rows),
            ),
        )

    return {
        "status": "loaded",
        "source": source,
        "row_count": len(rows),
        "building_bands": len(groups),
        "manifest_sha256": manifest_sha,
        "base_date": base.isoformat(),
        "graph_sha256": graph_sha256,
    }
