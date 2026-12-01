"""생활편의·교통 접근성 점수(0~100)와 행정동 대표점 점검 (S3, docs/plan.md 5장).

공간 계산(반경 안 개수, 최근접 역 거리)은 SQL(ST_DWithin, geography 미터)에서 하고,
백분위·가중합은 아래 순수 함수로 한다. 행정동 대표점과 임의 좌표(S6a 건물)가 같은
measure_points를 거치므로 같은 위치면 같은 점수가 나온다.

역 좌표는 S2가 station 테이블로 가진다. 여기서는 StationPoint 목록을 인자로 받아
쿼리 안 unnest CTE로만 쓴다(임시 테이블이 없어 읽기 전용 트랜잭션에서도 돈다).

0과 None을 가른다. 0은 "주변에 없음", None(DB NULL)은 "자료가 없어 모름"이다.
"""

import json
import logging
import math
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import NewType

import psycopg

from sari.commute.params import DETOUR_FACTOR, WALK_SPEED_KMH
from sari.data.adm_dong import EXPECTED_DONGS
from sari.data.amenity import (
    BUS_FILE_SOURCE,
    CATEGORIES,
    HIRA_HOSPITAL_SOURCE,
    HIRA_PHARMACY_SOURCE,
    SBIZ_SOURCE,
)
from sari.db.rows import fetch_one

logger = logging.getLogger(__name__)

AMENITY_RADIUS_M = 600  # 도보 약 10분(우회계수 1.3 가정)
STATION_RADIUS_M = 800
BUS_RADIUS_M = 300
# 도보 분 = 직선거리 × 우회계수 / 속도. 통근 계산(S2)과 같은 파라미터를 쓴다.
WALK_M_PER_MIN = WALK_SPEED_KMH * 1000 / 60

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

# 임의 좌표 점수는 배치 작업이다(S6a가 건물 점수를 미리 계산해 저장한다). 한 번에 이만큼씩
# 나눠 부른다. 문장 하나가 짧게 끝나야 Lambda·statement_timeout 안에 든다.
MAX_POINTS_PER_CALL = 5000

# 카테고리 → 행정동 개수 분포(오름차순). sort_reference로만 만든다.
SortedReference = NewType("SortedReference", dict[str, list[int]])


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
    amenity_score: float | None  # None: 기준 분포에 자료가 있는 카테고리가 없음
    transit_score: float | None  # None: 역 입력이 없음
    counts: dict[str, int]
    transit: TransitInputs


@dataclass(frozen=True)
class DongScoreReport:
    dongs: int
    zero_by_category: dict[str, list[str]]  # 자료가 있는 카테고리 → 600m 안 시설이 0인 행정동
    # 서울 전체가 0이라 평균에서 뺀 카테고리(inputs_version에도 남김)
    inactive_categories: list[str]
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
    method: str  # store_median | store_densest → adm_dong.rep_point_source


# ── 순수 함수 ──────────────────────────────────────────────


def sort_reference(reference: Mapping[str, Iterable[int]]) -> SortedReference:
    """카테고리별 기준 분포를 한 번만 정렬한다. 점마다 427개를 훑지 않고 이분 탐색한다."""
    return SortedReference({c: sorted(reference.get(c, ())) for c in CATEGORIES})


def percentile(value: int, sorted_reference: Sequence[int]) -> float:
    """오름차순 기준 분포에서 value 이하 비율 × 100(= 100 × #{r ≤ value} / n).

    동률은 모두 같은 (가장 높은) 순위를 받는다. 0건은 기준 분포와 상관없이 0점이다
    (시설이 없으면 편의도 없다).
    """
    if value <= 0 or not sorted_reference:
        return 0.0
    return 100.0 * bisect_right(sorted_reference, value) / len(sorted_reference)


def _active(reference: SortedReference) -> list[str]:
    """기준 분포에 시설이 하나라도 있는 카테고리. 나머지는 자료가 없어 모르는 카테고리다."""
    # 개수는 0 이상이고 오름차순이라 마지막 값만 보면 된다.
    return [c for c in CATEGORIES if (values := reference.get(c)) and values[-1] > 0]


def amenity_score(counts: Mapping[str, int], reference: SortedReference) -> float | None:
    """카테고리별 백분위의 평균. 서울 전체가 0인 카테고리는 정보가 없으므로 평균에서 뺀다.

    남는 카테고리가 없으면 0점이 아니라 None(모름)이다. reference는 sort_reference로 만든다.
    """
    active = _active(reference)
    if not active:
        return None
    return sum(percentile(counts.get(c, 0), reference[c]) for c in active) / len(active)


def walk_minutes(meters: float) -> float:
    return meters * DETOUR_FACTOR / WALK_M_PER_MIN


def _clamp01(x: float) -> float:
    return min(1.0, max(0.0, x))


def transit_score(t: TransitInputs) -> float | None:
    """역 입력이 없으면(최근접 역 거리 None) 0점이 아니라 None(모름)이다."""
    if t.nearest_station_m is None:
        return None
    span = WALK_ZERO_MIN - WALK_FULL_MIN
    parts = {
        "walk": _clamp01((WALK_ZERO_MIN - walk_minutes(t.nearest_station_m)) / span),
        "stations": _clamp01(t.stations_800 / STATIONS_CAP),
        "lines": _clamp01(t.lines_800 / LINES_CAP),
        "bus": _clamp01(t.bus_300 / BUS_CAP),
    }
    return 100.0 * sum(WEIGHTS[k] * v for k, v in parts.items())


# ── SQL 측정 ───────────────────────────────────────────────

# 임시 테이블 없이 unnest CTE만 쓴다. 읽기 전용 트랜잭션(sari_api, S6b)에서도 돈다.
# 역은 인자로 받은 수백 개라 인덱스가 없다. EPSG:5186(중부원점, 미터) 평면 거리로 다룬다.
# 서울은 중앙자오선 127° 근처라 측지 거리와의 차이가 0.01% 안이다.
# 점마다 역 전체를 훑지 않도록 평면을 한 변 STATION_GRID_M인 칸으로 나눠, 점이 속한 칸과
# 둘레 8칸의 역만 후보로 해시 조인한다(임시 테이블·인덱스 없이 한 문장, 읽기 전용).
# - 반경 800m 안의 역은 모두 후보다(칸 한 변 ≥ 반경).
# - 후보 중 최근접 역이 한 변 안이면 그 역이 전체 최근접이다. 아니면(역이 먼 점, 서울 외곽
#   약 1%) 그 점만 전체를 평면 KNN(<->)으로 훑는다. 고른 역 하나만 회전타원체 거리를 잰다.
STATION_GRID_M = 2 * STATION_RADIUS_M

_MEASURE = """
WITH preferred AS MATERIALIZED (
  SELECT source, unit FROM load_unit
  WHERE citywide_verified AND row_count > 0 AND source IN ('hira-hospital', 'hira-pharmacy')
), t AS MATERIALIZED (
  SELECT k AS key, p AS geom, p::geography AS geog, g,
         floor(ST_X(g) / %(cell)s)::int AS cx, floor(ST_Y(g) / %(cell)s)::int AS cy
  FROM unnest(%(keys)s::text[], %(xs)s::float8[], %(ys)s::float8[]) AS u(k, x, y)
  CROSS JOIN LATERAL (SELECT ST_SetSRID(ST_MakePoint(x, y), 4326) AS p) a
  CROSS JOIN LATERAL (SELECT ST_Transform(p, 5186) AS g) b
), s AS MATERIALIZED (
  SELECT k AS station_key, l AS line, p AS geom, g,
         floor(ST_X(g) / %(cell)s)::int AS cx, floor(ST_Y(g) / %(cell)s)::int AS cy
  FROM unnest(%(st_keys)s::text[], %(st_lines)s::text[], %(st_xs)s::float8[],
              %(st_ys)s::float8[]) AS u(k, l, x, y)
  CROSS JOIN LATERAL (SELECT ST_SetSRID(ST_MakePoint(x, y), 4326) AS p) a
  CROSS JOIN LATERAL (SELECT ST_Transform(p, 5186) AS g) b
), near AS (
  SELECT t.key, s.station_key, s.line, s.geom, ST_Distance(s.g, t.g) AS d
  FROM t
  CROSS JOIN (VALUES (-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 0), (0, 1), (1, -1), (1, 0),
                     (1, 1)) AS o(dx, dy)
  JOIN s ON s.cx = t.cx + o.dx AND s.cy = t.cy + o.dy
), agg AS (
  SELECT key, count(DISTINCT station_key) FILTER (WHERE d <= %(station_m)s) AS n_st,
         count(DISTINCT line) FILTER (WHERE d <= %(station_m)s) AS n_line
  FROM near GROUP BY key
), best AS (
  SELECT DISTINCT ON (key) key, geom, d FROM near ORDER BY key, d
)
SELECT t.key,
  coalesce((SELECT jsonb_object_agg(c.category, c.n) FROM (
      SELECT a.category, count(*) AS n FROM amenity a
      WHERE ST_DWithin(a.geom::geography, t.geog, %(amenity_m)s)
        AND (
          a.source NOT IN ('hira-hospital', 'hira-pharmacy')
          OR EXISTS (SELECT 1 FROM preferred p WHERE p.source = a.source AND p.unit = a.category)
        )
        AND NOT (
          a.source = 'sbiz_store'
          AND EXISTS (SELECT 1 FROM preferred p WHERE p.unit = a.category)
        )
      GROUP BY a.category) c),
    '{}'::jsonb),
  CASE WHEN best.d <= %(cell)s THEN ST_Distance(best.geom::geography, t.geog)
       ELSE (SELECT ST_Distance(n.geom::geography, t.geog) FROM (
               SELECT s.geom FROM s ORDER BY s.g <-> t.g LIMIT 1) n) END,
  coalesce(agg.n_st, 0),
  coalesce(agg.n_line, 0),
  (SELECT count(*) FROM bus_stop b WHERE ST_DWithin(b.geom::geography, t.geog, %(bus_m)s))
FROM t LEFT JOIN agg USING (key) LEFT JOIN best USING (key)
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
    if len({p[0] for p in points}) != len(points):
        raise ValueError("points의 키가 겹친다")
    rows = conn.execute(
        _MEASURE,
        {
            "keys": [p[0] for p in points],
            "xs": [p[1] for p in points],
            "ys": [p[2] for p in points],
            "st_keys": [s.station_key for s in stations],
            "st_lines": [s.line for s in stations],
            "st_xs": [s.lon for s in stations],
            "st_ys": [s.lat for s in stations],
            "amenity_m": AMENITY_RADIUS_M,
            "station_m": STATION_RADIUS_M,
            "bus_m": BUS_RADIUS_M,
            "cell": STATION_GRID_M,
        },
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


def _check_inputs(
    conn: psycopg.Connection, stations: Sequence[StationPoint], expected_dongs: int
) -> None:
    """입력이 모자라면 dong_score를 지우기 전에 멈춘다(빈 결과를 성공처럼 커밋하지 않는다)."""
    row = conn.execute(
        "SELECT (SELECT count(*) FROM adm_dong), EXISTS ("
        " SELECT 1 FROM amenity a WHERE a.source NOT IN ('hira-hospital', 'hira-pharmacy')"
        " OR EXISTS (SELECT 1 FROM load_unit u WHERE u.source = a.source"
        " AND u.unit = a.category AND u.citywide_verified AND u.row_count > 0)),"
        " EXISTS (SELECT 1 FROM bus_stop)"
    ).fetchone()
    if row is None:
        raise RuntimeError("입력 확인 쿼리가 행을 돌려주지 않았다")
    dongs, has_amenity, has_bus = row
    if dongs != expected_dongs:
        raise ValueError(f"adm_dong 행정동 수 {dongs}가 기대값 {expected_dongs}와 다르다")
    if not stations:
        raise ValueError("역 좌표(stations)가 비어 있다. S2 역 데이터를 넘긴다")
    if not has_amenity:
        raise ValueError("amenity가 비어 있다. 편의시설을 먼저 적재한다")
    if not has_bus:
        raise ValueError("bus_stop이 비어 있다. 버스정류소를 먼저 적재한다")


def compute_dong_scores(
    conn: psycopg.Connection,
    stations: Sequence[StationPoint],
    station_version: str,
    *,
    expected_dongs: int = EXPECTED_DONGS,
) -> DongScoreReport:
    """모든 행정동 대표점의 두 점수를 계산해 dong_score를 통째로 바꾼다.

    서울 전체에 자료가 없는 카테고리(inactive)는 개수를 null로 두고 inputs_version에 남긴다.
    자료가 있는 카테고리가 하나도 없으면 amenity_score는 NULL이다.

    입력 SELECT보다 먼저 트랜잭션을 연다(적재기와 같은 규칙). 열린 트랜잭션 없이 부르면 교체가
    커밋되고, 호출자 트랜잭션 안이면 SAVEPOINT라 커밋은 호출자 몫이다.
    """
    with conn.transaction():
        _check_inputs(conn, stations, expected_dongs)
        points = _dong_rep_points(conn)
        measured = measure_points(conn, points, stations)
        reference = sort_reference(
            {c: [m.counts.get(c, 0) for m in measured.values()] for c in CATEGORIES}
        )
        active = _active(reference)
        inactive = [c for c in CATEGORIES if c not in active]
        snapshots = conn.execute(
            "SELECT source, string_agg(DISTINCT snapshot, ',') FROM load_unit"
            " WHERE source = ANY(%s)"
            " AND (source NOT IN ('hira-hospital', 'hira-pharmacy') OR citywide_verified)"
            " GROUP BY source ORDER BY source",
            (
                [
                    SBIZ_SOURCE,
                    BUS_FILE_SOURCE,
                    HIRA_HOSPITAL_SOURCE,
                    HIRA_PHARMACY_SOURCE,
                ],
            ),
        ).fetchall()
        version = ";".join(
            [f"stations={station_version}"]
            + [f"{s}={v}" for s, v in snapshots]
            + [f"inactive={','.join(inactive)}"]
        )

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
                        json.dumps(
                            {c: m.counts.get(c, 0) if c in active else None for c in CATEGORIES}
                        ),
                        json.dumps(_transit_json(m.transit)),
                        version,
                    )
                    for key, m in measured.items()
                ],
            )
    report = DongScoreReport(
        dongs=len(measured),
        zero_by_category={
            c: sorted(k for k, m in measured.items() if not m.counts.get(c)) for c in active
        },
        inactive_categories=inactive,
        inputs_version=version,
    )
    logger.info("dong_score: %d dongs, inactive=%s", report.dongs, report.inactive_categories)
    return report


def score_points(
    conn: psycopg.Connection,
    points: Sequence[tuple[str, float, float]],
    stations: Sequence[StationPoint],
) -> dict[str, PointScore]:
    """임의 좌표(건물 등)의 점수. 생활편의 백분위는 dong_score의 행정동 분포를 기준으로 한다.

    배치 작업이다. S6a가 건물 점수를 미리 계산해 저장하고, S6b API는 요청마다 부르지 않고
    저장된 점수를 읽는다. 한 번에 MAX_POINTS_PER_CALL개까지 나눠서 부른다.
    """
    if len(points) > MAX_POINTS_PER_CALL:
        raise ValueError(
            f"점 {len(points)}개를 한 번에 낼 수 없다. {MAX_POINTS_PER_CALL}개씩 나눠서 부른다"
        )
    stored = conn.execute("SELECT amenity_counts FROM dong_score").fetchall()
    dongs = fetch_one(conn, "SELECT count(*) FROM adm_dong")[0]
    # 대표점을 옮긴 동은 행이 지워진다. 빠진 동이 있으면 백분위 기준이 치우친다.
    if not stored or len(stored) != dongs:
        raise ValueError(
            f"dong_score {len(stored)}행이 adm_dong {dongs}개 동과 다르다."
            " compute_dong_scores를 다시 실행한다"
        )
    # 자료가 없던 카테고리는 null로 저장돼 있다. 0으로 읽으면 기준 분포가 모두 0이라 빠진다.
    reference = sort_reference({c: [row[0].get(c) or 0 for row in stored] for c in CATEGORIES})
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
    if not stations:
        # 역이 없으면 2km 기준을 조용히 건너뛴 짧은 목록이 나온다.
        raise ValueError("역 좌표(stations)가 비어 있다. S2 역 데이터를 넘긴다")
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
  WHERE d.adm_cd10 = ANY(%(codes)s)
    AND a.source = 'sbiz_store'
  GROUP BY d.adm_cd10
), p AS (
  SELECT m.adm_cd10, m.n, m.med, d.geom AS poly,
    ST_Intersects(d.geom, m.med) AND EXISTS (
      SELECT 1 FROM amenity a
      WHERE a.source = 'sbiz_store'
        AND ST_DWithin(a.geom::geography, m.med::geography, %(radius)s)
    ) AS ok
  FROM m JOIN adm_dong d USING (adm_cd10)
), q AS (
  SELECT p.adm_cd10, p.n, p.ok,
    CASE WHEN p.ok THEN p.med ELSE (
      SELECT a.geom FROM amenity a
      WHERE a.source = 'sbiz_store'
        AND ST_Intersects(p.poly, a.geom)
      ORDER BY (
        SELECT count(*) FROM amenity b
        WHERE b.source = 'sbiz_store'
          AND ST_DWithin(b.geom::geography, a.geom::geography, %(radius)s)
      ) DESC,
      a.geom <-> p.med, a.source, a.source_id
      LIMIT 1
    ) END AS pt
  FROM p
)
SELECT adm_cd10, ST_X(pt), ST_Y(pt), n, ok FROM q ORDER BY adm_cd10
"""


def propose_rep_points(conn: psycopg.Connection, adm_cds: Sequence[str]) -> list[RepPointProposal]:
    """동 폴리곤 안 상가 좌표의 중앙점(경도·위도 각각 중앙값)을 제안한다. DB는 바꾸지 않는다.

    중앙점이 폴리곤 밖이거나 600m 안에 상가가 없으면 600m 안 상가가 가장 많은 동 안 상가로
    제안한다(store_densest). 폴리곤 안에 상가가 없는 동은 제안하지 않는다.
    """
    rows = conn.execute(_PROPOSE, {"codes": list(adm_cds), "radius": AMENITY_RADIUS_M})
    return [
        RepPointProposal(code, x, y, n, "store_median" if ok else "store_densest")
        for code, x, y, n, ok in rows.fetchall()
    ]


def apply_rep_point(conn: psycopg.Connection, proposal: RepPointProposal) -> None:
    """제안을 적용한다. 그 동의 dong_score는 낡았으므로 지운다(compute_dong_scores로 다시
    계산한다). 옮긴 동은 S2 dong_station_walk도 다시 계산해야 한다."""
    with conn.transaction():
        updated = conn.execute(
            "UPDATE adm_dong SET rep_point = p, rep_point_source = %s"
            " FROM (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326) AS p) s"
            " WHERE adm_cd10 = %s AND ST_Intersects(geom, p)",
            (proposal.method, proposal.lon, proposal.lat, proposal.adm_cd10),
        ).rowcount
        if updated != 1:
            raise ValueError(f"{proposal.adm_cd10}: 제안 좌표가 행정동 경계 밖이거나 동이 없다")
        conn.execute("DELETE FROM dong_score WHERE adm_cd10 = %s", (proposal.adm_cd10,))
    logger.info("rep_point moved: %s", proposal)
