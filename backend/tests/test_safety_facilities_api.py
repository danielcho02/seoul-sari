"""선택 동의 승인 CCTV·비상벨 점 조회 계약."""

from contextlib import contextmanager

import psycopg
import pytest
from fastapi.testclient import TestClient

from sari.api.main import app
from sari.api.safety_source import SafetySource

FIRST = "1162059500"
SECOND = "1162059600"
URL = "/v1/dongs/{}/safety-facilities"
KEY = "release=raw/safety-release/2026-12-01/manifest.json:" + "a" * 64
VERSION = KEY + ";cctv=c-snapshot:c-digest;bell=b-snapshot:b-digest"


@pytest.fixture
def data(migrated_db, monkeypatch):
    monkeypatch.setenv("SARI_PUBLIC_SAFETY_RELEASE_SHA256", "a" * 64)
    with psycopg.connect(migrated_db) as conn:
        for index, code in enumerate((FIRST, SECOND)):
            conn.execute(
                """
                INSERT INTO adm_dong(adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom,
                                     rep_point, code_base_date)
                SELECT %s,%s,%s,'구','동',ST_Multi(g),ST_PointOnSurface(g),DATE '2026-07-01'
                FROM ST_MakeEnvelope(%s,37.5,%s,37.6,4326) g
            """,
                (code, code[:8], code[:5], 127 + index / 10, 127 + (index + 1) / 10),
            )
        load_units(conn)
        conn.execute(
            """
            INSERT INTO dong_safety_score(adm_cd10,safety_score,facility_counts,inputs_version)
            SELECT adm_cd10,50,'{"cctv":0,"bell":1}'::jsonb,%s FROM adm_dong
        """,
            (VERSION,),
        )
        conn.execute("""
            INSERT INTO safety_facility(source,source_id,kind,purpose,geom,base_date)
            SELECT source,id,kind,'fixture',ST_SetSRID(ST_MakePoint(lon,37.55),4326),CURRENT_DATE
            FROM (VALUES ('safety-cctv','one','cctv',127.05),
                         ('safety-bell','shared-boundary','bell',127.1),
                         ('safety-bell','outside','bell',126.9),
                         ('unpublished-other','other','cctv',127.06)) AS f(source,id,kind,lon)
        """)
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    return migrated_db


def load_units(conn):
    conn.execute("""
        INSERT INTO load_unit(source,unit,row_count,max_row_count,checksum,snapshot)
        VALUES ('safety-cctv','cctv',1,1,'c-digest','c-snapshot'),
               ('safety-bell','bell',1,1,'b-digest','b-snapshot')
    """)


def publish(conn):
    conn.execute(
        """
        INSERT INTO safety_release(collected,manifest_key,manifest_sha256,
            cctv_count_before_merge,bell_count_before_merge)
        VALUES (DATE '2026-12-01','raw/safety-release/2026-12-01/manifest.json',%s,2,2)
    """,
        ("a" * 64,),
    )


def result(code):
    response = TestClient(app).get(URL.format(code))
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True and body["error"] is None and body["meta"] is None
    assert body["data"]["adm_cd10"] == code
    return body["data"]


@pytest.mark.parametrize("public_digest", [None, "", "b" * 64])
def test_stored_facilities_require_public_release_on_all_read_paths(
    data, monkeypatch, public_digest
):
    if public_digest is None:
        monkeypatch.delenv("SARI_PUBLIC_SAFETY_RELEASE_SHA256")
    else:
        monkeypatch.setenv("SARI_PUBLIC_SAFETY_RELEASE_SHA256", public_digest)
    with psycopg.connect(data) as conn:
        publish(conn)
        source = SafetySource()
        assert source.dongs(conn, [FIRST]) == {}
        assert source.buildings(conn, {"building": (FIRST, 37.55, 127.05)}) == {}
    assert result(FIRST) == {"adm_cd10": FIRST, "cctv": None, "bell": None}


@pytest.mark.parametrize("state", ["unapproved", "old-version", "changed-cctv", "missing-bell"])
def test_building_radius_and_dong_fallback_hide_unpublished_scores(data, state):
    with psycopg.connect(data) as conn:
        if state != "unapproved":
            publish(conn)
        if state == "old-version":
            conn.execute("UPDATE dong_safety_score SET inputs_version='release=old'")
        elif state == "changed-cctv":
            conn.execute("UPDATE load_unit SET checksum='changed' WHERE unit='cctv'")
        elif state == "missing-bell":
            conn.execute("DELETE FROM load_unit WHERE unit='bell'")
        source = SafetySource()
        counts = source.buildings(conn, {"building": (FIRST, 37.55, 127.05)})
        assert (counts, source.dongs(conn, [FIRST])) == ({}, {})


def test_building_radius_counts_only_official_sources_and_preserves_null(data):
    source = SafetySource()
    points = {"building": (FIRST, 37.55, 127.05)}
    with psycopg.connect(data) as conn:
        publish(conn)
        conn.execute("""
            INSERT INTO safety_facility(source,source_id,kind,purpose,geom,base_date)
            SELECT source,'extra',kind,'fixture',ST_SetSRID(ST_MakePoint(127.05,37.55),4326),
                   CURRENT_DATE
            FROM (VALUES ('other','cctv'), ('safety-cctv','bell'), ('safety-bell','cctv'))
                 AS f(source,kind)
        """)
        conn.execute("SET LOCAL ROLE sari_read")
        counts = source.buildings(conn, points)["building"]
        assert (counts.cctv_count, counts.bell_count) == (1, 0)
        conn.execute("RESET ROLE")
        conn.execute("""UPDATE dong_safety_score SET facility_counts='{"cctv":null,"bell":1}'""")
        counts = source.buildings(conn, points)["building"]
        assert (counts.cctv_count, counts.bell_count) == (None, 0)


def test_published_points_and_single_border_owner_with_read_role(data, monkeypatch):
    from sari.api import safety_facilities
    from sari.recommend import connect_read_only

    @contextmanager
    def as_reader():
        with connect_read_only() as conn:
            conn.execute("SET LOCAL ROLE sari_read")
            assert conn.execute("SELECT current_user").fetchone()[0] == "sari_read"
            yield conn

    monkeypatch.setattr(safety_facilities, "connect_read_only", as_reader)
    with psycopg.connect(data) as conn:
        publish(conn)
    first, second = result(FIRST), result(SECOND)
    assert first["cctv"] == [{"lat": 37.55, "lng": 127.05}]
    assert first["bell"] == [{"lat": 37.55, "lng": 127.1}]
    assert second["cctv"] == second["bell"] == []


def test_null_for_unpublished_partial_or_mismatched_inputs(data):
    assert result(FIRST) == {"adm_cd10": FIRST, "cctv": None, "bell": None}
    with psycopg.connect(data) as conn:
        publish(conn)
        conn.execute("""UPDATE dong_safety_score SET facility_counts='{"cctv":null,"bell":1}'""")
    assert result(FIRST) == {
        "adm_cd10": FIRST,
        "cctv": None,
        "bell": [{"lat": 37.55, "lng": 127.1}],
    }
    with psycopg.connect(data) as conn:
        conn.execute("UPDATE load_unit SET checksum='changed' WHERE unit='bell'")
    assert result(FIRST) == {"adm_cd10": FIRST, "cctv": None, "bell": None}


@pytest.mark.parametrize("code", ["bad", "1199999999"])
def test_invalid_or_unknown_dong(code, data):
    response = TestClient(app).get(URL.format(code))
    assert response.status_code == 422
    assert response.json()["error"]["fields"] == ["adm_cd10"]


def test_newer_release_without_matching_dong_score_is_unknown(data):
    with psycopg.connect(data) as conn:
        publish(conn)
        conn.execute("""
            INSERT INTO safety_release(collected,manifest_key,manifest_sha256,
                cctv_count_before_merge,bell_count_before_merge)
            VALUES (DATE '2026-12-02','raw/safety-release/2026-12-02/manifest.json',
                    repeat('b',64),2,2)
        """)
    assert result(FIRST) == {"adm_cd10": FIRST, "cctv": None, "bell": None}


def test_db_down_returns_standard_503(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    response = TestClient(app).get(URL.format(FIRST))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DB_UNAVAILABLE"
    assert int(response.headers["retry-after"]) > 0
