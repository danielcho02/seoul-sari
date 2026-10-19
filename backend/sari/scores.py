"""생활편의·교통 접근성 점수(0~100)와 행정동 대표점 점검 (S3, docs/plan.md 5장).

공간 계산(반경 안 개수, 최근접 역 거리)은 SQL(ST_DWithin, geography 미터)에서 하고,
백분위·가중합은 아래 순수 함수로 한다. 행정동 대표점과 임의 좌표(S6a 건물)가 같은
measure_points를 거치므로 같은 위치면 같은 점수가 나온다.

역 좌표는 S2가 station 테이블로 가진다. 여기서는 StationPoint 목록을 인자로 받아
트랜잭션 안 임시 테이블(s3_station)에만 둔다.
"""

import json
import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import psycopg

from sari.data.amenity import BUS_FILE_SOURCE, CATEGORIES, SBIZ_SOURCE

logger = logging.getLogger(__name__)

AMENITY_RADIUS_M = 600  # 도보 약 10분(우회계수 1.3 가정)
STATION_RADIUS_M = 800
BUS_RADIUS_M = 300
# 도보 분 = 직선거리 × 우회계수 / 속도. S2 파라미터 기본값(4.5km/h, 1.3)과 같게 둔다.
WALK_M_PER_MIN = 4500 / 60
DETOUR = 1.3

# 교통 접근성 = 100 × Σ 가중치 × 성분(0~1). 성분은 상한에서 1로 자른다.
WALK_FULL_MIN = 5.0  # 역까지 5분 이하면 만점
WALK_ZERO_MIN = 20.0  # 20분 이상이면 0점(대표점 점검 기준 2km ≈ 35분보다 넉넉히 짧다)
STATIONS_CAP = 3
LINES_CAP = 4
BUS_CAP = 6
WEIGHTS = {"walk": 0.40, "stations": 0.15, "lines": 0.20, "bus": 0.25}

REP_NO_STORE = "no_store_600m"
REP_FAR_STATION = "station_over_2km"
REP_FAR_STATION_M = 2000


@dataclass(frozen=True)
class StationPoint:
    """역-노선 한 행. 환승역은 노선마다 한 행이고 station_key가 같다(S2가 묶음)."""

    station_key: str
    line: str
    lon: float
    lat: float


@dataclass(frozen=True)
class TransitInputs:
    nearest_station_m: float | None  # 역 입력이 없으면 None
    stations_800: int
    lines_800: int
    bus_300: int


@dataclass(frozen=True)
class Measurement:
    counts: dict[str, int]  # 카테고리 → 600m 안 시설 수(0은 빠질 수 있다)
    transit: TransitInputs


@dataclass(frozen=True)
class PointScore:
    amenity_score: float
    transit_score: float
    counts: dict[str, int]
    transit: TransitInputs


@dataclass(frozen=True)
class DongScoreReport:
    dongs: int
    zero_by_category: dict[str, list[str]]  # 카테고리 → 600m 안 시설이 0인 행정동
    inactive_categories: list[str]  # 서울 전체가 0이라 평균에서 뺀 카테고리
    inputs_version: str


@dataclass(frozen=True)
class RepPointIssue:
    adm_cd10: str
    stores_600: int
    nearest_station_m: float | None
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RepPointProposal:
    adm_cd10: str
    lon: float
    lat: float
    stores_inside: int
    method: str  # store_median | store_nearest_median → adm_dong.rep_point_source


# ── 순수 함수 ──────────────────────────────────────────────


def percentile(value: int, reference: Sequence[int]) -> float:
    """기준 분포에서 value 이하 비율 × 100. 동률은 모두 같은 (가장 높은) 순위를 받는다.

    0건은 기준 분포와 상관없이 0점이다(시설이 없으면 편의도 없다).
    """
    if value <= 0 or not reference:
        return 0.0
    return 100.0 * sum(r <= value for r in reference) / len(reference)


def amenity_score(counts: Mapping[str, int], reference: Mapping[str, Sequence[int]]) -> float:
    """카테고리별 백분위의 평균. 서울 전체가 0인 카테고리는 정보가 없으므로 평균에서 뺀다."""
    active = [c for c in CATEGORIES if any(reference.get(c, ()))]
    if not active:
        return 0.0
    return sum(percentile(counts.get(c, 0), reference[c]) for c in active) / len(active)


def walk_minutes(meters: float) -> float:
    return meters * DETOUR / WALK_M_PER_MIN


def _clamp01(x: float) -> float:
    return min(1.0, max(0.0, x))


def transit_score(t: TransitInputs) -> float:
    walk = 0.0
    if t.nearest_station_m is not None:
        span = WALK_ZERO_MIN - WALK_FULL_MIN
        walk = _clamp01((WALK_ZERO_MIN - walk_minutes(t.nearest_station_m)) / span)
    parts = {
        "walk": walk,
        "stations": _clamp01(t.stations_800 / STATIONS_CAP),
        "lines": _clamp01(t.lines_800 / LINES_CAP),
        "bus": _clamp01(t.bus_300 / BUS_CAP),
    }
    return 100.0 * sum(WEIGHTS[k] * v for k, v in parts.items())


# ── SQL 측정 ───────────────────────────────────────────────

_MEASURE = """
SELECT t.key,
  coalesce((SELECT jsonb_object_agg(c.category, c.n) FROM (
      SELECT a.category, count(*) AS n FROM amenity a
      WHERE ST_DWithin(a.geom::geography, t.geog, %(amenity_m)s) GROUP BY a.category) c),
    '{}'::jsonb),
  (SELECT min(ST_Distance(s.geom::geography, t.geog)) FROM s3_station s),
  (SELECT count(DISTINCT s.station_key) FROM s3_station s
    WHERE ST_DWithin(s.geom::geography, t.geog, %(station_m)s)),
  (SELECT count(DISTINCT s.line) FROM s3_station s
    WHERE ST_DWithin(s.geom::geography, t.geog, %(station_m)s)),
  (SELECT count(*) FROM bus_stop b WHERE ST_DWithin(b.geom::geography, t.geog, %(bus_m)s))
FROM (SELECT key, geom::geography AS geog FROM s3_target) t
"""


def _check_coords(pairs: Iterable[tuple[float, float]]) -> None:
    for lon, lat in pairs:
        if not (math.isfinite(lon) and math.isfinite(lat)):
            raise ValueError(f"좌표가 유한한 수가 아니다: ({lon}, {lat})")


def measure_points(
    conn: psycopg.Connection,
    points: Sequence[tuple[str, float, float]],
    stations: Sequence[StationPoint],
) -> dict[str, Measurement]:
    """points: (키, 경도, 위도). 키마다 600m 시설 수와 교통 입력값을 돌려준다."""
    _check_coords((x, y) for _, x, y in points)
    _check_coords((s.lon, s.lat) for s in stations)
    with conn.transaction():
        conn.execute("DROP TABLE IF EXISTS pg_temp.s3_target, pg_temp.s3_station")
        conn.execute(
            "CREATE TEMP TABLE s3_target (key text PRIMARY KEY, geom geometry(Point, 4326))"
            " ON COMMIT DROP"
        )
        conn.execute(
            "CREATE TEMP TABLE s3_station (station_key text, line text,"
            " geom geometry(Point, 4326)) ON COMMIT DROP"
        )
        conn.execute(
            "INSERT INTO s3_target SELECT k, ST_SetSRID(ST_MakePoint(x, y), 4326)"
            " FROM unnest(%s::text[], %s::float8[], %s::float8[]) AS u(k, x, y)",
            [[p[0] for p in points], [p[1] for p in points], [p[2] for p in points]],
        )
        conn.execute(
            "INSERT INTO s3_station SELECT k, l, ST_SetSRID(ST_MakePoint(x, y), 4326)"
            " FROM unnest(%s::text[], %s::text[], %s::float8[], %s::float8[]) AS u(k, l, x, y)",
            [
                [s.station_key for s in stations],
                [s.line for s in stations],
                [s.lon for s in stations],
                [s.lat for s in stations],
            ],
        )
        rows = conn.execute(
            _MEASURE,
            {"amenity_m": AMENITY_RADIUS_M, "station_m": STATION_RADIUS_M, "bus_m": BUS_RADIUS_M},
        ).fetchall()
    return {
        key: Measurement(dict(counts), TransitInputs(nearest, n_st, n_line, n_bus))
        for key, counts, nearest, n_st, n_line, n_bus in rows
    }


def _transit_json(t: TransitInputs) -> dict:
    walk = None if t.nearest_station_m is None else walk_minutes(t.nearest_station_m)
    return {
        "nearest_station_m": t.nearest_station_m,
        "walk_min": walk,
        "stations_800": t.stations_800,
        "lines_800": t.lines_800,
        "bus_300": t.bus_300,
    }


def _dong_rep_points(conn: psycopg.Connection) -> list[tuple[str, float, float]]:
    return conn.execute(
        "SELECT adm_cd10, ST_X(rep_point), ST_Y(rep_point) FROM adm_dong ORDER BY adm_cd10"
    ).fetchall()


def compute_dong_scores(
    conn: psycopg.Connection, stations: Sequence[StationPoint], station_version: str
) -> DongScoreReport:
    """모든 행정동 대표점의 두 점수를 계산해 dong_score를 통째로 바꾼다."""
    points = _dong_rep_points(conn)
    measured = measure_points(conn, points, stations)
    reference = {c: [m.counts.get(c, 0) for m in measured.values()] for c in CATEGORIES}
    snapshots = conn.execute(
        "SELECT source, string_agg(DISTINCT snapshot, ',') FROM load_unit"
        " WHERE source = ANY(%s) GROUP BY source ORDER BY source",
        ([SBIZ_SOURCE, BUS_FILE_SOURCE],),
    ).fetchall()
    version = ";".join([f"stations={station_version}"] + [f"{s}={v}" for s, v in snapshots])

    with conn.transaction():
        conn.execute("DELETE FROM dong_score")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO dong_score (adm_cd10, amenity_score, transit_score, amenity_counts,"
                " transit_inputs, inputs_version) VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (
                        key,
                        amenity_score(m.counts, reference),
                        transit_score(m.transit),
                        json.dumps({c: m.counts.get(c, 0) for c in CATEGORIES}),
                        json.dumps(_transit_json(m.transit)),
                        version,
                    )
                    for key, m in measured.items()
                ],
            )
    report = DongScoreReport(
        dongs=len(measured),
        zero_by_category={
            c: sorted(k for k, m in measured.items() if not m.counts.get(c)) for c in CATEGORIES
        },
        inactive_categories=[c for c in CATEGORIES if not any(reference[c])],
        inputs_version=version,
    )
    logger.info("dong_score: %d dongs, inactive=%s", report.dongs, report.inactive_categories)
    return report


def score_points(
    conn: psycopg.Connection,
    points: Sequence[tuple[str, float, float]],
    stations: Sequence[StationPoint],
) -> dict[str, PointScore]:
    """임의 좌표(건물 등)의 점수. 생활편의 백분위는 dong_score의 행정동 분포를 기준으로 한다."""
    stored = conn.execute("SELECT amenity_counts FROM dong_score").fetchall()
    if not stored:
        raise ValueError("dong_score가 비어 있다. compute_dong_scores를 먼저 실행한다")
    reference = {c: [row[0].get(c, 0) for row in stored] for c in CATEGORIES}
    return {
        key: PointScore(
            amenity_score(m.counts, reference), transit_score(m.transit), m.counts, m.transit
        )
        for key, m in measure_points(conn, points, stations).items()
    }


# ── 대표점 점검 ────────────────────────────────────────────


def find_rep_point_issues(
    conn: psycopg.Connection, stations: Sequence[StationPoint]
) -> list[RepPointIssue]:
    """600m 안 시설(amenity)이 0개이거나 가장 가까운 역이 2km 넘는 대표점."""
    issues = []
    for key, m in sorted(measure_points(conn, _dong_rep_points(conn), stations).items()):
        stores = sum(m.counts.values())
        nearest = m.transit.nearest_station_m
        reasons = tuple(
            reason
            for reason, hit in (
                (REP_NO_STORE, stores == 0),
                (REP_FAR_STATION, nearest is not None and nearest > REP_FAR_STATION_M),
            )
            if hit
        )
        if reasons:
            issues.append(RepPointIssue(key, stores, nearest, reasons))
    return issues


_PROPOSE = """
WITH m AS (
  SELECT d.adm_cd10, count(*) AS n,
    ST_SetSRID(ST_MakePoint(
      percentile_cont(0.5) WITHIN GROUP (ORDER BY ST_X(a.geom)),
      percentile_cont(0.5) WITHIN GROUP (ORDER BY ST_Y(a.geom))), 4326) AS med
  FROM adm_dong d JOIN amenity a ON ST_Intersects(d.geom, a.geom)
  WHERE d.adm_cd10 = ANY(%s)
  GROUP BY d.adm_cd10
), p AS (
  -- 오목한 동은 중앙점이 폴리곤 밖일 수 있다. 그때는 중앙점에 가장 가까운 동 안 상가로 옮긴다.
  SELECT m.adm_cd10, m.n, ST_Intersects(d.geom, m.med) AS inside,
    CASE WHEN ST_Intersects(d.geom, m.med) THEN m.med ELSE (
      SELECT a.geom FROM amenity a WHERE ST_Intersects(d.geom, a.geom)
      ORDER BY a.geom <-> m.med LIMIT 1) END AS pt
  FROM m JOIN adm_dong d USING (adm_cd10)
)
SELECT adm_cd10, ST_X(pt), ST_Y(pt), n, inside FROM p ORDER BY adm_cd10
"""


def propose_rep_points(conn: psycopg.Connection, adm_cds: Sequence[str]) -> list[RepPointProposal]:
    """동 폴리곤 안 상가 좌표의 중앙점(경도·위도 각각 중앙값)을 제안한다. DB는 바꾸지 않는다.

    폴리곤 안에 상가가 없는 동은 제안하지 않는다(보고서에 사유와 함께 남긴다).
    """
    rows = conn.execute(_PROPOSE, (list(adm_cds),)).fetchall()
    return [
        RepPointProposal(code, x, y, n, "store_median" if inside else "store_nearest_median")
        for code, x, y, n, inside in rows
    ]


def apply_rep_point(conn: psycopg.Connection, proposal: RepPointProposal) -> None:
    """제안을 적용한다. 옮긴 동은 S2 dong_station_walk를 다시 계산해야 한다."""
    with conn.transaction():
        updated = conn.execute(
            "UPDATE adm_dong SET rep_point = p, rep_point_source = %s"
            " FROM (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326) AS p) s"
            " WHERE adm_cd10 = %s AND ST_Intersects(geom, p)",
            (proposal.method, proposal.lon, proposal.lat, proposal.adm_cd10),
        ).rowcount
        if updated != 1:
            raise ValueError(f"{proposal.adm_cd10}: 제안 좌표가 행정동 경계 밖이거나 동이 없다")
    logger.info("rep_point moved: %s", proposal)
