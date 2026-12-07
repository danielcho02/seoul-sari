"""S10a 방범시설 분포 대리지표 계산."""

from collections.abc import Iterable, Mapping, Sequence
from statistics import median

import psycopg
from psycopg.types.json import Jsonb

from sari.scores import percentile

KINDS = ("cctv", "bell")
SAFETY_RADIUS_M = 600
# 지리 좌표 계산의 부동소수점 경계 오차 보정(1μm).
DISTANCE_EPSILON_M = 1e-6
CCTV_MIN_MEDIAN_SHARE = 0.2
GU_COUNT = 25

SafetyCounts = Mapping[str, int | None]
SafetyReference = Mapping[str, Sequence[int]]


def insufficient_districts(
    counts: Mapping[str, Mapping[str, int]],
) -> dict[str, set[str]]:
    """종류별 자료 부족 자치구를 판정한다."""

    if len(counts) != GU_COUNT:
        raise ValueError("서울 25개 구의 집계가 필요하다")

    if any(row[kind] < 0 for row in counts.values() for kind in KINDS):
        raise ValueError("시설 수는 음수일 수 없다")

    cctv_median = median(row["cctv"] for row in counts.values())

    if cctv_median <= 0:
        raise ValueError("CCTV 구별 중앙값이 0이다. 신규 점수 발행을 보류한다")

    return {
        "cctv": {
            code
            for code, row in counts.items()
            if row["cctv"] < cctv_median * CCTV_MIN_MEDIAN_SHARE
        },
        "bell": {code for code, row in counts.items() if row["bell"] == 0},
    }


def sort_safety_reference(
    rows: Iterable[SafetyCounts],
) -> dict[str, list[int]]:
    """자료가 확인된 행정동의 종류별 기준 분포."""

    reference: dict[str, list[int]] = {kind: [] for kind in KINDS}

    for row in rows:
        for kind in KINDS:
            value = row[kind]

            if value is not None:
                reference[kind].append(value)

    return {kind: sorted(values) for kind, values in reference.items()}


def safety_score(
    counts: SafetyCounts,
    reference: SafetyReference,
) -> float | None:
    """확인된 시설 종류의 백분위 평균. 모두 모르면 None."""

    scores: list[float] = []

    for kind in KINDS:
        value = counts[kind]
        distribution = reference[kind]

        if value is not None and distribution:
            scores.append(percentile(value, distribution))

    if not scores:
        return None

    return sum(scores) / len(scores)


def safety_band(score: float | None) -> str | None:
    """표시용 방범시설 분포 구간."""

    if score is None:
        return None

    if score >= 67:
        return "high"

    if score >= 33:
        return "medium"

    return "low"


# ── DB 공간 조회 및 점수 계산 ──────────────────────

SafetyPoint = tuple[str, str, float, float]

_MEASURE_SAFETY = """
WITH points AS (
    SELECT point_id, gu_code,
           ST_SetSRID(ST_MakePoint(lon, lat), 4326) AS geom
    FROM unnest(
        %s::text[],
        %s::text[],
        %s::float8[],
        %s::float8[]
    ) AS p(point_id, gu_code, lon, lat)
)
SELECT p.point_id, p.gu_code,
       counts.cctv_count, counts.bell_count
FROM points p
CROSS JOIN LATERAL (
    SELECT
        count(*) FILTER (WHERE f.source = 'safety-cctv' AND f.kind = 'cctv') AS cctv_count,
        count(*) FILTER (WHERE f.source = 'safety-bell' AND f.kind = 'bell') AS bell_count
    FROM safety_facility f
    WHERE ST_DWithin(
        f.geom::geography,
        p.geom::geography,
        %s
    )
) counts
ORDER BY p.point_id
"""


def measure_safety_points(
    conn: psycopg.Connection,
    points: Sequence[SafetyPoint],
    missing: Mapping[str, set[str]],
) -> dict[str, dict[str, int | None]]:
    """임의 좌표의 600m 이내 방범시설 개소 수를 계산한다."""

    if not points:
        return {}

    rows = conn.execute(
        _MEASURE_SAFETY,
        (
            [p[0] for p in points],
            [p[1] for p in points],
            [p[2] for p in points],
            [p[3] for p in points],
            SAFETY_RADIUS_M + DISTANCE_EPSILON_M,
        ),
    ).fetchall()

    return {
        point_id: {
            "cctv": None if gu in missing["cctv"] else cctv,
            "bell": None if gu in missing["bell"] else bell,
        }
        for point_id, gu, cctv, bell in rows
    }


_UPSERT_DONG_SAFETY = """
INSERT INTO dong_safety_score (
    adm_cd10,
    safety_score,
    facility_counts,
    inputs_version
)
VALUES (%s, %s, %s, %s)
ON CONFLICT (adm_cd10) DO UPDATE SET
    safety_score = EXCLUDED.safety_score,
    facility_counts = EXCLUDED.facility_counts,
    inputs_version = EXCLUDED.inputs_version,
    computed_at = now()
"""


def compute_dong_safety_scores(
    conn: psycopg.Connection,
    district_counts: Mapping[str, Mapping[str, int]],
    inputs_version: str,
    *,
    expected_dongs: int = 427,
    review_missing: Mapping[str, set[str]] | None = None,
) -> dict[str, float | None]:
    """검증된 방범시설 자료로 행정동 안심 점수를 갱신한다."""

    if not inputs_version:
        raise ValueError("입력 버전이 비어 있다")

    missing = insufficient_districts(district_counts)

    if review_missing is not None:
        for kind, districts in review_missing.items():
            if kind not in KINDS:
                raise ValueError("알 수 없는 시설 종류")

            if not districts <= set(district_counts):
                raise ValueError("알 수 없는 자치구")

            missing[kind].update(districts)

    with conn.transaction():
        points = conn.execute(
            """
            SELECT adm_cd10, sgg_cd5,
                   ST_X(rep_point), ST_Y(rep_point)
            FROM adm_dong
            ORDER BY adm_cd10
            """
        ).fetchall()

        if len(points) != expected_dongs:
            raise ValueError("행정동 수가 기대값과 다르다")

        if {p[1] for p in points} != set(district_counts):
            raise ValueError("자치구 집계 범위가 다르다")

        counts = measure_safety_points(conn, points, missing)

        reference = sort_safety_reference(counts.values())

        scores = {code: safety_score(values, reference) for code, values in counts.items()}

        with conn.cursor() as cur:
            cur.executemany(
                _UPSERT_DONG_SAFETY,
                [
                    (
                        code,
                        scores[code],
                        Jsonb(values),
                        inputs_version,
                    )
                    for code, values in counts.items()
                ],
            )

        return scores
