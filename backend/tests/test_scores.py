import math
import random

import psycopg
import pytest
from s3_fixtures import center, insert_dongs

from sari.data.amenity import CATEGORIES
from sari.scores import (
    MAX_POINTS_PER_CALL,
    RepPointProposal,
    StationPoint,
    TransitInputs,
    amenity_score,
    apply_rep_point,
    compute_dong_scores,
    find_rep_point_issues,
    measure_points,
    percentile,
    propose_rep_points,
    score_points,
    sort_reference,
    transit_score,
    walk_minutes,
)

A, B, C = "1111000001", "1111000002", "1114000001"

# ── 순수 함수 ──────────────────────────────────────────────


def test_percentile_ties_share_the_upper_rank():
    reference = [0, 2, 2, 5]
    assert percentile(2, reference) == 75.0
    assert percentile(5, reference) == 100.0
    assert percentile(3, reference) == 75.0
    assert percentile(9, reference) == 100.0  # 기준 분포보다 큰 임의 좌표


def test_percentile_zero_count_is_zero_even_when_everyone_has_zero():
    assert percentile(0, [0, 0, 0]) == 0.0
    assert percentile(0, [0, 1, 2]) == 0.0
    assert percentile(1, []) == 0.0


def test_amenity_score_with_a_single_category_uses_only_that_category():
    reference = {"cafe": [0, 1, 3]}
    assert amenity_score({"cafe": 3}, reference) == 100.0
    assert amenity_score({"cafe": 1}, reference) == pytest.approx(200 / 3)
    assert amenity_score({}, reference) == 0.0


def test_amenity_score_averages_active_categories():
    reference = {"cafe": [0, 1, 3], "pharmacy": [1, 1, 2], "clinic": [0, 0, 0]}
    # cafe 3 → 100, pharmacy 1 → 66.7, clinic는 서울 전체가 0이라 평균에서 뺀다
    assert amenity_score({"cafe": 3, "pharmacy": 1}, reference) == pytest.approx(250 / 3)


def test_amenity_score_is_none_when_no_category_has_data():
    # 0점(주변에 없음)이 아니라 모름: 기준 분포 어디에도 시설이 없다.
    assert amenity_score({"cafe": 0}, {"cafe": [0, 0]}) is None
    assert amenity_score({}, {}) is None


def _linear_percentile(value, reference):
    """바꾸기 전 정의(점마다 기준 분포 전체를 훑음). 이분 탐색 판과 결과가 같아야 한다."""
    if value <= 0 or not reference:
        return 0.0
    return 100.0 * sum(r <= value for r in reference) / len(reference)


def _linear_amenity_score(counts, reference):
    active = [c for c in CATEGORIES if any(reference.get(c, ()))]
    if not active:
        return None
    return sum(_linear_percentile(counts.get(c, 0), reference[c]) for c in active) / len(active)


def test_bisect_scores_equal_the_linear_definition_on_random_data():
    rng = random.Random(20261019)  # noqa: S311 — 시드를 고정한 테스트 데이터
    for _ in range(500):
        picked = rng.sample(CATEGORIES, rng.randint(0, len(CATEGORIES)))
        # 0과 같은 값을 많이 넣어 동률·0건·서울 전체 0 카테고리가 자주 나오게 한다.
        reference = {
            c: [rng.choice((0, 0, 1, 2, 2, 3, 5, 8)) for _ in range(rng.randint(0, 40))]
            for c in picked
        }
        counted = rng.sample(CATEGORIES, rng.randint(0, len(CATEGORIES)))
        counts = {c: rng.randint(0, 9) for c in counted}
        prepared = sort_reference(reference)

        assert amenity_score(counts, prepared) == _linear_amenity_score(counts, reference)
        for c, values in reference.items():
            value = rng.randint(-1, 10)
            assert percentile(value, prepared[c]) == _linear_percentile(value, values)


def test_walk_minutes_uses_detour_and_speed():
    assert walk_minutes(750) == pytest.approx(750 * 1.3 / 75)


def test_transit_score_bounds_and_midpoint():
    best = TransitInputs(nearest_station_m=0, stations_800=3, lines_800=4, bus_300=6)
    missing = TransitInputs(nearest_station_m=None, stations_800=0, lines_800=0, bus_300=0)
    far = TransitInputs(nearest_station_m=5000, stations_800=0, lines_800=0, bus_300=0)
    capped = TransitInputs(nearest_station_m=10, stations_800=9, lines_800=9, bus_300=99)
    # 도보 12.5분 → 0.5, 역 1/3, 노선 2/4, 정류장 3/6
    mid = TransitInputs(nearest_station_m=12.5 * 75 / 1.3, stations_800=1, lines_800=2, bus_300=3)
    assert transit_score(best) == 100.0
    assert transit_score(capped) == 100.0
    assert transit_score(missing) is None  # 역 자료가 없으면 0점이 아니라 모름
    assert transit_score(far) == 0.0
    assert transit_score(mid) == pytest.approx(47.5)


# ── DB: 합성 3개 동 ────────────────────────────────────────

# 역 st1은 환승역(1·2호선)으로 A 대표점에서 동쪽 약 260m, st2는 B 대표점에서 북쪽 약 560m.
STATIONS = [
    StationPoint("st1", "1", center(A)[0] + 0.003, center(A)[1]),
    StationPoint("st1", "2", center(A)[0] + 0.003, center(A)[1]),
    StationPoint("st2", "2", center(B)[0], center(B)[1] + 0.005),
]
CORNER_C = [(127.027, 37.587), (127.028, 37.588), (127.029, 37.586)]


def _insert_amenity(conn, rows, prefix="t"):
    for i, (category, lon, lat) in enumerate(rows):
        conn.execute(
            "INSERT INTO amenity (source, source_id, category, name, geom, base_date)"
            " VALUES ('sbiz_store', %s, %s, 'x', ST_SetSRID(ST_MakePoint(%s, %s), 4326),"
            " DATE '2026-06-30')",
            (f"{prefix}{i}", category, lon, lat),
        )


def _seed(conn):
    insert_dongs(conn)
    ax, ay = center(A)
    bx, by = center(B)
    _insert_amenity(
        conn,
        [
            ("convenience_store", ax + 0.001, ay),
            ("convenience_store", ax, ay + 0.001),
            ("cafe", ax - 0.001, ay),
            ("convenience_store", bx + 0.001, by),
            ("convenience_store", bx, by - 0.001),
        ]
        + [("restaurant", x, y) for x, y in CORNER_C],
    )
    for i, (lon, lat) in enumerate([(ax, ay + 0.0005), (ax - 0.0005, ay)]):
        conn.execute(
            "INSERT INTO bus_stop (id, name, geom, base_date)"
            " VALUES (%s, 'b', ST_SetSRID(ST_MakePoint(%s, %s), 4326), DATE '2026-06-30')",
            (f"b{i}", lon, lat),
        )
    conn.commit()


@pytest.fixture
def seeded(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        _seed(conn)
        yield conn


def _compute(conn, stations=STATIONS, version="v"):
    return compute_dong_scores(conn, stations, station_version=version, expected_dongs=3)


def test_every_dong_gets_both_scores(seeded):
    report = _compute(seeded, version="test-v1")
    rows = seeded.execute(
        "SELECT adm_cd10, amenity_score, transit_score, amenity_counts, transit_inputs,"
        " inputs_version FROM dong_score ORDER BY adm_cd10"
    ).fetchall()

    assert report.dongs == 3
    assert [r[0] for r in rows] == [A, B, C]
    assert all(0 <= r[1] <= 100 and 0 <= r[2] <= 100 for r in rows)
    scores = {r[0]: r[1] for r in rows}
    assert scores == {A: 100.0, B: 50.0, C: 0.0}
    assert rows[0][3]["convenience_store"] == 2
    inputs = rows[0][4]
    # st1은 1·2호선 환승역이라 역 1개·노선 2개로 센다.
    assert (inputs["stations_800"], inputs["lines_800"], inputs["bus_300"]) == (1, 2, 2)
    assert inputs["nearest_station_m"] == pytest.approx(265, abs=5)
    assert inputs["walk_min"] == pytest.approx(walk_minutes(inputs["nearest_station_m"]))
    assert rows[0][2] > rows[1][2] > rows[2][2] == 0.0
    assert rows[0][5].startswith("stations=test-v1")


def test_inactive_categories_are_reported_stored_as_null_and_versioned(seeded):
    report = _compute(seeded)
    counts, version = seeded.execute(
        "SELECT amenity_counts, inputs_version FROM dong_score WHERE adm_cd10 = %s", (A,)
    ).fetchone()

    # 0개 동 목록은 자료가 있는 카테고리만 낸다(자료 없는 카테고리의 0은 "모름"이다).
    assert report.zero_by_category == {"convenience_store": [C], "cafe": [B, C]}
    assert report.inactive_categories == ["supermarket", "restaurant", "clinic", "pharmacy"]
    assert counts == {
        "convenience_store": 2,
        "supermarket": None,
        "cafe": 1,
        "restaurant": None,
        "clinic": None,
        "pharmacy": None,
    }
    assert version.endswith(";inactive=supermarket,restaurant,clinic,pharmacy")


def test_amenity_score_is_null_when_no_dong_has_any_facility_nearby(seeded):
    # 남은 시설은 C 구석 식당뿐이라 어느 대표점 600m 안에도 없다 → 생활편의 점수를 낼 수 없다.
    seeded.execute("DELETE FROM amenity WHERE category <> 'restaurant'")
    report = _compute(seeded)
    rows = seeded.execute("SELECT amenity_score, transit_score FROM dong_score").fetchall()

    assert [r[0] for r in rows] == [None, None, None]
    assert all(r[1] is not None for r in rows)
    assert report.inactive_categories == list(CATEGORIES)


def test_recompute_replaces_previous_scores(seeded):
    _compute(seeded, version="v1")
    _compute(seeded, STATIONS[2:], version="v2")
    rows = seeded.execute("SELECT count(*), min(inputs_version) FROM dong_score").fetchone()
    assert rows[0] == 3
    assert rows[1].startswith("stations=v2")


def test_compute_commits_when_called_without_open_transaction(migrated_db):
    # 입력 SELECT가 먼저 암묵적 트랜잭션을 열면 교체가 SAVEPOINT로만 끝나 커밋되지 않는다.
    with psycopg.connect(migrated_db) as conn:
        _seed(conn)
        _compute(conn)
        with psycopg.connect(migrated_db) as other:
            seen = other.execute("SELECT count(*) FROM dong_score").fetchone()[0]

    assert seen == 3


def test_compute_refuses_wrong_dong_count_without_touching_scores(seeded):
    _compute(seeded)
    with pytest.raises(ValueError, match="행정동 수 3"):
        compute_dong_scores(seeded, STATIONS, station_version="v2")  # 기본 기대값 427
    assert seeded.execute("SELECT count(*) FROM dong_score").fetchone()[0] == 3


def test_compute_refuses_empty_adm_dong(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(ValueError, match="행정동 수 0"):
            compute_dong_scores(conn, STATIONS, station_version="v", expected_dongs=3)


@pytest.mark.parametrize(
    ("emptied", "stations", "message"),
    [(None, [], "stations"), ("amenity", STATIONS, "amenity"), ("bus_stop", STATIONS, "bus_stop")],
)
def test_compute_refuses_missing_inputs_without_touching_scores(seeded, emptied, stations, message):
    _compute(seeded)
    if emptied:
        seeded.execute(f"DELETE FROM {emptied}")  # noqa: S608 — 고정 테이블 이름
    with pytest.raises(ValueError, match=message):
        _compute(seeded, stations, version="v2")
    kept = seeded.execute(
        "SELECT count(*) FROM dong_score WHERE inputs_version LIKE 'stations=v;%'"
    ).fetchone()[0]
    assert kept == 3


def test_arbitrary_point_scores_match_dong_at_same_location(seeded):
    _compute(seeded)
    dong = seeded.execute(
        "SELECT amenity_score, transit_score FROM dong_score WHERE adm_cd10 = %s", (A,)
    ).fetchone()

    result = score_points(seeded, [("bldg-1", *center(A)), ("empty", 127.025, 37.572)], STATIONS)

    assert (result["bldg-1"].amenity_score, result["bldg-1"].transit_score) == pytest.approx(dong)
    assert result["bldg-1"].counts["convenience_store"] == 2
    assert result["empty"].amenity_score == 0.0


def test_point_without_station_input_has_unknown_transit(seeded):
    _compute(seeded)
    result = score_points(seeded, [("p", *center(A))], [])
    assert result["p"].transit_score is None
    assert result["p"].amenity_score == 100.0


def test_point_scoring_works_in_read_only_transaction(seeded):
    _compute(seeded)
    seeded.commit()
    seeded.read_only = True  # S6b API 경로(sari_api, 읽기 전용)와 같은 조건

    result = score_points(seeded, [("p", *center(A))], STATIONS)

    assert seeded.execute("SHOW transaction_read_only").fetchone()[0] == "on"
    assert result["p"].transit.lines_800 == 2


def test_nearest_station_uses_metric_distance_not_degrees(seeded):
    _compute(seeded)
    x, y = center(C)
    # 동쪽 500m 역과 북쪽 600m 역. 도(degree) 거리로는 북쪽이 더 가깝게 보인다.
    east = StationPoint("e", "1", x + 500 / 88_200, y)
    north = StationPoint("n", "1", x, y + 600 / 111_000)

    result = score_points(seeded, [("p", x, y)], [north, east])

    assert result["p"].transit.nearest_station_m == pytest.approx(500, abs=5)


# 역 측정의 정의(바꾸기 전 구현과 같은 식): 평면(EPSG:5186) 최근접 역의 회전타원체 거리,
# 평면 800m 안 역(station_key)·노선 수. 역 전체를 점마다 훑는 무식한 방법으로 낸다.
_STATION_ORACLE = """
WITH t AS (SELECT k, ST_SetSRID(ST_MakePoint(x, y), 4326) AS p
           FROM unnest(%(keys)s::text[], %(xs)s::float8[], %(ys)s::float8[]) AS u(k, x, y)),
     s AS (SELECT k, l, ST_SetSRID(ST_MakePoint(x, y), 4326) AS p
           FROM unnest(%(st_keys)s::text[], %(st_lines)s::text[], %(st_xs)s::float8[],
                       %(st_ys)s::float8[]) AS u(k, l, x, y))
SELECT t.k,
  (SELECT ST_Distance(s.p::geography, t.p::geography) FROM s
    ORDER BY ST_Transform(s.p, 5186) <-> ST_Transform(t.p, 5186) LIMIT 1),
  (SELECT count(DISTINCT s.k) FROM s
    WHERE ST_DWithin(ST_Transform(s.p, 5186), ST_Transform(t.p, 5186), 800)),
  (SELECT count(DISTINCT s.l) FROM s
    WHERE ST_DWithin(ST_Transform(s.p, 5186), ST_Transform(t.p, 5186), 800))
FROM t ORDER BY t.k
"""


def test_station_measures_match_brute_force_on_random_layout(migrated_db):
    rng = random.Random(7)  # noqa: S311 — 시드를 고정한 테스트 배치
    stations = []
    for k in range(60):
        lon, lat = rng.uniform(126.95, 127.07), rng.uniform(37.53, 37.62)
        for line in range(1 + (k % 4 == 0)):  # 네 역 중 하나는 환승역(노선 2개)
            stations.append(StationPoint(f"s{k}", str(line + 1), lon, lat))
    # 역 영역보다 넓게 흩뿌려 역이 2km 넘게 먼 점도 섞는다.
    points = [
        (f"p{i:03d}", rng.uniform(126.90, 127.12), rng.uniform(37.49, 37.66)) for i in range(200)
    ]
    with psycopg.connect(migrated_db) as conn:
        measured = measure_points(conn, points, stations)
        expected = conn.execute(
            _STATION_ORACLE,
            {
                "keys": [p[0] for p in points],
                "xs": [p[1] for p in points],
                "ys": [p[2] for p in points],
                "st_keys": [s.station_key for s in stations],
                "st_lines": [s.line for s in stations],
                "st_xs": [s.lon for s in stations],
                "st_ys": [s.lat for s in stations],
            },
        ).fetchall()

    assert any(row[1] > 2000 for row in expected)  # 먼 점이 실제로 있다
    assert any(row[2] >= 2 for row in expected)  # 800m 안 역 여러 개도 있다
    got = [
        (key, m.transit.nearest_station_m, m.transit.stations_800, m.transit.lines_800)
        for key, m in sorted(measured.items())
    ]
    assert got == expected


def test_point_scoring_refuses_batches_over_the_chunk_limit(seeded):
    # 임의 좌표 점수는 배치 작업이다(S6a). 한 번에 MAX_POINTS_PER_CALL개까지 나눠서 부른다.
    _compute(seeded)
    points = [(f"p{i}", *center(A)) for i in range(MAX_POINTS_PER_CALL + 1)]
    with pytest.raises(ValueError, match=str(MAX_POINTS_PER_CALL)):
        score_points(seeded, points, STATIONS)
    assert len(score_points(seeded, points[:MAX_POINTS_PER_CALL], STATIONS)) == MAX_POINTS_PER_CALL


def test_point_scoring_needs_dong_reference(seeded):
    with pytest.raises(ValueError, match="dong_score"):
        score_points(seeded, [("p", *center(A))], STATIONS)


def test_point_scoring_refuses_partial_dong_reference(seeded):
    # 대표점을 옮기면 그 동의 dong_score가 지워진다. 재계산 전 기준은 빠진 동만큼 치우친다.
    _compute(seeded)
    apply_rep_point(seeded, propose_rep_points(seeded, [C])[0])
    with pytest.raises(ValueError, match="dong_score 2행"):
        score_points(seeded, [("p", *center(A))], STATIONS)


def test_rejects_non_finite_coordinates(seeded):
    _compute(seeded)
    with pytest.raises(ValueError, match="좌표"):
        score_points(seeded, [("p", math.nan, 37.58)], STATIONS)
    with pytest.raises(ValueError, match="좌표"):
        _compute(seeded, [StationPoint("x", "1", math.inf, 37.5)])
    with pytest.raises(ValueError, match="키"):
        score_points(seeded, [("p", *center(A)), ("p", *center(B))], STATIONS)


# ── 대표점 점검 ────────────────────────────────────────────


def test_rep_point_issues_flag_no_store_and_far_station(seeded):
    issues = {i.adm_cd10: i for i in find_rep_point_issues(seeded, STATIONS)}
    assert list(issues) == [C]
    assert issues[C].reasons == ("no_store_600m",)

    far = [StationPoint("far", "9", 127.10, 37.65)]
    issues = {i.adm_cd10: i for i in find_rep_point_issues(seeded, far)}
    assert set(issues) == {A, B, C}
    assert issues[A].reasons == ("station_over_2km",)
    assert issues[C].reasons == ("no_store_600m", "station_over_2km")


def test_rep_point_check_needs_station_input(seeded):
    # 역이 없으면 "2km 넘게 먼 역" 기준을 조용히 건너뛰게 되므로 멈춘다.
    with pytest.raises(ValueError, match="stations"):
        find_rep_point_issues(seeded, [])


def test_proposal_moves_to_store_median_and_apply_marks_source(seeded):
    proposals = propose_rep_points(seeded, [C])

    assert proposals == [RepPointProposal(C, 127.028, 37.587, 3, "store_median")]
    before = seeded.execute(
        "SELECT ST_X(rep_point), rep_point_source FROM adm_dong WHERE adm_cd10 = %s", (C,)
    ).fetchone()
    assert before == (pytest.approx(center(C)[0]), "point_on_surface")  # 제안만으로는 안 바뀐다

    apply_rep_point(seeded, proposals[0])
    after = seeded.execute(
        "SELECT ST_X(rep_point), ST_Y(rep_point), rep_point_source FROM adm_dong"
        " WHERE adm_cd10 = %s",
        (C,),
    ).fetchone()
    assert after == (127.028, 37.587, "store_median")
    issues = find_rep_point_issues(seeded, STATIONS)
    assert all("no_store_600m" not in i.reasons for i in issues)


def test_proposal_in_empty_gap_falls_back_to_densest_store(seeded):
    # 동 서쪽 끝과 동쪽 끝에 상가 5개씩. 경도·위도 중앙값은 폴리곤 안이지만 가운데 빈 곳이라
    # 600m 안에 상가가 없다(가운데 공원·하천 같은 경우).
    seeded.execute("DELETE FROM amenity WHERE category = 'restaurant'")
    west = [(127.0105, 37.578 + 0.001 * i) for i in range(5)]
    east = [(127.0295, 37.578 + 0.001 * i) for i in range(5)]
    _insert_amenity(seeded, [("restaurant", x, y) for x, y in west + east], prefix="W")
    _compute(seeded)

    (proposal,) = propose_rep_points(seeded, [C])

    assert proposal.method == "store_densest"
    assert (proposal.lon, proposal.lat) in west + east
    apply_rep_point(seeded, proposal)
    issues = find_rep_point_issues(seeded, STATIONS)
    assert all("no_store_600m" not in i.reasons for i in issues)
    # 대표점이 바뀐 동의 점수는 낡았으므로 지운다(다시 계산해야 한다).
    codes = [r[0] for r in seeded.execute("SELECT adm_cd10 FROM dong_score ORDER BY 1")]
    assert codes == [A, B]


def test_proposal_falls_back_to_densest_store_when_median_is_outside(seeded):
    # C를 ㄴ자로 바꾸고(오른쪽 위를 비움) 상가 4개를 두 팔에 둔다. 중앙점은 빈 곳에 떨어진다.
    seeded.execute("DELETE FROM amenity WHERE category = 'restaurant'")
    seeded.execute(
        "UPDATE adm_dong SET rep_point = ST_SetSRID(ST_MakePoint(127.012, 37.572), 4326),"
        " geom = ST_Multi(ST_GeomFromText('POLYGON((127.01 37.57, 127.03 37.57, 127.03 37.578,"
        " 127.018 37.578, 127.018 37.59, 127.01 37.59, 127.01 37.57))', 4326))"
        " WHERE adm_cd10 = %s",
        (C,),
    )
    pts = [(127.029, 37.575), (127.025, 37.571), (127.012, 37.588), (127.014, 37.586)]
    _insert_amenity(seeded, [("restaurant", x, y) for x, y in pts], prefix="L")

    proposals = propose_rep_points(seeded, [C])

    # 네 상가 모두 600m 안 상가가 2개(자기 포함)로 같아서 중앙점에 가장 가까운 P4를 고른다.
    assert proposals == [RepPointProposal(C, 127.014, 37.586, 4, "store_densest")]


def test_no_proposal_for_dong_without_stores(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        assert propose_rep_points(conn, [A, B, C]) == []


def test_apply_rejects_point_outside_the_dong(seeded):
    with pytest.raises(ValueError, match="경계"):
        apply_rep_point(seeded, RepPointProposal(C, 126.98, 37.58, 1, "store_median"))
