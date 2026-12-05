"""S6a 로컬 건물 구축 결과의 스냅샷 내보내기 및 적재."""

import argparse
import csv
import hashlib
import io
import json
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, LiteralString, NamedTuple

import psycopg
from psycopg import sql

from sari.commute.build import commute_paths, file_sha256
from sari.data.buildings import TYPES, building_report
from sari.data.guard import plan_unit_replacements
from sari.data.snapshot import (
    read_snapshot,
    write_snapshot,
)
from sari.db.env import database_url

SOURCE = "building-v1"

# 삽입 순서: 부모 테이블 → 자식 테이블.
# 파일이나 외부 입력으로 테이블·열 이름을 결정하지 않는다.
TABLES: dict[str, tuple[str, ...]] = {
    "apt_complex": (
        "apt_cd",
        "name",
        "sgg_name",
        "emd_name",
        "address",
        "beop_cd10",
        "san",
        "main_no",
        "sub_no",
        "geom",
        "status",
    ),
    "building": (
        "building_key",
        "beop_cd10",
        "san",
        "main_no",
        "sub_no",
        "housing_type",
        "display_name",
        "adm_cd10",
        "adm_source",
        "geom",
        "match_method",
        "match_confidence",
        "match_miss",
    ),
    "building_dong": (
        "building_key",
        "adm_cd10",
    ),
    "building_stats": (
        "building_key",
        "area_band",
        "rent_p25",
        "rent_p50",
        "rent_p75",
        "deposit_p25",
        "deposit_p50",
        "deposit_p75",
        "n",
        "latest_contract",
        "build_year",
        "period_start",
        "period_end",
        "area_m2_p50",
    ),
    "building_station_walk": (
        "building_key",
        "rank",
        "station_id",
        "walk_min",
        "straight_km",
    ),
    "building_score": (
        "building_key",
        "amenity_score",
        "transit_score",
        "amenity_counts",
        "transit_inputs",
        "inputs_version",
        "computed_at",
        "graph_sha256",
    ),
}

ORDERS: dict[str, LiteralString] = {
    "apt_complex": 'apt_cd COLLATE "C"',
    "building": 'building_key COLLATE "C"',
    "building_dong": 'building_key COLLATE "C", adm_cd10 COLLATE "C"',
    "building_stats": 'building_key COLLATE "C", area_band COLLATE "C"',
    "building_station_walk": 'building_key COLLATE "C", rank',
    "building_score": 'building_key COLLATE "C"',
}

# 건물 구축 결과가 어떤 입력 DB에 의존하는지 확인한다.
# 실행 시각만 달라지는 computed_at은 입력 지문에서 제외한다.
INPUTS: dict[str, LiteralString] = {
    "rent_contract": """
        SELECT *
        FROM rent_contract
        WHERE contract_date BETWEEN
            (SELECT min(period_start) FROM rent_stats)
            AND
            (SELECT max(period_end) FROM rent_stats)
        ORDER BY natural_key COLLATE "C"
    """,
    "rent_stats": """
        SELECT adm_cd10, type_mask, area_band,
               rent_p25, rent_p50, rent_p75,
               deposit_p25, deposit_p50, deposit_p75,
               n, fallback, shared_beop, period_start, period_end
        FROM rent_stats
        ORDER BY adm_cd10 COLLATE "C",
                 type_mask, area_band COLLATE "C"
    """,
    "adm_dong": """
        SELECT *
        FROM adm_dong
        ORDER BY adm_cd10 COLLATE "C"
    """,
    "adm_beop_map": """
        SELECT *
        FROM adm_beop_map
        ORDER BY adm_cd10 COLLATE "C", beop_cd10 COLLATE "C"
    """,
    "amenity": """
        SELECT *
        FROM amenity
        ORDER BY source COLLATE "C", source_id COLLATE "C"
    """,
    "bus_stop": """
        SELECT *
        FROM bus_stop
        ORDER BY id COLLATE "C"
    """,
    "dong_score": """
        SELECT adm_cd10, amenity_score, transit_score,
               amenity_counts, transit_inputs, inputs_version
        FROM dong_score
        ORDER BY adm_cd10 COLLATE "C"
    """,
}


def _session_format(conn: psycopg.Connection) -> None:
    conn.execute("SET LOCAL DateStyle TO 'ISO, YMD'")
    conn.execute("SET LOCAL TimeZone TO 'UTC'")
    conn.execute("SET LOCAL extra_float_digits TO 3")


def _select(table: str) -> sql.Composed:
    return sql.SQL("SELECT {} FROM {} ORDER BY {}").format(
        sql.SQL(", ").join(map(sql.Identifier, TABLES[table])),
        sql.Identifier(table),
        sql.SQL(ORDERS[table]),
    )


def _copy_out(
    conn: psycopg.Connection,
    query: sql.Composable,
) -> bytes:
    statement = sql.SQL("COPY ({}) TO STDOUT WITH (FORMAT CSV, ENCODING 'UTF8')").format(query)

    with conn.cursor() as cur:
        with cur.copy(statement) as copy:
            return b"".join(bytes(chunk) for chunk in copy)


def _digest(
    conn: psycopg.Connection,
    query: sql.Composable,
) -> str:
    statement = sql.SQL("COPY ({}) TO STDOUT WITH (FORMAT CSV, ENCODING 'UTF8')").format(query)

    digest = hashlib.sha256()

    with conn.cursor() as cur:
        with cur.copy(statement) as copy:
            for chunk in copy:
                digest.update(chunk)

    return digest.hexdigest()


def input_fingerprints(
    conn: psycopg.Connection,
) -> dict[str, str]:
    return {name: _digest(conn, sql.SQL(query)) for name, query in INPUTS.items()}


DONG_SCORE_TOLERANCE = Fraction(1, 1_000_000)


class _JsonNumber(NamedTuple):
    # 허용 목록 밖에서는 숫자의 원문도 비교하고 JSON의 true/false와 구별한다.
    text: str


def _within_tolerance(
    left: Decimal | None,
    right: Decimal | None,
) -> bool:
    if left is None or right is None:
        return left is right

    # JSONB numeric은 Decimal 기본 연산 정밀도(28자리)보다 긴 소수도 저장한다.
    return (
        left.is_finite()
        and right.is_finite()
        and abs(Fraction(left) - Fraction(right)) <= DONG_SCORE_TOLERANCE
    )


def equivalent_dong_scores(
    reference: bytes,
    actual: bytes,
) -> bool:
    """공간 연산에서 발생하는 제한된 수치 오차만 허용한다."""
    left = list(csv.reader(io.StringIO(reference.decode("utf-8"))))
    right = list(csv.reader(io.StringIO(actual.decode("utf-8"))))

    if len(left) != len(right):
        return False

    for a, b in zip(left, right, strict=True):
        if len(a) != 6 or len(b) != 6:
            return False

        # 행정동, 생활편의 점수, 시설 개수, 입력 버전.
        if any(a[i] != b[i] for i in (0, 1, 3, 5)):
            return False

        # 교통 접근성 점수.
        if not _within_tolerance(
            Decimal(a[2]) if a[2] else None,
            Decimal(b[2]) if b[2] else None,
        ):
            return False

        # 교통 입력값 중 거리와 도보시간에만 오차를 허용한다.
        ta = json.loads(a[4], parse_float=_JsonNumber, parse_int=_JsonNumber)
        tb = json.loads(b[4], parse_float=_JsonNumber, parse_int=_JsonNumber)

        if not isinstance(ta, dict) or not isinstance(tb, dict):
            return False

        if ta.keys() != tb.keys():
            return False

        for key in ("nearest_station_m", "walk_min"):
            va = ta.pop(key, None)
            vb = tb.pop(key, None)

            if va is not None and not isinstance(va, _JsonNumber):
                return False

            if vb is not None and not isinstance(vb, _JsonNumber):
                return False

            if not _within_tolerance(
                Decimal(va.text) if va is not None else None,
                Decimal(vb.text) if vb is not None else None,
            ):
                return False

        if ta != tb:
            return False

    return True


def verify_input_fingerprints(
    expected: dict[str, str],
    actual: dict[str, str],
    *,
    reference: bytes | None = None,
    observed: bytes | None = None,
) -> str:
    """기본은 완전 일치이며, 검증된 동 점수에만 제한적 오차를 허용한다."""
    if actual == expected:
        return "exact"

    different = sorted(
        name for name in expected.keys() | actual.keys() if expected.get(name) != actual.get(name)
    )

    if different != ["dong_score"] or reference is None or observed is None:
        raise ValueError(f"건물 구축 입력 불일치: {different}")

    if hashlib.sha256(reference).hexdigest() != expected["dong_score"]:
        raise ValueError("동 점수 비교 원본 SHA-256 불일치")

    if hashlib.sha256(observed).hexdigest() != actual["dong_score"]:
        raise ValueError("실제 동 점수 SHA-256 불일치")

    if not equivalent_dong_scores(reference, observed):
        raise ValueError("동 점수 차이가 허용 범위를 초과한다")

    return "dong_score_tolerance"


def inspect_dong_scores(
    conn: psycopg.Connection,
) -> dict[str, Any]:
    """행정동 점수의 실제 내용과 공간 연산 환경을 읽기 전용으로 확인한다."""
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _session_format(conn)

        data = _copy_out(conn, sql.SQL(INPUTS["dong_score"]))

        version = conn.execute("SELECT PostGIS_Full_Version()").fetchone()

        if version is None:
            raise RuntimeError("PostGIS 버전 조회 실패")

        return {
            "status": "inspected",
            "sha256": hashlib.sha256(data).hexdigest(),
            "postgis": version[0],
            "csv": data.decode("utf-8"),
        }


def _copy_in(
    conn: psycopg.Connection,
    table: str,
    data: bytes,
) -> None:
    statement = sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT CSV, ENCODING 'UTF8')").format(
        sql.Identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, TABLES[table])),
    )

    with conn.cursor() as cur:
        with cur.copy(statement) as copy:
            copy.write(data)


def _counts(conn: psycopg.Connection) -> dict[str, int]:
    counts = {}

    for table in TABLES:
        row = conn.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
        ).fetchone()

        if row is None:
            raise RuntimeError(f"테이블 행 수 조회 실패: {table}")

        counts[table] = row[0]

    return counts


def _units(conn: psycopg.Connection) -> list[list[Any]]:
    return [
        list(row)
        for row in conn.execute(
            """
            SELECT source, unit, row_count, max_row_count,
                   checksum, snapshot
            FROM load_unit
            WHERE source IN ('seoul-apt', 'building')
            ORDER BY source COLLATE "C", unit COLLATE "C"
            """
        ).fetchall()
    ]


def _validate(
    conn: psycopg.Connection,
    graph_hash: str,
) -> tuple[str, str]:
    report = building_report(conn)

    if report.period is None:
        raise ValueError("건물 통계 기간이 없다")

    if report.apartments_stale is not False:
        raise ValueError("아파트 단지 스냅샷이 일치하지 않는다")

    if report.points_missing:
        raise ValueError("좌표가 있지만 역 도보·점수가 누락됐다")

    if any(report.candidates.get(t, 0) <= 0 for t in TYPES):
        raise ValueError("후보가 비어 있는 주거유형이 있다")

    period = conn.execute(
        """
        SELECT min(period_start), max(period_end),
               count(DISTINCT period_start),
               count(DISTINCT period_end)
        FROM rent_stats
        """
    ).fetchone()

    if period is None or period[:2] != report.period or period[2:] != (1, 1):
        raise ValueError("건물 통계 기간과 지역 시세 기간이 다르다")

    bad = conn.execute(
        """
        SELECT count(*)
        FROM building_stats
        WHERE period_start <> %s
           OR period_end <> %s
           OR n < 3
        """,
        report.period,
    ).fetchone()

    if bad is None or bad[0]:
        raise ValueError("건물별 통계 기간 또는 표본 수 오류")

    bad = conn.execute(
        """
        SELECT count(*)
        FROM building_score
        WHERE graph_sha256 <> %s
        """,
        (graph_hash,),
    ).fetchone()

    if bad is None or bad[0]:
        raise ValueError("건물 점수와 통근 그래프 버전 불일치")

    bad = conn.execute(
        """
        SELECT count(*)
        FROM building b
        WHERE NOT EXISTS (
            SELECT 1 FROM building_stats s
            WHERE s.building_key = b.building_key
        )
        OR NOT EXISTS (
            SELECT 1 FROM building_dong d
            WHERE d.building_key = b.building_key
        )
        """
    ).fetchone()

    if bad is None or bad[0]:
        raise ValueError("건물 통계 또는 후보 동 누락")

    start, end = report.period
    return start.isoformat(), end.isoformat()


def _check_units(
    conn: psycopg.Connection,
    units: list[list[Any]],
) -> None:
    counts = _counts(conn)
    expected = {
        ("seoul-apt", "all"): counts["apt_complex"],
    }

    expected.update(
        {
            ("building", housing_type): count
            for housing_type, count in conn.execute(
                """
            SELECT housing_type, count(*)
            FROM building
            GROUP BY housing_type
            """
            ).fetchall()
        }
    )

    actual = {(row[0], row[1]): row[2] for row in units}

    if len(units) != len(expected) or actual != expected:
        raise ValueError("건물·단지 적재 기록과 실제 행 수 불일치")


def export_release(
    conn: psycopg.Connection,
    root: Path,
    collected: date,
    graph_path: Path,
) -> Path:
    folder = root / "derived" / SOURCE / collected.isoformat()

    if folder.exists():
        raise FileExistsError(f"기존 발행 스냅샷을 덮어쓰지 않는다: {folder}")

    graph_hash = file_sha256(graph_path)

    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _session_format(conn)

        period = _validate(conn, graph_hash)
        units = _units(conn)
        _check_units(conn, units)
        counts = _counts(conn)

        metadata = {
            "schema_version": 1,
            "period": list(period),
            "graph_sha256": graph_hash,
            "inputs": input_fingerprints(conn),
            "counts": counts,
            "units": units,
        }

        files = {f"{table}.csv": _copy_out(conn, _select(table)) for table in TABLES}

        files["release.json"] = json.dumps(
            metadata,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        ).encode("utf-8")

    return write_snapshot(
        root,
        SOURCE,
        collected,
        files,
        source_url="local-s6a-building-release",
        base_date=period[1],
        row_count=counts["building"],
        area="derived",
    )


def load_release(
    conn: psycopg.Connection,
    folder: Path,
    graph_path: Path,
    *,
    dong_score_reference: bytes | None = None,
) -> dict[str, Any]:
    manifest, files = read_snapshot(folder)

    if manifest["source"] != SOURCE:
        raise ValueError("건물 스냅샷 출처 오류")

    expected_files = {
        "release.json",
        *(f"{table}.csv" for table in TABLES),
    }

    if set(files) != expected_files:
        raise ValueError("건물 스냅샷 파일 구성 오류")

    metadata = json.loads(files["release.json"])

    if metadata["schema_version"] != 1:
        raise ValueError("지원하지 않는 건물 스냅샷 버전")

    graph_hash = file_sha256(graph_path)

    if metadata["graph_sha256"] != graph_hash:
        raise ValueError("발행본과 배포 통근 그래프 불일치")

    units = metadata["units"]
    expected_units = {
        ("seoul-apt", "all"),
        *(("building", t) for t in TYPES),
    }

    if (
        len(units) != len(expected_units)
        or {(r[0], r[1]) for r in units} != expected_units
        or any(len(r) != 6 or r[2] <= 0 for r in units)
    ):
        raise ValueError("건물 스냅샷 적재 단위 오류")

    if manifest["row_count"] != metadata["counts"]["building"]:
        raise ValueError("manifest 건물 행 수 불일치")

    collected = date.fromisoformat(manifest["collected"])
    manifest_hash = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()

    with conn.transaction():
        _session_format(conn)

        # 기존 월세·단지·건물 적재기와 동일한 잠금 키.
        for source in ("seoul-rent", "seoul-apt", "building"):
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))",
                (source,),
            )

        # 입력 검사와 결과 적재 사이에 선행 데이터가 바뀌지 않게 한다.
        conn.execute(
            """
            LOCK TABLE adm_dong, adm_beop_map, rent_contract,
                       rent_stats, amenity, bus_stop, dong_score
            IN SHARE MODE
            """
        )

        current = conn.execute(
            """
            SELECT snapshot_collected, snapshot_sha256
            FROM load_unit
            WHERE source = %s AND unit = 'all'
            """,
            (SOURCE,),
        ).fetchone()

        if current is not None:
            old_date, old_hash = current

            if old_date is not None and old_date > collected:
                raise ValueError("오래된 건물 발행본으로 교체할 수 없다")

            if old_date == collected and old_hash != manifest_hash:
                raise ValueError("같은 날짜의 다른 발행본으로 교체할 수 없다")

        actual_inputs = input_fingerprints(conn)

        observed_dong_scores = None

        if dong_score_reference is not None and actual_inputs["dong_score"] != metadata[
            "inputs"
        ].get("dong_score"):
            observed_dong_scores = _copy_out(conn, sql.SQL(INPUTS["dong_score"]))

        input_verification = verify_input_fingerprints(
            metadata["inputs"],
            actual_inputs,
            reference=dong_score_reference,
            observed=observed_dong_scores,
        )

        previous = {
            (source, unit): count
            for source, unit, count in conn.execute(
                """
                SELECT source, unit,
                       greatest(row_count, max_row_count)
                FROM load_unit
                WHERE source IN ('seoul-apt', 'building')
                """
            ).fetchall()
        }

        before = {f"{source}:{unit}": count for (source, unit), count in previous.items()}
        incoming = {f"{r[0]}:{r[1]}": r[2] for r in units}

        plan = plan_unit_replacements(before, incoming)

        if plan.held:
            raise ValueError(f"건물·단지 급감 가드: {plan.held}")

        # 복원 DB에는 발행 표시가 없을 수 있어 실제 여섯 테이블을 비교한다.
        # 같은 데이터를 지우고 다시 쓰면 건물 통계를 참조하는 월세 예측도 삭제된다.
        conn.execute("""
            LOCK TABLE apt_complex, building, building_dong, building_stats,
                       building_station_walk, building_score IN SHARE ROW EXCLUSIVE MODE
        """)
        expected_hashes = {table: manifest["files"][f"{table}.csv"] for table in TABLES}
        hashes = {table: _digest(conn, _select(table)) for table in TABLES}
        if hashes != expected_hashes:
            conn.execute("DELETE FROM building")
            conn.execute("DELETE FROM apt_complex")

            for table in TABLES:
                _copy_in(conn, table, files[f"{table}.csv"])

            hashes = {table: _digest(conn, _select(table)) for table in TABLES}

        for row in units:
            conn.execute(
                """
                INSERT INTO load_unit (
                    source, unit, row_count, max_row_count,
                    checksum, snapshot
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (source, unit) DO UPDATE SET
                    row_count = EXCLUDED.row_count,
                    max_row_count = greatest(
                        load_unit.max_row_count,
                        load_unit.row_count,
                        EXCLUDED.max_row_count,
                        EXCLUDED.row_count
                    ),
                    checksum = EXCLUDED.checksum,
                    snapshot = EXCLUDED.snapshot,
                    loaded_at = now()
                """,
                row,
            )

        counts = _counts(conn)

        if counts != metadata["counts"]:
            raise ValueError("건물 발행본과 적재 행 수 불일치")

        _check_units(conn, units)

        period = _validate(conn, graph_hash)

        if list(period) != metadata["period"]:
            raise ValueError("건물 발행본 통계 기간 불일치")

        for table, digest in hashes.items():
            if digest != expected_hashes[table]:
                raise ValueError(f"실제 적재 체크섬 불일치: {table}")

        conn.execute(
            """
            INSERT INTO load_unit (
                source, unit, row_count, checksum, snapshot,
                snapshot_collected, snapshot_sha256
            )
            VALUES (%s, 'all', %s, %s, %s, %s, %s)
            ON CONFLICT (source, unit) DO UPDATE SET
                row_count = EXCLUDED.row_count,
                checksum = EXCLUDED.checksum,
                snapshot = EXCLUDED.snapshot,
                snapshot_collected = EXCLUDED.snapshot_collected,
                snapshot_sha256 = EXCLUDED.snapshot_sha256,
                loaded_at = now()
            """,
            (
                SOURCE,
                counts["building"],
                manifest_hash,
                f"derived/{SOURCE}/{collected.isoformat()}",
                collected,
                manifest_hash,
            ),
        )

    return {
        "status": "loaded",
        "period": list(period),
        "counts": counts,
        "sha256": hashes,
        "graph_sha256": graph_hash,
        "manifest_sha256": manifest_hash,
        "input_verification": input_verification,
        "dong_score_expected_sha256": metadata["inputs"]["dong_score"],
        "dong_score_actual_sha256": actual_inputs["dong_score"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--collected", type=date.fromisoformat, required=True)
    parser.add_argument("--graph", type=Path, default=commute_paths()[0])

    args = parser.parse_args()

    with psycopg.connect(database_url()) as conn:
        folder = export_release(
            conn,
            args.root,
            args.collected,
            args.graph,
        )

    print(folder)


if __name__ == "__main__":
    main()
