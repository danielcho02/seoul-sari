"""S10b 순위 규칙(#93)을 두 API 응답으로 본다: 안심 값이 있을 때의 상태·점수·정렬·표시 값.

서버·DB 픽스처는 test_safety_contract.py와 같은 것을 쓴다. 저장된 동 값은 실제 PostGIS로,
건물 좌표별 값과 나머지 순위 조합은 주입한 가짜 자료로 검증한다.
"""

import copy

import psycopg
import pytest
import s4_fixtures as fx
import s6b_fixtures as bx
import test_safety_contract as base
from psycopg.types.json import Jsonb
from s10b_cases import AREAS_URL, BUILDINGS_URL, DONGS
from test_safety_contract import ZERO, dumps, strip_new_keys
from test_safety_facilities_api import VERSION, load_units, publish

from sari.api.main import app
from sari.api.safety_ranking import DEFAULT_WEIGHTS
from sari.api.safety_source import UNKNOWN, SafetySource, SafetyValue, get_safety_source

DONGS_P1 = DONGS["P1"]
MIXED = {**fx.P1["weights"], "safety": 40}
seeded_dsn, api = base.seeded_dsn, base.api  # 같은 픽스처를 이 모듈에서도 쓴다


class FakeSafety(SafetySource):
    """S10a 자리에 끼우는 가짜 자료. 동 코드·건물 키 → 값. 없는 키는 모른다."""

    def __init__(self, dongs=None, buildings=None):
        self.by_dong, self.by_building = dongs or {}, buildings or {}

    def dongs(self, conn, codes):
        return {c: self.by_dong.get(c, UNKNOWN) for c in codes}

    def buildings(self, conn, keys):
        return {k: self.by_building[k] for k in keys if k in self.by_building}


def value(score, cctv=None, bell=None):
    band = (
        None if score is None else ("high" if score >= 67 else "medium" if score >= 33 else "low")
    )
    return SafetyValue(score, band, cctv, bell)


def inject(fake: SafetySource) -> None:
    app.dependency_overrides[get_safety_source] = lambda: fake  # api 픽스처가 끝에 비운다


# ── 지역 추천 ──────────────────────────────────────────────


def _areas(api, weights, **kw) -> dict:
    res = api.post(AREAS_URL, json={**copy.deepcopy(fx.P1), "limit": 20, "weights": weights, **kw})
    assert res.status_code == 200
    return res.json()


def _codes(api) -> list[str]:
    """P1의 하드 필터 통과 동 전체(기존 순위 순서). limit에 잘리지 않는다."""
    res = _areas(api, fx.P1["weights"])
    assert res["meta"]["candidates"] == len(res["data"]["areas"]) >= 5
    return [a["adm_cd10"] for a in res["data"]["areas"]]


def _by_code(res) -> dict[str, dict]:
    return {a["adm_cd10"]: a for a in res["data"]["areas"]}


@pytest.fixture(scope="module")
def approved_version(seeded_dsn):
    with psycopg.connect(seeded_dsn) as conn:
        load_units(conn)
        publish(conn)
    return VERSION


@pytest.fixture
def stored_dong_safety(seeded_dsn, approved_version, monkeypatch):
    monkeypatch.setenv("SARI_PUBLIC_SAFETY_RELEASE_SHA256", "a" * 64)
    scores = [
        (bx.CHEONGRYONG, 0.0, Jsonb({"cctv": 0, "bell": None})),
        (bx.NAKSEONGDAE, None, Jsonb({"cctv": None, "bell": 0})),
    ]
    with psycopg.connect(seeded_dsn) as conn, conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO dong_safety_score (adm_cd10, safety_score, facility_counts, inputs_version)
            VALUES (%s, %s, %s, %s)
            """,
            [(*row, approved_version) for row in scores],
        )
    yield
    with psycopg.connect(seeded_dsn) as conn:
        conn.execute("DELETE FROM dong_safety_score WHERE inputs_version = %s", (approved_version,))


def test_areas_reads_stored_safety_and_keeps_zero_distinct_from_missing(api, stored_dong_safety):
    old_weights = _areas(api, fx.P1["weights"])
    explicit_zero = _areas(api, {**fx.P1["weights"], "safety": 0})
    mixed = _areas(api, MIXED)
    by_code = _by_code(mixed)

    assert explicit_zero == old_weights
    assert mixed["meta"]["safety_ranking"] == "partial"
    assert mixed["meta"]["scores_missing"] == old_weights["meta"]["scores_missing"]
    zero = by_code[bx.CHEONGRYONG]
    assert zero["breakdown"]["safety"] == 50.0
    assert zero["safety"] == {"band": "low", "cctv_count": 0, "bell_count": None}
    null = by_code[bx.NAKSEONGDAE]
    assert null["breakdown"]["safety"] is None
    assert null["safety"] == {"band": None, "cctv_count": None, "bell_count": 0}
    assert null["score"] == _by_code(old_weights)[bx.NAKSEONGDAE]["score"]
    missing = by_code[bx.DAEHAK]
    assert missing["breakdown"]["safety"] is None
    assert missing["safety"] == {"band": None, "cctv_count": None, "bell_count": None}


def test_areas_safety_only_sorts_by_safety_and_counts_zero(api):
    codes = _codes(api)
    inject(FakeSafety({c: value(i, cctv=i, bell=0) for i, c in enumerate(codes)}))  # 0점도 유효

    res = _areas(api, {**ZERO, "safety": 100})

    areas = res["data"]["areas"]
    assert res["meta"]["safety_ranking"] == "applied"
    assert [a["adm_cd10"] for a in areas] == codes[::-1]
    assert areas[-1]["breakdown"]["safety"] == round(50 / len(codes), 1) > 0  # 0점도 백분위가 있다
    assert [a["score"] for a in areas] == [a["breakdown"]["safety"] for a in areas]


def test_areas_mixed_weights_partial_renormalises_only_null_dongs(api):
    codes = _codes(api)
    nulls = set(codes[::2])
    inject(FakeSafety({c: value(None if c in nulls else 10 * i) for i, c in enumerate(codes)}))
    old = _by_code(_areas(api, fx.P1["weights"]))

    res = _areas(api, MIXED)

    assert res["meta"]["safety_ranking"] == "partial"
    for code, a in _by_code(res).items():
        b = a["breakdown"]
        if code in nulls:  # 네 중요도만 합 100으로 다시 나눈 점수 = 안심 없이 요청한 점수
            assert b["safety"] is None
            assert a["score"] == old[code]["score"]
        else:  # 다섯 중요도(모르는 교통·생활편의는 50)
            four = {f: 50 if b[f] is None else b[f] for f in fx.P1["weights"]}
            total = sum(w * four[f] for f, w in fx.P1["weights"].items()) + 40 * b["safety"]
            assert a["score"] == pytest.approx(total / 140, abs=0.1)


def test_areas_safety_only_with_one_null_uses_default_weights_for_the_whole_list(api):
    codes = _codes(api)
    inject(FakeSafety({c: value(None if i == 0 else i) for i, c in enumerate(codes)}))
    default = _areas(api, DEFAULT_WEIGHTS)

    res = _areas(api, {**ZERO, "safety": 100})

    assert res["meta"]["safety_ranking"] == "fallback_partial"
    assert dumps(strip_new_keys(res)) == dumps(strip_new_keys(default))
    assert sum(a["breakdown"]["safety"] is None for a in res["data"]["areas"]) == 1


def test_areas_null_outside_the_limit_still_decides_the_state(api):
    codes = _codes(api)  # 기존 순위의 꼴찌만 모른다
    inject(FakeSafety({c: value(None if c == codes[-1] else 50 + i) for i, c in enumerate(codes)}))
    default = _areas(api, DEFAULT_WEIGHTS, limit=1)

    only = _areas(api, {**ZERO, "safety": 100}, limit=1)
    mixed = _areas(api, MIXED, limit=1)

    assert only["meta"]["safety_ranking"] == "fallback_partial"
    assert dumps(strip_new_keys(only)) == dumps(strip_new_keys(default))
    assert mixed["meta"]["safety_ranking"] == "partial"
    assert mixed["meta"]["candidates"] == len(codes) and len(mixed["data"]["areas"]) == 1


def test_areas_display_values_do_not_depend_on_the_safety_weight(api):
    codes = _codes(api)
    inject(FakeSafety({c: value(None if i == 1 else 20 * i, cctv=i) for i, c in enumerate(codes)}))

    results = [
        _areas(api, {**fx.P1["weights"], **extra}) for extra in ({}, {"safety": 0}, {"safety": 40})
    ]

    shown = [{c: a["safety"] for c, a in _by_code(r).items()} for r in results]
    assert shown[0] == shown[1] == shown[2]
    assert shown[0][codes[1]] == {"band": None, "cctv_count": 1, "bell_count": None}
    assert shown[0][codes[2]] == {"band": "medium", "cctv_count": 2, "bell_count": None}
    assert len({r["meta"]["scores_missing"] for r in results}) == 1  # 안심 NULL은 세지 않는다
    # 안심 중요도 생략·0이면 값이 있어도 점수·순서가 그대로이고 상태 필드가 없다
    assert dumps(strip_new_keys(results[0])) == dumps(strip_new_keys(results[1]))
    assert all("safety_ranking" not in r["meta"] for r in results[:2])


# ── 건물 추천 ──────────────────────────────────────────────


def _buildings(api, weights, **kw) -> dict:
    payload = {**copy.deepcopy(fx.P1), "adm_cd10s": DONGS_P1, "limit": 20, "weights": weights, **kw}
    res = api.post(BUILDINGS_URL, json=payload)
    assert res.status_code == 200
    return res.json()


@pytest.mark.parametrize("recommend", [_areas, _buildings])
def test_safety_only_keeps_default_ranking_while_publication_is_on_hold(
    api, stored_dong_safety, monkeypatch, recommend
):
    monkeypatch.delenv("SARI_PUBLIC_SAFETY_RELEASE_SHA256")
    default = recommend(api, DEFAULT_WEIGHTS)
    safety_only = recommend(api, {**ZERO, "safety": 100})
    assert safety_only["meta"]["safety_ranking"] == "fallback_unavailable"
    assert dumps(strip_new_keys(safety_only)) == dumps(strip_new_keys(default))


def _building_fake(null_dong=None) -> FakeSafety:
    """좌표 건물은 건물 값(키마다 다름), 나머지는 동 값. null_dong의 동 값만 모른다."""
    dongs = {c: value(None if c == null_dong else 30 + 20 * i) for i, c in enumerate(DONGS_P1)}
    buildings = {
        b.key: value(1 + (i * 7) % 90, cctv=i, bell=1)
        for i, b in enumerate(bx.BUILDINGS)
        if b.point is not None
    }
    return FakeSafety(dongs, buildings)


def test_buildings_uses_stored_dong_safety_for_rows_without_coordinates(api, stored_dong_safety):
    old_weights = _buildings(api, fx.P1["weights"])
    explicit_zero = _buildings(api, {**fx.P1["weights"], "safety": 0})
    mixed = _buildings(api, MIXED)
    default = _buildings(api, DEFAULT_WEIGHTS)
    safety_only = _buildings(api, {**ZERO, "safety": 100})
    buildings = {
        d["adm_cd10"]: [b for b in d["buildings"] if b["location"] is None]
        for d in mixed["data"]["dongs"]
    }

    assert explicit_zero == old_weights
    assert mixed["meta"]["safety_ranking"] == "partial"
    assert safety_only["meta"]["safety_ranking"] == "fallback_partial"
    assert dumps(strip_new_keys(safety_only)) == dumps(strip_new_keys(default))
    assert all(buildings[code] for code in DONGS_P1)
    expected = {
        bx.CHEONGRYONG: {"band": "low", "cctv_count": 0, "bell_count": None},
        bx.NAKSEONGDAE: {"band": None, "cctv_count": None, "bell_count": 0},
        bx.DAEHAK: {"band": None, "cctv_count": None, "bell_count": None},
    }
    for code, candidates in buildings.items():
        for b in candidates:
            assert b["safety"] == {**expected[code], "basis": "dong"}
            assert (b["breakdown"]["safety"] is not None) == (code == bx.CHEONGRYONG)
    coordinate_buildings = [
        b
        for dong in mixed["data"]["dongs"]
        if dong["adm_cd10"] == bx.CHEONGRYONG
        for b in dong["buildings"]
        if b["location"] is not None
    ]
    assert coordinate_buildings
    for b in coordinate_buildings:
        assert b["safety"] == {
            "band": None,
            "cctv_count": None,
            "bell_count": None,
            "basis": "building",
        }
        assert b["breakdown"]["safety"] is None


def test_buildings_safety_only_sorts_each_dong_by_its_raw_value_and_shows_basis(api):
    fake = _building_fake()
    inject(fake)

    res = _buildings(api, {**ZERO, "safety": 100})

    assert res["meta"]["safety_ranking"] == "applied"
    seen = set()
    for dong in res["data"]["dongs"]:
        raw = {}
        for b in dong["buildings"]:
            by_building = b["location"] is not None  # 저장된 좌표가 있는 아파트만 건물 기준
            src = (
                fake.by_building[b["building_id"]]
                if by_building
                else fake.by_dong[dong["adm_cd10"]]
            )
            assert b["safety"] == {
                "band": src.band, "cctv_count": src.cctv_count, "bell_count": src.bell_count,
                "basis": "building" if by_building else "dong",
            }  # fmt: skip
            raw[b["building_id"]] = src.score
            seen.add(by_building)
        assert [b["building_id"] for b in dong["buildings"]] == sorted(
            raw, key=lambda k: (-raw[k], k)
        )
        assert [b["score"] for b in dong["buildings"]] == [
            b["breakdown"]["safety"] for b in dong["buildings"]
        ]
    assert seen == {True, False}


@pytest.mark.parametrize("null_dong", DONGS_P1)
def test_buildings_one_dong_null_gives_partial_then_one_default_ranking_for_all_dongs(
    api, null_dong
):
    inject(_building_fake(null_dong))
    old = {
        d["adm_cd10"]: d["buildings"] for d in _buildings(api, fx.P1["weights"])["data"]["dongs"]
    }
    default = _buildings(api, DEFAULT_WEIGHTS)

    mixed = _buildings(api, MIXED)
    only = _buildings(api, {**ZERO, "safety": 100})

    assert mixed["meta"]["safety_ranking"] == "partial"
    nulls = known = 0
    for dong in mixed["data"]["dongs"]:
        for b in dong["buildings"]:
            if b["breakdown"]["safety"] is None:  # 그 후보만 네 중요도 재정규화 = 안심 없는 점수
                before = next(
                    o for o in old[dong["adm_cd10"]] if o["building_id"] == b["building_id"]
                )
                assert b["score"] == before["score"]
                nulls += 1
            else:
                known += 1
    assert nulls and known  # 한 동만 모르니 값이 있는 후보도 있다
    assert only["meta"]["safety_ranking"] == "fallback_partial"  # 모든 대상 동에 같은 선택
    assert dumps(strip_new_keys(only)) == dumps(strip_new_keys(default))


def test_buildings_null_outside_the_per_dong_limit_still_decides_the_state(api):
    fake = _building_fake()
    inject(fake)
    full = _buildings(api, fx.P1["weights"])
    # 어떤 동의 꼴찌 좌표 건물 하나만 모른다(limit=1이면 목록에 나오지 않는다)
    null_id = next(
        d["buildings"][-1]["building_id"]
        for d in full["data"]["dongs"]
        if len(d["buildings"]) > 1 and d["buildings"][-1]["location"] is not None
    )
    fake.by_building[null_id] = value(None)
    default = _buildings(api, DEFAULT_WEIGHTS, limit=1)

    mixed = _buildings(api, MIXED, limit=1)
    only = _buildings(api, {**ZERO, "safety": 100}, limit=1)

    shown = {b["building_id"] for d in mixed["data"]["dongs"] for b in d["buildings"]}
    assert null_id not in shown
    assert mixed["meta"]["safety_ranking"] == "partial"
    assert only["meta"]["safety_ranking"] == "fallback_partial"
    assert dumps(strip_new_keys(only)) == dumps(strip_new_keys(default))


def test_buildings_omitted_or_zero_safety_weight_ignores_known_values(api):
    inject(_building_fake())
    base = _buildings(api, fx.P1["weights"])

    zero = _buildings(api, {**fx.P1["weights"], "safety": 0})

    assert dumps(zero) == dumps(base)
    assert "safety_ranking" not in base["meta"]
    shown = [b["safety"] for d in base["data"]["dongs"] for b in d["buildings"]]
    assert all(s["band"] is not None for s in shown)  # 표시용 값은 중요도와 무관하게 늘 나온다


def test_building_radius_reads_published_facilities(api, seeded_dsn, approved_version, monkeypatch):
    monkeypatch.setenv("SARI_PUBLIC_SAFETY_RELEASE_SHA256", "a" * 64)
    with psycopg.connect(seeded_dsn) as conn:
        conn.execute(
            """
            INSERT INTO dong_safety_score (adm_cd10, safety_score, facility_counts, inputs_version)
            SELECT adm_cd10, 50, '{"cctv":0,"bell":1}'::jsonb, %s
            FROM adm_dong
        """,
            (approved_version,),
        )
        key = conn.execute(
            """
            SELECT building_key FROM building
            WHERE geom IS NOT NULL AND building_key IN
                (SELECT building_key FROM building_dong WHERE adm_cd10 = %s)
            ORDER BY building_key LIMIT 1
        """,
            (bx.CHEONGRYONG,),
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO safety_facility (source, source_id, kind, purpose, geom, base_date)
            SELECT 'safety-bell', 'merged-bell', 'bell', '방범', geom, CURRENT_DATE
            FROM building WHERE building_key = %s
        """,
            (key,),
        )
    try:
        payload = _buildings(api, MIXED)
        building = next(
            b for d in payload["data"]["dongs"] for b in d["buildings"] if b["building_id"] == key
        )
        assert building["safety"]["basis"] == "building"
        assert building["safety"]["bell_count"] == 1
        assert building["safety"]["cctv_count"] == 0
        assert building["safety"]["band"] is not None
        with psycopg.connect(seeded_dsn) as conn:
            conn.execute("""UPDATE dong_safety_score
                            SET facility_counts = '{"cctv":null,"bell":1}'::jsonb""")
        payload = _buildings(api, MIXED)
        building = next(
            b for d in payload["data"]["dongs"] for b in d["buildings"] if b["building_id"] == key
        )
        assert building["safety"]["cctv_count"] is None
        assert building["safety"]["bell_count"] == 1
        # 건물의 기준 분포를 읽은 직후 다른 연결이 시설과 지문을 교체한다.
        # 진행 중인 응답은 이전 스냅샷, 다음 응답은 새 지문과 점수의 불일치를 본다.
        from sari.api import safety_source

        measure = safety_source.measure_safety_points

        def replace_before_measure(conn, locations, missing):
            with psycopg.connect(seeded_dsn) as writer:
                writer.execute("DELETE FROM safety_facility WHERE source_id = 'merged-bell'")
                writer.execute("UPDATE load_unit SET checksum='next' WHERE source='safety-bell'")
            return measure(conn, locations, missing)

        with monkeypatch.context() as patch:
            patch.setattr(safety_source, "measure_safety_points", replace_before_measure)
            in_flight = _buildings(api, MIXED)
        assert in_flight["data"] == payload["data"]
        payload = _buildings(api, MIXED)
        assert all(
            b["safety"]["cctv_count"] is None and b["safety"]["bell_count"] is None
            for d in payload["data"]["dongs"]
            for b in d["buildings"]
        )
    finally:
        with psycopg.connect(seeded_dsn) as conn:
            conn.execute("UPDATE load_unit SET checksum='b-digest' WHERE source='safety-bell'")
            conn.execute("DELETE FROM safety_facility WHERE source_id = 'merged-bell'")
            conn.execute(
                "DELETE FROM dong_safety_score WHERE inputs_version = %s", (approved_version,)
            )
