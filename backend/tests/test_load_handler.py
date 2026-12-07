"""적재 Lambda(S3 manifest 이벤트 → /tmp 스냅샷 → 출처별 적재기) 테스트.

S3는 download_file만 흉내 내는 가짜로 대신한다(moto 없이). 적재기는 대부분 기록용 가짜로 바꾸고,
마지막 테스트 하나만 진짜 적재기와 DB(sari_loader 역할)로 끝까지 돌린다.
"""

import csv
import hashlib
import io
import json
import logging
import re
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from urllib.parse import quote_plus

import boto3
import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from s3_fixtures import insert_dongs, sbiz_csv, snapshot

from sari.commute import build
from sari.data import adm_dong, amenity, kikmix, rent, rone, safety
from sari.data.adm_dong import LoadHeldError
from sari.data.rent import RentLoadError
from sari.data.snapshot import read_snapshot, write_snapshot
from sari.db.migrate import ensure_login_role
from sari.jobs import load_handler
from sari.jobs.load_handler import GRAPH_SOURCES, LOADERS, load_object, parse_key
from sari.scores import measure_points
from tests.test_rent_clean import raw_row
from tests.test_rent_stage import api_page, make_snapshot

BUCKET = "sari-data-test"
VALID = "raw/seoul-rent/2026-10-19/manifest.json"
DATA = {"2026-08_1.json": b'{"page": 1}', "2026-09_1.json": b'{"page": 2}'}


class FakeS3:
    """boto3 S3 클라이언트 중 적재 Lambda가 쓰는 download_file만 흉내 낸다."""

    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = dict(objects)
        self.downloaded: list[str] = []

    def download_file(self, Bucket: str, Key: str, Filename: str) -> None:
        assert Bucket == BUCKET
        self.downloaded.append(Key)
        if Key not in self.objects:
            raise FileNotFoundError(f"NoSuchKey: {Key}")  # boto3는 ClientError(404)를 낸다
        Path(Filename).write_bytes(self.objects[Key])


class FakeConn:
    def __init__(self) -> None:
        self.entered = self.exited = False

    def __enter__(self) -> "FakeConn":
        self.entered = True
        return self

    def __exit__(self, *exc: object) -> bool:
        self.exited = True
        return False  # 예외는 그대로 올린다


def _snapshot(root: Path, source: str = "seoul-rent", collected: date = date(2026, 10, 19)):
    return write_snapshot(
        root, source, collected, DATA, source_url="https://example.test", base_date="", row_count=2
    )


def _objects(folder: Path) -> dict[str, bytes]:
    """로컬 스냅샷 폴더(.../raw/<출처>/<수집일>) → S3 키별 바이트."""
    prefix = "/".join(folder.parts[-3:])
    return {f"{prefix}/{p.name}": p.read_bytes() for p in folder.iterdir()}


def _no_connect():
    raise AssertionError("DB에 연결하면 안 된다")


def _never_load(conn, folder):
    raise AssertionError("적재기를 부르면 안 된다")


def _recording_loader(calls: list):
    def load(conn, folder):
        manifest, files = read_snapshot(folder)  # sha256까지 맞는 완전한 스냅샷이어야 한다
        calls.append((conn, folder, manifest["source"], sorted(files)))
        return SimpleNamespace(rows=2)

    return load


def _event(key: str) -> dict:
    """S3 알림처럼 키를 URL 인코딩해 담는다."""
    record = {"s3": {"bucket": {"name": BUCKET}, "object": {"key": quote_plus(key, safe="/")}}}
    return {"Records": [{"eventSource": "aws:s3", **record}]}


@pytest.fixture(autouse=True)
def data_bucket(monkeypatch):
    monkeypatch.setenv("SARI_DATA_BUCKET", BUCKET)  # 템플릿이 적재 Lambda에 넣는 값


@pytest.fixture
def work(tmp_path: Path) -> Path:
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


def test_parse_key_accepts_snapshot_manifest():
    assert parse_key(VALID) == ("seoul-rent", "2026-10-19")


@pytest.mark.parametrize(
    "key",
    [
        "derived/seoul-rent/2026-10-19/manifest.json",
        "raw/seoul-rent/2026-10-19/2026-08_1.json",
        "raw/seoul-rent/2026-10-19/manifest.json.bak",
        "raw/seoul-rent/2026-10-19/old_manifest.json",
        "raw/seoul-rent/2026-10-19/sub/manifest.json",
        "raw/seoul-rent/manifest.json",
        "/raw/seoul-rent/2026-10-19/manifest.json",
        "raw/../seoul-rent/2026-10-19/manifest.json",
        "raw/../2026-10-19/manifest.json",
        "raw/.hidden/2026-10-19/manifest.json",
        "raw/Seoul-Rent/2026-10-19/manifest.json",
        "raw/seoul-rent/2026-13-01/manifest.json",
        "raw/seoul-rent/2026-02-30/manifest.json",
        "raw/seoul-rent/20261019/manifest.json",
        "raw\\seoul-rent\\2026-10-19\\manifest.json",
        "raw/seoul-rent/2026-10-19/manifest.json\n",
        "",
    ],
)
def test_parse_key_rejects_anything_else(key):
    with pytest.raises(ValueError, match="키"):
        parse_key(key)


def test_dispatch_table_maps_each_source_to_its_loader():
    assert LOADERS == {
        "admdongkor": adm_dong.load_adm_dong,
        "kikmix": kikmix.load_beop_map,
        "seoul-rent": rent.load_rent,
        "sbiz_store": amenity.load_amenity,
        "seoul_bus_stop": amenity.load_bus_stops,
        "hira-hospital": amenity.load_hira,
        "hira-pharmacy": amenity.load_hira,
        "rone-a_2024_00160": rone.load_rates,
        "rone-a_2024_00161": rone.load_rates,
    }


def test_graph_sources_are_known_but_not_loaded_into_the_db():
    assert GRAPH_SOURCES == set(build.SOURCES) | {"national-rail-timetable"}
    assert not GRAPH_SOURCES & LOADERS.keys()


def test_downloads_snapshot_calls_loader_and_cleans_tmp(tmp_path, work, monkeypatch, caplog):
    s3 = FakeS3(_objects(_snapshot(tmp_path / "src")))
    calls = []
    monkeypatch.setitem(LOADERS, "seoul-rent", _recording_loader(calls))
    conn = FakeConn()
    caplog.set_level(logging.INFO, logger=load_handler.__name__)

    summary = load_object(s3, BUCKET, VALID, connect=lambda: conn, tmp_dir=work)

    data_bytes = sum(len(b) for b in DATA.values())
    assert summary == {
        "status": "loaded",
        "source": "seoul-rent",
        "collected": "2026-10-19",
        "files": 2,
        "bytes": data_bytes,
    }
    json.dumps(summary)  # 비동기 호출 결과도 JSON이어야 런타임이 실패로 보지 않는다
    [(used_conn, folder, source, names)] = calls
    assert used_conn is conn and conn.entered and conn.exited
    # 적재기는 load_unit.snapshot에 경로 끝 세 부분을 남기므로 S3와 같은 모양이어야 한다.
    assert folder.parts[-3:] == ("raw", "seoul-rent", "2026-10-19")
    assert (source, names) == ("seoul-rent", sorted(DATA))
    assert s3.downloaded[0] == VALID  # manifest를 먼저 읽고 거기 적힌 파일만 받는다
    assert sorted(s3.downloaded[1:]) == [f"raw/seoul-rent/2026-10-19/{n}" for n in sorted(DATA)]
    assert list(work.iterdir()) == []
    logged = caplog.text
    assert "파일 2개" in logged and "manifest 행 2" in logged and "rows=2" in logged


def test_backfill_uses_contract_stage(tmp_path, work, monkeypatch):
    source = "seoul-rent-backfill-2026-09-2026-10"
    key = f"raw/{source}/2026-10-19/manifest.json"

    folder = _snapshot(tmp_path / "src", source=source)
    s3 = FakeS3(_objects(folder))
    calls = []

    # 실제 DB 적재 대신 어떤 함수가 호출되는지만 기록한다.
    monkeypatch.setattr(rent, "stage_rent_contracts", _recording_loader(calls))
    conn = FakeConn()

    result = load_object(
        s3,
        BUCKET,
        key,
        connect=lambda: conn,
        tmp_dir=work,
    )

    assert result["status"] == "loaded"
    assert result["source"] == source
    assert len(calls) == 1
    assert calls[0][0] is conn
    assert calls[0][2] == source
    assert conn.entered and conn.exited
    assert list(work.iterdir()) == []


@pytest.mark.parametrize(
    "error",
    [
        LoadHeldError("seoul-rent 계약월 2026-08: 행 수 급감"),
        RentLoadError("invalid_share", "형식 오류 비율"),
        psycopg.OperationalError("connection refused"),
    ],
    ids=["held", "rent-invalid", "db-down"],
)
def test_loader_errors_propagate_and_tmp_is_cleaned(tmp_path, work, monkeypatch, error):
    def failing(conn, folder):
        raise error

    monkeypatch.setitem(LOADERS, "seoul-rent", failing)
    s3 = FakeS3(_objects(_snapshot(tmp_path / "src")))
    conn = FakeConn()

    with pytest.raises(type(error)) as info:
        load_object(s3, BUCKET, VALID, connect=lambda: conn, tmp_dir=work)

    assert info.value is error  # 감싸거나 삼키지 않는다 → 호출 실패 → DLQ·알람
    assert conn.exited
    assert list(work.iterdir()) == []


def test_unknown_source_fails_before_download(work):
    s3 = FakeS3({})
    with pytest.raises(ValueError, match="적재기가 없는 출처"):
        load_object(
            s3,
            BUCKET,
            "raw/unknown-src/2026-10-19/manifest.json",
            connect=_no_connect,
            tmp_dir=work,
        )
    assert s3.downloaded == []


def test_graph_source_is_skipped_without_download_or_db(work):
    s3 = FakeS3({})
    key = "raw/seoul-station-master/2026-10-19/manifest.json"

    summary = load_object(s3, BUCKET, key, connect=_no_connect, tmp_dir=work)

    assert summary == {
        "status": "skipped",
        "source": "seoul-station-master",
        "collected": "2026-10-19",
    }
    assert s3.downloaded == []


@pytest.mark.parametrize(
    "prefix",
    ["raw/kikmix/2026-10-19", "raw/seoul-rent/2026-10-20"],
    ids=["other-source", "other-date"],
)
def test_manifest_must_match_its_key(tmp_path, work, monkeypatch, prefix):
    monkeypatch.setitem(LOADERS, "kikmix", _never_load)
    monkeypatch.setitem(LOADERS, "seoul-rent", _never_load)
    moved = {
        f"{prefix}/{key.rsplit('/', 1)[1]}": data
        for key, data in _objects(_snapshot(tmp_path / "src")).items()
    }

    with pytest.raises(ValueError, match="manifest"):
        load_object(
            FakeS3(moved), BUCKET, f"{prefix}/manifest.json", connect=_no_connect, tmp_dir=work
        )
    assert list(work.iterdir()) == []


@pytest.mark.parametrize("files", [{}, [], {"../evil.json": "0" * 64}, {"sub/x.json": "0" * 64}])
def test_manifest_file_list_is_validated_before_download(work, monkeypatch, files):
    monkeypatch.setitem(LOADERS, "seoul-rent", _never_load)
    manifest = {"source": "seoul-rent", "collected": "2026-10-19", "row_count": 0, "files": files}
    s3 = FakeS3({VALID: json.dumps(manifest).encode()})

    with pytest.raises(ValueError, match="파일"):
        load_object(s3, BUCKET, VALID, connect=_no_connect, tmp_dir=work)

    assert s3.downloaded == [VALID]
    assert list(work.iterdir()) == []


def test_missing_data_file_fails_and_cleans_tmp(tmp_path, work, monkeypatch):
    """manifest가 데이터보다 먼저 올라가면(순서 위반) 숨기지 않고 실패한다."""
    monkeypatch.setitem(LOADERS, "seoul-rent", _never_load)
    objects = _objects(_snapshot(tmp_path / "src"))
    del objects["raw/seoul-rent/2026-10-19/2026-09_1.json"]

    missing = f"s3://{BUCKET}/raw/seoul-rent/2026-10-19/2026-09_1.json"
    with pytest.raises(RuntimeError, match=re.escape(missing)) as info:
        load_object(FakeS3(objects), BUCKET, VALID, connect=_no_connect, tmp_dir=work)
    # 원래 오류(실제로는 boto3 ClientError)를 원인으로 잇는다.
    assert isinstance(info.value.__cause__, FileNotFoundError)
    assert list(work.iterdir()) == []


@pytest.mark.parametrize("body", [b"[]", b'"manifest"', b"3"])
def test_manifest_that_is_not_a_json_object_is_rejected(work, monkeypatch, body):
    monkeypatch.setitem(LOADERS, "seoul-rent", _never_load)

    with pytest.raises(ValueError, match="JSON 객체"):
        load_object(FakeS3({VALID: body}), BUCKET, VALID, connect=_no_connect, tmp_dir=work)
    assert list(work.iterdir()) == []


@pytest.fixture
def root_logger():
    root = logging.getLogger()
    old = root.level
    root.setLevel(logging.WARNING)
    yield root
    root.setLevel(old)


def test_handler_decodes_key_and_returns_json(tmp_path, work, monkeypatch, root_logger):
    s3 = FakeS3(_objects(_snapshot(tmp_path / "src")))
    calls = []
    monkeypatch.setitem(LOADERS, "seoul-rent", _recording_loader(calls))
    monkeypatch.setattr(boto3, "client", lambda service: s3 if service == "s3" else None)
    monkeypatch.setattr(load_handler, "_connect", FakeConn)
    monkeypatch.setattr(tempfile, "tempdir", str(work))

    result = load_handler.handler(_event(VALID), None)

    assert json.loads(json.dumps(result)) == [
        {
            "status": "loaded",
            "source": "seoul-rent",
            "collected": "2026-10-19",
            "files": 2,
            "bytes": sum(len(b) for b in DATA.values()),
        }
    ]
    assert len(calls) == 1
    assert list(work.iterdir()) == []
    assert root_logger.level == logging.INFO  # Lambda 기본(WARNING)이면 행 수 로그가 안 보인다


def test_handler_url_decodes_the_key_before_loading(tmp_path, work, monkeypatch, root_logger):
    """S3 알림의 키는 URL 인코딩돼 온다. 풀지 않으면 정상 스냅샷을 다른 출처로 읽고 거부한다."""
    s3 = FakeS3(_objects(_snapshot(tmp_path / "src")))
    calls = []
    monkeypatch.setitem(LOADERS, "seoul-rent", _recording_loader(calls))
    monkeypatch.setattr(boto3, "client", lambda service: s3)
    monkeypatch.setattr(load_handler, "_connect", FakeConn)
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    encoded = "raw/seoul%2Drent/2026%2D10%2D19/manifest.json"
    event = {"Records": [{"s3": {"bucket": {"name": BUCKET}, "object": {"key": encoded}}}]}

    [summary] = load_handler.handler(event, None)

    assert (summary["status"], summary["source"]) == ("loaded", "seoul-rent")
    assert s3.downloaded[0] == VALID


@pytest.mark.parametrize(
    "raw_key",
    ["raw/%2E%2E/2026-10-19/manifest.json", "raw%2Fseoul-rent%2F..%2Fx/2026-10-19/manifest.json"],
)
def test_handler_rejects_url_encoded_traversal(monkeypatch, root_logger, raw_key):
    s3 = FakeS3({})
    monkeypatch.setattr(boto3, "client", lambda service: s3)
    event = {"Records": [{"s3": {"bucket": {"name": BUCKET}, "object": {"key": raw_key}}}]}

    with pytest.raises(ValueError, match="키"):
        load_handler.handler(event, None)
    assert s3.downloaded == []


def test_handler_rejects_events_from_another_bucket(monkeypatch, root_logger):
    """같은 계정의 다른 버킷 이벤트로 운영 테이블을 적재하지 않는다."""
    s3 = FakeS3({})
    monkeypatch.setattr(boto3, "client", lambda service: s3)
    event = {"Records": [{"s3": {"bucket": {"name": "other-bucket"}, "object": {"key": VALID}}}]}

    with pytest.raises(ValueError, match="버킷"):
        load_handler.handler(event, None)
    assert s3.downloaded == []


def test_handler_fails_closed_without_bucket_setting(monkeypatch, root_logger):
    s3 = FakeS3({})
    monkeypatch.setattr(boto3, "client", lambda service: s3)
    monkeypatch.delenv("SARI_DATA_BUCKET")

    with pytest.raises(ValueError, match="SARI_DATA_BUCKET"):
        load_handler.handler(_event(VALID), None)
    assert s3.downloaded == []


@pytest.mark.parametrize("event", [{}, {"Records": []}])
def test_handler_rejects_event_without_records(monkeypatch, root_logger, event):
    monkeypatch.setattr(boto3, "client", lambda service: FakeS3({}))
    with pytest.raises(ValueError, match="Records"):
        load_handler.handler(event, None)


# S3: 첫 적재에 0행 카테고리가 있으면 멈춘다. 그래서 6개 카테고리를 하나씩 넣는다.
SBIZ_ROWS = [
    ["s1", "편의점A", "G20405", "126.98", "37.58"],
    ["s2", "카페B", "I21201", "127.00", "37.58"],
    ["s7", "식당C", "I20101", "127.02", "37.58"],
    ["s3", "마트D", "G20404", "126.99", "37.58"],
    ["s4", "의원E", "Q10201", "127.01", "37.58"],
    ["s5", "약국F", "G21501", "127.01", "37.57"],
]


def test_end_to_end_amenity_snapshot_loads_as_loader_role(migrated_db, tmp_path, work, monkeypatch):
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        ensure_login_role(conn, "sari_loader", "sari_write", "test-only-password")
    folder = snapshot(tmp_path / "src", amenity.SBIZ_SOURCE, "seoul.csv", sbiz_csv(SBIZ_ROWS))
    loader_dsn = make_conninfo(migrated_db, user="sari_loader", password="test-only-password")
    monkeypatch.setenv("DATABASE_URL", loader_dsn)

    summary = load_object(
        FakeS3(_objects(folder)), BUCKET, "raw/sbiz_store/2026-10-19/manifest.json", tmp_dir=work
    )

    assert summary["status"] == "loaded"
    with psycopg.connect(migrated_db) as conn:
        units = conn.execute(
            "SELECT unit, row_count, snapshot FROM load_unit"
            " WHERE source = 'sbiz_store' AND row_count > 0 ORDER BY unit"
        ).fetchall()
    snap = "raw/sbiz_store/2026-10-19"
    assert units == [(c, 1, snap) for c in sorted(amenity.CATEGORIES)]
    assert list(work.iterdir()) == []


def test_handler_dispatches_rent_verification(monkeypatch):
    calls = []

    def verify(month):
        calls.append(month)
        return {
            "status": "verified",
            "month": month,
            "row_count": 25690,
        }

    monkeypatch.setattr(load_handler, "verify_rent_contracts", verify)

    result = load_handler.handler(
        {
            "action": "verify_rent_contracts",
            "month": "2026-09",
        },
        None,
    )

    assert calls == ["2026-09"]
    assert result == {
        "status": "verified",
        "month": "2026-09",
        "row_count": 25690,
    }


def test_handler_dispatches_rent_stats_refresh(monkeypatch):
    calls = []

    def refresh(as_of):
        calls.append(as_of)
        return {
            "status": "refreshed",
            "as_of": as_of.isoformat(),
        }

    monkeypatch.setattr(load_handler, "refresh_rent_statistics", refresh)

    result = load_handler.handler(
        {
            "action": "refresh_rent_stats",
            "as_of": "2026-11-28",
        },
        None,
    )

    assert calls == [date(2026, 11, 28)]
    assert result == {
        "status": "refreshed",
        "as_of": "2026-11-28",
    }


@pytest.mark.parametrize(
    "event",
    [
        {"action": "unknown"},
        {"action": "verify_rent_contracts"},
        {
            "action": "verify_rent_contracts",
            "month": "2026-13",
        },
        {
            "action": "verify_rent_contracts",
            "month": "2026-9",
        },
        {
            "action": "verify_rent_contracts",
            "month": "2026-09",
            "sql": "SELECT 1",
        },
        {"action": "refresh_rent_stats"},
        {
            "action": "refresh_rent_stats",
            "as_of": "2026-02-30",
        },
        {
            "action": "refresh_rent_stats",
            "as_of": "2026-11-28",
            "window_months": 1,
        },
        {
            "action": "verify_rent_contracts",
            "month": "2026-09",
            "Records": [],
        },
    ],
)
def test_handler_rejects_invalid_internal_action(monkeypatch, event):
    monkeypatch.setattr(load_handler, "_connect", _no_connect)

    with pytest.raises(ValueError):
        load_handler.handler(event, None)


def test_verify_rent_contracts_with_real_db(migrated_db, tmp_path, monkeypatch):
    from tests.test_rent_stage import make_snapshot

    folder = make_snapshot(tmp_path)

    with psycopg.connect(migrated_db) as conn:
        rent.stage_rent_contracts(conn, folder)

        expected_count, expected_checksum = conn.execute(
            rent._MONTH_CHECKSUM, ("2026-09",)
        ).fetchone()

        ensure_login_role(
            conn,
            "sari_loader",
            "sari_write",
            "test-only-password",
        )

    loader_dsn = make_conninfo(
        migrated_db,
        user="sari_loader",
        password="test-only-password",
    )

    monkeypatch.setenv("DATABASE_URL", loader_dsn)

    event = {
        "action": "verify_rent_contracts",
        "month": "2026-09",
    }

    first = load_handler.handler(event, None)

    assert first["status"] == "verified"
    assert first["month"] == "2026-09"
    assert first["row_count"] == expected_count == 1
    assert first["checksum"] == expected_checksum
    assert first["recorded_row_count"] == expected_count
    assert first["recorded_checksum"] == expected_checksum
    assert first["matches_load_unit"] is True

    assert first["snapshot"] == ("raw/seoul-rent-backfill-2026-09-2026-10/2026-11-23")

    assert re.fullmatch(r"[0-9a-f]{64}", first["content_sha256"])

    with psycopg.connect(migrated_db) as conn:
        rent.stage_rent_contracts(conn, folder)

    second = load_handler.handler(event, None)

    assert first == second

    # Lambda 응답으로 직렬화할 수 있는지도 확인한다.
    json.dumps(second)


def test_verify_rent_contracts_without_loaded_month(migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", migrated_db)

    result = load_handler.handler(
        {
            "action": "verify_rent_contracts",
            "month": "2026-09",
        },
        None,
    )

    assert result["status"] == "missing_load_unit"
    assert result["row_count"] == 0
    assert result["recorded_row_count"] is None
    assert result["recorded_checksum"] is None
    assert result["snapshot"] is None
    assert result["matches_load_unit"] is False


def test_verify_rent_contracts_detects_record_mismatch(migrated_db, tmp_path, monkeypatch):
    from tests.test_rent_stage import make_snapshot

    folder = make_snapshot(tmp_path)

    with psycopg.connect(migrated_db) as conn:
        rent.stage_rent_contracts(conn, folder)

        conn.execute("""
            UPDATE load_unit
            SET checksum = 'incorrect-checksum'
            WHERE source = 'seoul-rent'
              AND unit = '2026-09'
        """)

    monkeypatch.setenv("DATABASE_URL", migrated_db)

    result = load_handler.handler(
        {
            "action": "verify_rent_contracts",
            "month": "2026-09",
        },
        None,
    )

    assert result["status"] == "mismatch"
    assert result["row_count"] == 1
    assert result["recorded_row_count"] == 1
    assert result["recorded_checksum"] == "incorrect-checksum"
    assert result["checksum"] != result["recorded_checksum"]
    assert result["matches_load_unit"] is False


def _seed_rent_refresh_data(conn, tmp_path):
    """운영 통계 정책과 동일하게 427개 동과 12개월 계약을 준비한다."""
    from sari.data.rent_clean import parse_row
    from tests.test_rent_load import (
        PRIOR_MONTHS,
        _boundary_rows,
        _seed_dongs,
        _snapshot,
        contract,
    )

    _seed_dongs(conn)

    # 기존 3개 테스트 행정동에 가상 행정동 424개를 추가한다.
    conn.execute("""
        INSERT INTO adm_dong (
            adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name,
            geom, rep_point, code_base_date
        )
        SELECT
            '11140' || lpad(i::text, 3, '0') || '00',
            '11140' || lpad(i::text, 3, '0'),
            '11140',
            '중구',
            '테스트동' || i::text,
            ST_Multi(
                ST_MakeEnvelope(
                    127.0, 37.5, 127.009, 37.51, 4326
                )
            ),
            ST_SetSRID(
                ST_MakePoint(127.005, 37.505), 4326
            ),
            '2026-07-01'
        FROM generate_series(1, 424) AS g(i)
        WHERE i <> 520
    """)

    conn.execute("""
        INSERT INTO adm_beop_map (
            adm_cd10, beop_cd10, beop_name, code_base_date
        )
        SELECT adm_cd10, '1114010300', 'Z동', '2026-07-01'
        FROM adm_dong
        WHERE dong_name LIKE '테스트동%'
    """)

    for month in PRIOR_MONTHS:
        if month < "2025-10":
            continue

        raw = contract(
            "1114010300",
            f"{month.replace('-', '')}15",
            0,
            30000,
            BLDG_NM="prior",
        )

        rent._replace_month(
            conn,
            month,
            [parse_row(raw)],
            "prior",
        )

    folder = _snapshot(
        tmp_path,
        _boundary_rows(),
        collected=date(2026, 11, 28),
    )

    rent.stage_rent_contracts(conn, folder)

    assert conn.execute("SELECT count(*) FROM adm_dong").fetchone()[0] == 427

    assert (
        conn.execute(
            "SELECT count(*) FROM load_unit WHERE source = %s",
            (rent.SOURCE,),
        ).fetchone()[0]
        == 12
    )


def test_refresh_rent_statistics_with_real_db(migrated_db, tmp_path, monkeypatch):
    with psycopg.connect(migrated_db) as conn:
        _seed_rent_refresh_data(conn, tmp_path)

        ensure_login_role(
            conn,
            "sari_loader",
            "sari_write",
            "test-only-password",
        )

        contracts_before = conn.execute("""
            SELECT *
            FROM rent_contract
            ORDER BY natural_key
        """).fetchall()

        units_before = conn.execute("""
            SELECT *
            FROM load_unit
            ORDER BY source, unit
        """).fetchall()

    loader_dsn = make_conninfo(
        migrated_db,
        user="sari_loader",
        password="test-only-password",
    )

    monkeypatch.setenv("DATABASE_URL", loader_dsn)

    event = {
        "action": "refresh_rent_stats",
        "as_of": "2026-11-28",
    }

    first = load_handler.handler(event, None)

    assert first["status"] == "refreshed"
    assert first["as_of"] == "2026-11-28"
    assert first["period_start"] == "2025-10-01"
    assert first["period_end"] == "2026-09-30"

    json.dumps(first)

    with psycopg.connect(migrated_db) as conn:
        stats_before = conn.execute("""
            SELECT *
            FROM rent_stats
            ORDER BY adm_cd10, type_mask, area_band
        """).fetchall()

        all_type_count = conn.execute("""
            SELECT count(*)
            FROM rent_stats
            WHERE type_mask = 15
        """).fetchone()[0]

    assert all_type_count == 427 * 3
    assert sum(first["levels"].values()) == len(stats_before)

    second = load_handler.handler(event, None)

    assert first == second

    with psycopg.connect(migrated_db) as conn:
        stats_after = conn.execute("""
            SELECT *
            FROM rent_stats
            ORDER BY adm_cd10, type_mask, area_band
        """).fetchall()

        contracts_after = conn.execute("""
            SELECT *
            FROM rent_contract
            ORDER BY natural_key
        """).fetchall()

        units_after = conn.execute("""
            SELECT *
            FROM load_unit
            ORDER BY source, unit
        """).fetchall()

    # 통계 생성 시각(computed_at)을 제외하면 통계는 동일해야 한다.
    assert [row[:-1] for row in stats_before] == [row[:-1] for row in stats_after]

    assert contracts_before == contracts_after
    assert units_before == units_after

    with pytest.raises(RentLoadError, match="운영 통계 기간을 과거로 변경할 수 없다") as exc:
        load_handler.handler({**event, "as_of": "2026-10-28"}, None)
    assert exc.value.code == "stale_stats_period"


def test_refresh_rent_statistics_preserves_existing_stats_on_failure(
    migrated_db, tmp_path, monkeypatch
):
    with psycopg.connect(migrated_db) as conn:
        _seed_rent_refresh_data(conn, tmp_path)

    monkeypatch.setenv("DATABASE_URL", migrated_db)

    event = {
        "action": "refresh_rent_stats",
        "as_of": "2026-11-28",
    }

    load_handler.handler(event, None)

    with psycopg.connect(migrated_db) as conn:
        stats_before = conn.execute("""
            SELECT *
            FROM rent_stats
            ORDER BY adm_cd10, type_mask, area_band
        """).fetchall()

        # 한 계약월의 적재가 누락된 상황을 재현한다.
        conn.execute(
            """
            DELETE FROM load_unit
            WHERE source = %s AND unit = '2025-10'
        """,
            (rent.SOURCE,),
        )

        conn.execute("""
            DELETE FROM rent_contract
            WHERE contract_month = '2025-10'
        """)

    assert stats_before

    with pytest.raises(RentLoadError) as exc:
        load_handler.handler(event, None)

    assert exc.value.code == "missing_months"
    assert "2025-10" in str(exc.value)

    with psycopg.connect(migrated_db) as conn:
        stats_after = conn.execute("""
            SELECT *
            FROM rent_stats
            ORDER BY adm_cd10, type_mask, area_band
        """).fetchall()

    assert stats_before == stats_after


def test_skip_national_timetable_without_database():
    s3 = Mock()
    connect = Mock()

    result = load_object(
        s3,
        "test-bucket",
        "raw/national-rail-timetable/2026-11-27/manifest.json",
        connect=connect,
    )

    assert result == {
        "status": "skipped",
        "source": "national-rail-timetable",
        "collected": "2026-11-27",
    }

    s3.download_file.assert_not_called()
    connect.assert_not_called()


@pytest.mark.parametrize(
    ("actual", "recorded", "expected_status", "expected_match"),
    [
        (
            (10, "abc"),
            (10, "abc", "snapshot"),
            "verified",
            True,
        ),
        (
            (0, None),
            None,
            "missing_load_unit",
            False,
        ),
        (
            (10, "abc"),
            None,
            "missing_load_unit",
            False,
        ),
        (
            (10, "abc"),
            (9, "abc", "snapshot"),
            "mismatch",
            False,
        ),
        (
            (10, "abc"),
            (10, "different", "snapshot"),
            "mismatch",
            False,
        ),
    ],
)
def test_verify_rent_contract_status(
    monkeypatch,
    actual,
    recorded,
    expected_status,
    expected_match,
):
    conn = MagicMock()
    conn.__enter__.return_value = conn

    conn.execute.side_effect = [
        Mock(),
        Mock(fetchone=Mock(return_value=actual)),
        Mock(fetchone=Mock(return_value=recorded)),
        [],
    ]

    monkeypatch.setattr(load_handler, "_connect", lambda: conn)

    result = load_handler.verify_rent_contracts("2026-09")

    assert result["status"] == expected_status
    assert result["matches_load_unit"] is expected_match
    assert result["row_count"] == actual[0]
    assert result["checksum"] == actual[1]


# S10a 안전시설 승인 스냅샷 통합 테스트

SAFETY_GU_CODES = (
    "11110",
    "11140",
    "11170",
    "11200",
    "11215",
    "11230",
    "11260",
    "11290",
    "11305",
    "11320",
    "11350",
    "11380",
    "11410",
    "11440",
    "11470",
    "11500",
    "11530",
    "11545",
    "11560",
    "11590",
    "11620",
    "11650",
    "11680",
    "11710",
    "11740",
)

SAFETY_COLLECTED = date(2026, 11, 30)


def _seed_safety_dongs(conn):
    """25개 구와 겹치지 않는 가상 행정동 427개를 생성한다."""

    conn.execute(
        """
        WITH points AS (
            SELECT
                g.code,
                d.j,
                126.80 + g.i * 0.01 AS lon,
                37.43 + d.j * 0.01 AS lat
            FROM unnest(%s::text[])
                WITH ORDINALITY AS g(code, i)
            CROSS JOIN LATERAL generate_series(
                1,
                CASE WHEN g.i <= 2 THEN 18 ELSE 17 END
            ) AS d(j)
        )
        INSERT INTO adm_dong (
            adm_cd10,
            adm_cd8,
            sgg_cd5,
            gu_name,
            dong_name,
            geom,
            rep_point,
            code_base_date
        )
        SELECT
            code || lpad(j::text, 3, '0') || '00',
            code || lpad(j::text, 3, '0'),
            code,
            '테스트구' || code,
            '테스트동' || j::text,
            ST_Multi(ST_MakeEnvelope(
                lon - 0.003,
                lat - 0.003,
                lon + 0.003,
                lat + 0.003,
                4326
            )),
            ST_SetSRID(ST_MakePoint(lon, lat), 4326),
            '2026-07-01'
        FROM points
        """,
        (list(SAFETY_GU_CODES),),
    )

    assert conn.execute("SELECT count(*) FROM adm_dong").fetchone()[0] == 427

    assert conn.execute("SELECT count(DISTINCT sgg_cd5) FROM adm_dong").fetchone()[0] == 25


def _safety_reference_csv(source, rows):
    """테스트용 공식 CSV 대응 자료를 생성한다."""

    mapping = safety.REFERENCE_FIELDS[source]

    output = io.StringIO(newline="")

    writer = csv.DictWriter(
        output,
        fieldnames=list(mapping),
    )

    writer.writeheader()

    for row in rows:
        writer.writerow({header: row[field] for header, field in mapping.items()})

    return output.getvalue().encode("cp949")


def _make_safety_objects(
    root,
    collected=SAFETY_COLLECTED,
    *,
    version="A",
    camera_count="3",
    cctv_per_gu=None,
    integrated_districts=0,
):
    """가상의 API 원본과 승인 스냅샷을 S3 객체로 구성한다."""

    objects = {}
    approvals = {}
    references = {}

    for source in safety.SOURCES:
        files = {}
        all_rows = []

        for i, district in enumerate(
            sorted(safety.DISTRICT_CODES),
            start=1,
        ):
            ids = [1]

            if source == safety.CCTV_SOURCE:
                if cctv_per_gu is not None:
                    ids = list(range(1, cctv_per_gu + 1))
                elif i == 1:
                    ids = [1, 2, 4] if version == "A" else [1, 3, 4]

                elif i == 2:
                    ids = [6, 7, 9] if version == "A" else [6, 8, 9]

            rows = []

            for number in ids:
                row = {field: "" for field in safety.REFERENCE_FIELDS[source].values()}

                row.update(
                    {
                        "OPN_ATMY_GRP_CD": district,
                        "MNG_INST_NM": f"테스트기관-{district}",
                        "MNG_NO": f"{district}-{number}",
                        "LCTN_ROAD_NM_ADDR": (f"서울특별시 테스트로 {number}"),
                        "WGS84_LAT": "37.44",
                        "WGS84_LOT": f"{126.80 + i * 0.01:.6f}",
                        "DAT_CRTR_YMD": "2026-11-27",
                    }
                )

                if source == safety.CCTV_SOURCE:
                    row.update(
                        {
                            "INSTL_PRPS_SE_NM": "생활방범",
                            "CAM_CNTOM": camera_count,
                            "INSTL_YM": "2024-12",
                        }
                    )

                else:
                    row.update(
                        {
                            "SFTY_EMRGNCBLL_MNG_NO": (f"BELL-{district}-{number}"),
                            "INSTL_PRPS": "방범용",
                            "LAST_CHCK_RSLT_SE": "Y",
                        }
                    )

                rows.append(row)
                all_rows.append(row)

            files[f"{district}_0001.json"] = json.dumps(
                {
                    "response": {
                        "header": {
                            "resultCode": "0",
                        },
                        "body": {
                            "pageNo": 1,
                            "totalCount": len(rows),
                            "items": {
                                "item": rows,
                            },
                        },
                    },
                },
                ensure_ascii=False,
            ).encode()

        folder = write_snapshot(
            root,
            source,
            collected,
            files,
            source_url="https://example.test",
            base_date="2026-11-27",
            row_count=len(all_rows),
        )

        objects.update(_objects(folder))

        reference = _safety_reference_csv(source, all_rows)

        references[safety.REFERENCE_FILES[source]] = reference

        approvals[source] = {
            "collected": collected.isoformat(),
            "source_version": f"synthetic-test-{version}",
            "reference_evidence": "synthetic test reference",
            "coordinate_evidence": "synthetic test coordinate",
            "reference_sha256": hashlib.sha256(reference).hexdigest(),
            "allowed_purposes": sorted(
                safety.CCTV_PURPOSES if source == safety.CCTV_SOURCE else safety.BELL_PURPOSES
            ),
        }

    integrated = []
    for district in sorted(safety.DISTRICT_CODES)[:integrated_districts]:
        source_id = json.dumps(
            [district, f"테스트기관-{district}", f"{district}-1"],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        integrated.append(dict(cctv_id=source_id, bell_id=source_id, evidence="synthetic match"))

    approval = {
        "sources": approvals,
        "integrated_facilities": integrated,
        "reviewed_districts": {},
    }

    release_folder = write_snapshot(
        root,
        safety.RELEASE_SOURCE,
        collected,
        {
            "approval.json": json.dumps(
                approval,
                ensure_ascii=False,
            ).encode(),
            **references,
        },
        source_url="https://example.test",
        base_date=collected.isoformat(),
        row_count=1,
    )

    objects.update(_objects(release_folder))

    key = f"raw/{safety.RELEASE_SOURCE}/{collected.isoformat()}/manifest.json"

    return objects, key


def _safety_snapshot_files(objects, source, collected=SAFETY_COLLECTED):
    prefix = f"raw/{source}/{collected.isoformat()}/"

    return {
        key.removeprefix(prefix): value
        for key, value in objects.items()
        if key.startswith(prefix) and not key.endswith("/manifest.json")
    }


def _rewrite_safety_snapshot(
    root,
    objects,
    source,
    files,
    collected=SAFETY_COLLECTED,
):
    """변경된 데이터에 맞는 manifest를 다시 생성한다."""

    prefix = f"raw/{source}/{collected.isoformat()}/"

    manifest = json.loads(objects[prefix + "manifest.json"])

    folder = write_snapshot(
        root,
        source,
        collected,
        files,
        source_url="https://example.test",
        base_date=manifest["base_date"],
        row_count=manifest["row_count"],
    )

    for key in list(objects):
        if key.startswith(prefix):
            del objects[key]

    objects.update(_objects(folder))


@pytest.mark.parametrize("source", safety.SOURCES)
def test_safety_raw_waits_for_approval(source, work):
    s3 = FakeS3({})

    key = f"raw/{source}/{SAFETY_COLLECTED.isoformat()}/manifest.json"

    result = load_object(
        s3,
        BUCKET,
        key,
        connect=_no_connect,
        tmp_dir=work,
    )

    assert result["status"] == "awaiting_approval"
    assert result["source"] == source

    assert s3.downloaded == []
    assert list(work.iterdir()) == []


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("missing_csv", "승인 스냅샷 파일 구성"),
        ("missing_evidence", "검증 근거"),
        ("wrong_purpose", "정해진 방범 목적"),
        ("mixed_version", "원천 ID 집합"),
    ],
)
def test_safety_release_rejects_invalid_reference(tmp_path, work, case, message):
    objects, key = _make_safety_objects(tmp_path / "original")

    if case == "missing_csv":
        files = _safety_snapshot_files(
            objects,
            safety.RELEASE_SOURCE,
        )

        del files[safety.REFERENCE_FILES[safety.BELL_SOURCE]]

        _rewrite_safety_snapshot(
            tmp_path / "changed",
            objects,
            safety.RELEASE_SOURCE,
            files,
        )

    elif case in {"missing_evidence", "wrong_purpose"}:
        files = _safety_snapshot_files(
            objects,
            safety.RELEASE_SOURCE,
        )

        approval = json.loads(files["approval.json"])

        bell = approval["sources"][safety.BELL_SOURCE]
        if case == "missing_evidence":
            del bell["coordinate_evidence"]
        else:
            bell["allowed_purposes"].append("기타")

        files["approval.json"] = json.dumps(approval).encode()

        _rewrite_safety_snapshot(
            tmp_path / "changed",
            objects,
            safety.RELEASE_SOURCE,
            files,
        )

    else:
        alternate, _ = _make_safety_objects(
            tmp_path / "alternate",
            version="B",
        )

        files = _safety_snapshot_files(
            objects,
            safety.CCTV_SOURCE,
        )

        alternate_files = _safety_snapshot_files(
            alternate,
            safety.CCTV_SOURCE,
        )

        # 첫 번째 구는 A 버전 [1, 2, 4],
        # 두 번째 구는 B 버전 [6, 8, 9]로 혼합한다.
        #
        # 전체 행 수·유일성·최소 및 최대 ID는 유지된다.
        second_district = sorted(safety.DISTRICT_CODES)[1]

        filename = f"{second_district}_0001.json"

        files[filename] = alternate_files[filename]

        # manifest 자체는 정상이어도 공식 참조 CSV와
        # 원천 ID 집합이 달라 반드시 거부해야 한다.
        _rewrite_safety_snapshot(
            tmp_path / "mixed",
            objects,
            safety.CCTV_SOURCE,
            files,
        )

    conn = FakeConn()

    with pytest.raises(ValueError, match=message):
        _load_authorized_safety_fixture(
            FakeS3(objects),
            BUCKET,
            key,
            connect=lambda: conn,
            tmp_dir=work,
        )

    if case == "missing_csv":
        assert not conn.entered
    else:
        assert conn.entered
        assert conn.exited

    assert list(work.iterdir()) == []


def _safety_loader_dsn(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        _seed_safety_dongs(conn)

        ensure_login_role(
            conn,
            "sari_loader",
            "sari_write",
            "test-only-password",
        )

    return make_conninfo(
        migrated_db,
        user="sari_loader",
        password="test-only-password",
    )


def _load_authorized_safety_fixture(s3, bucket, key, **kwargs):
    digest = hashlib.sha256(s3.objects[key]).hexdigest()
    return load_handler.load_safety_release(
        s3, bucket, key, approved_manifest_sha256=digest, **kwargs
    )


def test_safety_release_waits_for_configured_digest(work, monkeypatch):
    monkeypatch.delenv("SARI_APPROVED_SAFETY_RELEASE_SHA256", raising=False)
    key = f"raw/{safety.RELEASE_SOURCE}/{SAFETY_COLLECTED.isoformat()}/manifest.json"
    s3 = FakeS3({})
    result = load_object(s3, BUCKET, key, connect=_no_connect, tmp_dir=work)
    assert result["status"] == "awaiting_approval"
    assert s3.downloaded == []


def test_safety_release_other_digest_stops_after_manifest(tmp_path, work, monkeypatch):
    objects, key = _make_safety_objects(tmp_path / "original")
    monkeypatch.setenv("SARI_APPROVED_SAFETY_RELEASE_SHA256", "0" * 64)
    s3 = FakeS3(objects)
    with pytest.raises(ValueError, match="발행 manifest의 SHA-256"):
        load_object(s3, BUCKET, key, connect=_no_connect, tmp_dir=work)
    assert s3.downloaded == [key]


def test_safety_release_end_to_end(migrated_db, tmp_path, work, monkeypatch):
    loader_dsn = _safety_loader_dsn(migrated_db)

    monkeypatch.setenv("DATABASE_URL", loader_dsn)

    objects, key = _make_safety_objects(tmp_path / "src")
    digest = hashlib.sha256(objects[key]).hexdigest()
    monkeypatch.setenv("SARI_APPROVED_SAFETY_RELEASE_SHA256", digest)

    first = load_object(
        FakeS3(objects),
        BUCKET,
        key,
        tmp_dir=work,
    )

    assert first["status"] == "loaded"
    assert first["source"] == safety.RELEASE_SOURCE
    assert first["cctv_count"] == 29
    assert first["bell_count"] == 25
    assert first["dong_count"] == 427
    assert first["null_dongs"] == []

    json.dumps(first)

    with psycopg.connect(migrated_db) as conn:
        scores_before = conn.execute("""
            SELECT
                adm_cd10,
                safety_score,
                facility_counts,
                inputs_version
            FROM dong_safety_score
            ORDER BY adm_cd10
        """).fetchall()

        assert len(scores_before) == 427

        assert all(row[1] is not None and 0 <= row[1] <= 100 for row in scores_before)

        units = conn.execute(
            """
            SELECT source, unit, row_count, checksum
            FROM load_unit
            WHERE source IN (%s, %s)
            ORDER BY source
        """,
            safety.SOURCES,
        ).fetchall()

    assert units == sorted(
        [
            (
                safety.CCTV_SOURCE,
                "cctv",
                29,
                first["cctv_checksum"],
            ),
            (
                safety.BELL_SOURCE,
                "bell",
                25,
                first["bell_checksum"],
            ),
        ]
    )

    # 타 원천의 점이 같은 대표점에 있어도 재발행 결과와 동 대체값은 같아야 한다.
    with psycopg.connect(migrated_db) as conn:
        conn.execute("""
            INSERT INTO safety_facility(source,source_id,kind,purpose,geom,base_date)
            SELECT 'other','extra','bell','fixture',rep_point,CURRENT_DATE
            FROM adm_dong ORDER BY adm_cd10 LIMIT 1
        """)

    second = load_object(
        FakeS3(objects),
        BUCKET,
        key,
        tmp_dir=work,
    )

    assert first == second

    with psycopg.connect(migrated_db) as conn:
        scores_after = conn.execute("""
            SELECT
                adm_cd10,
                safety_score,
                facility_counts,
                inputs_version
            FROM dong_safety_score
            ORDER BY adm_cd10
        """).fetchall()

        facility_count = conn.execute(
            "SELECT count(*) FROM safety_facility WHERE source = ANY(%s)", (list(safety.SOURCES),)
        ).fetchone()[0]

    assert scores_before == scores_after
    assert facility_count == 54

    assert list(work.iterdir()) == []


def _safety_database_state(conn):
    return (
        conn.execute("""
            SELECT *
            FROM safety_facility
            ORDER BY source, source_id
        """).fetchall(),
        conn.execute("""
            SELECT *
            FROM dong_safety_score
            ORDER BY adm_cd10
        """).fetchall(),
        conn.execute(
            """
            SELECT *
            FROM load_unit
            WHERE source IN (%s, %s)
            ORDER BY source, unit
        """,
            safety.SOURCES,
        ).fetchall(),
        conn.execute("SELECT * FROM safety_release ORDER BY collected").fetchall(),
    )


@pytest.mark.parametrize("integrated_districts", [13, 25])
def test_safety_coverage_uses_pre_merge_counts(
    migrated_db, tmp_path, work, monkeypatch, integrated_districts
):
    monkeypatch.setenv("DATABASE_URL", _safety_loader_dsn(migrated_db))
    objects, key = _make_safety_objects(
        tmp_path, cctv_per_gu=1, integrated_districts=integrated_districts
    )

    result = _load_authorized_safety_fixture(FakeS3(objects), BUCKET, key, tmp_dir=work)

    assert result["cctv_count"] == 25 - integrated_districts
    assert result["bell_count"] == 25
    assert result["null_dongs"] == []
    with psycopg.connect(migrated_db) as conn:
        assert conn.execute("""
            SELECT cctv_count_before_merge, bell_count_before_merge FROM safety_release
        """).fetchone() == (25, 25)
        assert conn.execute(
            "SELECT facility_counts FROM dong_safety_score WHERE adm_cd10 = %s",
            (f"{SAFETY_GU_CODES[0]}00100",),
        ).fetchone()[0] == {"cctv": 0, "bell": 1}


def test_safety_drop_guard_uses_pre_merge_counts(migrated_db, tmp_path, work, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", _safety_loader_dsn(migrated_db))
    original, original_key = _make_safety_objects(
        tmp_path / "original", cctv_per_gu=3, integrated_districts=25
    )
    first = _load_authorized_safety_fixture(FakeS3(original), BUCKET, original_key, tmp_dir=work)
    assert first["cctv_count"] == 50  # 병합 전 75개
    with psycopg.connect(migrated_db) as conn:
        before = _safety_database_state(conn)

    updated, updated_key = _make_safety_objects(
        tmp_path / "updated", collected=date(2026, 12, 1), cctv_per_gu=1
    )
    with pytest.raises(LoadHeldError, match="cctv 75 → 25"):
        _load_authorized_safety_fixture(FakeS3(updated), BUCKET, updated_key, tmp_dir=work)

    with psycopg.connect(migrated_db) as conn:
        assert _safety_database_state(conn) == before


def test_safety_rejects_older_release_with_same_raw_snapshots(
    migrated_db, tmp_path, work, monkeypatch
):
    monkeypatch.setenv("DATABASE_URL", _safety_loader_dsn(migrated_db))
    objects, original_key = _make_safety_objects(tmp_path / "original")
    _load_authorized_safety_fixture(FakeS3(objects), BUCKET, original_key, tmp_dir=work)

    files = _safety_snapshot_files(objects, safety.RELEASE_SOURCE)
    approval = json.loads(files["approval.json"])
    gu = SAFETY_GU_CODES[0]
    approval["reviewed_districts"][gu] = ["unknown", "synthetic coverage review"]
    files["approval.json"] = json.dumps(approval).encode()
    newer_day = date(2026, 12, 1)
    newer_folder = write_snapshot(
        tmp_path / "updated",
        safety.RELEASE_SOURCE,
        newer_day,
        files,
        source_url="https://example.test",
        base_date=newer_day.isoformat(),
        row_count=1,
    )
    objects.update(_objects(newer_folder))
    newer_key = f"raw/{safety.RELEASE_SOURCE}/{newer_day}/manifest.json"
    _load_authorized_safety_fixture(FakeS3(objects), BUCKET, newer_key, tmp_dir=work)

    with psycopg.connect(migrated_db) as conn:
        before = _safety_database_state(conn)
        counts, version = conn.execute(
            "SELECT facility_counts, inputs_version FROM dong_safety_score WHERE adm_cd10 = %s",
            (f"{gu}00100",),
        ).fetchone()
    assert counts == {"cctv": None, "bell": 1}
    assert f"release={newer_key}:{hashlib.sha256(objects[newer_key]).hexdigest()}" in version

    with pytest.raises(ValueError, match="이전 안심 승인본"):
        _load_authorized_safety_fixture(FakeS3(objects), BUCKET, original_key, tmp_dir=work)

    approval["reviewed_districts"][gu] = ["keep", "changed same-day review"]
    files["approval.json"] = json.dumps(approval).encode()
    _rewrite_safety_snapshot(
        tmp_path / "same-day", objects, safety.RELEASE_SOURCE, files, collected=newer_day
    )
    with pytest.raises(ValueError, match="같은 수집일의 안심 승인본"):
        _load_authorized_safety_fixture(FakeS3(objects), BUCKET, newer_key, tmp_dir=work)

    with psycopg.connect(migrated_db) as conn:
        assert _safety_database_state(conn) == before


def test_safety_release_preserves_previous_data_on_failure(
    migrated_db, tmp_path, work, monkeypatch
):
    loader_dsn = _safety_loader_dsn(migrated_db)

    monkeypatch.setenv("DATABASE_URL", loader_dsn)

    original, original_key = _make_safety_objects(tmp_path / "original")

    result = _load_authorized_safety_fixture(
        FakeS3(original),
        BUCKET,
        original_key,
        tmp_dir=work,
    )

    assert result["status"] == "loaded"

    with psycopg.connect(migrated_db) as conn:
        before = _safety_database_state(conn)

    updated, updated_key = _make_safety_objects(
        tmp_path / "updated",
        collected=date(2026, 12, 1),
        version="B",
        camera_count="4",
    )

    original_compute = safety.compute_dong_safety_scores

    def fail_after_scores(conn, *args, **kwargs):
        original_compute(conn, *args, **kwargs)

        # 신규 시설과 점수가 실제로 변경된 뒤 실패시킨다.
        changed = conn.execute("""
            SELECT count(*)
            FROM safety_facility
            WHERE kind = 'cctv'
              AND camera_count = 4
        """).fetchone()[0]

        assert changed == 29

        raise RuntimeError("synthetic failure after safety score update")

    monkeypatch.setattr(
        safety,
        "compute_dong_safety_scores",
        fail_after_scores,
    )

    with pytest.raises(
        RuntimeError,
        match="synthetic failure",
    ):
        _load_authorized_safety_fixture(
            FakeS3(updated),
            BUCKET,
            updated_key,
            tmp_dir=work,
        )

    with psycopg.connect(migrated_db) as conn:
        after = _safety_database_state(conn)

    assert before == after
    assert list(work.iterdir()) == []


def _hira_xml(rows, *, total=None, page=1, page_size=None):
    if total is None:
        total = len(rows)
    if page_size is None:
        page_size = len(rows)

    items = "".join(
        "<item>" + "".join(f"<{key}>{value}</{key}>" for key, value in row.items()) + "</item>"
        for row in rows
    )

    return (
        "<response>"
        "<header><resultCode>00</resultCode></header>"
        "<body>"
        f"<totalCount>{total}</totalCount>"
        f"<pageNo>{page}</pageNo>"
        f"<numOfRows>{page_size}</numOfRows>"
        f"<items>{items}</items>"
        "</body>"
        "</response>"
    ).encode()


@pytest.mark.parametrize(
    ("source", "category"),
    [
        ("hira-hospital", "clinic"),
        ("hira-pharmacy", "pharmacy"),
    ],
)
def test_hira_snapshot_loads_as_loader_role(
    migrated_db, tmp_path, work, monkeypatch, source, category
):
    monkeypatch.setattr(amenity, "HIRA_EXPECTED_DISTRICTS", 2)
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        conn.execute(
            """
            INSERT INTO amenity (source, source_id, category, name, geom, base_date)
            SELECT 'sbiz_store', id, %s, '다른구상가',
                   ST_SetSRID(ST_MakePoint(127.02, 37.58), 4326), DATE '2026-07-01'
            FROM (VALUES ('s1'), ('s2')) entries(id)
            """,
            (category,),
        )

        ensure_login_role(
            conn,
            "sari_loader",
            "sari_write",
            "test-only-password",
        )

    rows = [
        {
            "ykiho": "hira-001",
            "yadmNm": "테스트시설",
            "XPos": "126.98",
            "YPos": "37.58",
            "clCd": "31",
        },
        {
            "ykiho": "national-outside-001",
            "yadmNm": "서울밖시설",
            "XPos": "129.06",
            "YPos": "35.17",
            "clCd": "31",
        },
        {
            "ykiho": "hira-002",
            "yadmNm": "다른구시설",
            "XPos": "127.02",
            "YPos": "37.58",
            "clCd": "91" if category == "clinic" else "31",
        },
    ]

    if category == "clinic":
        rows.extend(
            dict(rows[0], ykiho=f"excluded-{kind}", clCd=kind) for kind in ("28", "74", "81", "94")
        )
        outside = next(row for row in rows if row["ykiho"] == "national-outside-001")
        rows.extend(
            dict(outside, ykiho=f"national-outside-{kind}", clCd=kind) for kind in ("73", "75")
        )

    collected = date(2026, 12, 1)

    def pages(records):
        return {
            f"page_{page:04d}.xml": _hira_xml([row], total=len(records), page=page, page_size=1)
            for page, row in reversed(list(enumerate(records, 1)))
        }

    folder = write_snapshot(
        tmp_path,
        source,
        collected,
        pages(rows),
        source_url="https://example.test",
        base_date=collected.isoformat(),
        row_count=len(rows),
    )

    loader_dsn = make_conninfo(
        migrated_db,
        user="sari_loader",
        password="test-only-password",
    )

    monkeypatch.setenv("DATABASE_URL", loader_dsn)

    key = f"raw/{source}/2026-12-01/manifest.json"
    objects = _objects(folder)

    partial = write_snapshot(
        tmp_path / "partial",
        source,
        collected,
        pages(rows[:1]),
        source_url="https://example.test",
        base_date=collected.isoformat(),
        row_count=1,
    )
    with pytest.raises(ValueError, match="서울 전체가 포함되지 않았다.*11140"):
        load_object(FakeS3(_objects(partial)), BUCKET, key, tmp_dir=work)
    point = [("other-gu", 127.02, 37.58)]
    with psycopg.connect(migrated_db) as conn:
        assert measure_points(conn, point, [])["other-gu"].counts == {category: 2}
        assert conn.execute(
            "SELECT COUNT(*) FROM load_unit WHERE source = %s", (source,)
        ).fetchone() == (0,)

    first = load_object(
        FakeS3(objects),
        BUCKET,
        key,
        tmp_dir=work,
    )

    assert first["status"] == "loaded"

    with psycopg.connect(migrated_db) as conn:
        assert measure_points(conn, point, [])["other-gu"].counts == {category: 1}
        before = conn.execute(
            """
            SELECT source_id, category
            FROM amenity
            WHERE source = %s
            ORDER BY source_id
        """,
            (source,),
        ).fetchall()

        unit_before = conn.execute(
            """
            SELECT unit, row_count, checksum, snapshot, snapshot_sha256, loaded_at,
                   citywide_verified
            FROM load_unit
            WHERE source = %s
        """,
            (source,),
        ).fetchall()

    assert before == [("hira-001", category), ("hira-002", category)]
    assert len(unit_before) == 1
    assert unit_before[0][:2] == (category, 2)
    assert len(unit_before[0][4]) == 64
    assert unit_before[0][6] is True

    second = load_object(
        FakeS3(objects),
        BUCKET,
        key,
        tmp_dir=work,
    )

    assert first == second

    changed_rows = [dict(rows[0], yadmNm="같은 날 변경된 시설"), *rows[1:]]
    changed_folder = write_snapshot(
        tmp_path / "changed",
        source,
        collected,
        pages(changed_rows),
        source_url="https://example.test",
        base_date=collected.isoformat(),
        row_count=len(rows),
    )

    with pytest.raises(ValueError, match="같은 수집일"):
        load_object(FakeS3(_objects(changed_folder)), BUCKET, key, tmp_dir=work)

    older_day = date(2026, 11, 30)
    older_folder = write_snapshot(
        tmp_path,
        source,
        older_day,
        {"page_0001.xml": _hira_xml([dict(rows[0], ykiho="older-hira")])},
        source_url="https://example.test",
        base_date=older_day.isoformat(),
        row_count=1,
    )
    with pytest.raises(ValueError, match="마지막 적재보다 이전 스냅샷"):
        load_object(
            FakeS3(_objects(older_folder)),
            BUCKET,
            f"raw/{source}/{older_day}/manifest.json",
            tmp_dir=work,
        )

    with psycopg.connect(migrated_db) as conn:
        after = conn.execute(
            """
            SELECT source_id, category
            FROM amenity
            WHERE source = %s
            ORDER BY source_id
        """,
            (source,),
        ).fetchall()

        unit_after = conn.execute(
            """
            SELECT unit, row_count, checksum, snapshot, snapshot_sha256, loaded_at,
                   citywide_verified
            FROM load_unit
            WHERE source = %s
        """,
            (source,),
        ).fetchall()

    assert before == after
    assert unit_before == unit_after
    assert list(work.iterdir()) == []

    with psycopg.connect(migrated_db) as conn:
        conn.execute(
            "UPDATE load_unit SET snapshot_collected = NULL, snapshot_sha256 = NULL,"
            " citywide_verified = false"
            " WHERE source = %s",
            (source,),
        )
        assert measure_points(conn, point, [])["other-gu"].counts == {category: 2}

    with pytest.raises(ValueError, match="같은 수집일"):
        load_object(FakeS3(_objects(changed_folder)), BUCKET, key, tmp_dir=work)
    assert load_object(FakeS3(objects), BUCKET, key, tmp_dir=work) == first

    with psycopg.connect(migrated_db) as conn:
        unit_version = conn.execute(
            "SELECT snapshot_sha256, loaded_at, citywide_verified FROM load_unit WHERE source = %s",
            (source,),
        ).fetchone()
        assert unit_version == unit_before[0][4:]


@pytest.mark.parametrize(
    "source",
    ["hira-hospital", "hira-pharmacy"],
)
@pytest.mark.parametrize(
    "case", ["missing", "duplicate", "page_size", "repeated_facility", "missing_id"]
)
def test_hira_rejects_incomplete_snapshot(migrated_db, tmp_path, work, source, case):
    rows = [
        {
            "ykiho": "hira-001",
            "yadmNm": "테스트시설",
            "XPos": "126.98",
            "YPos": "37.58",
            "clCd": "31",
        }
    ]

    # 중복 페이지, 다른 페이지 크기, 페이지 사이 중복 시설은 총 행 수가 맞아도 거부한다.
    files = {"first.xml": _hira_xml(rows, total=2)}
    row_count = 1
    message = "원본 행 수 불일치"
    if case == "duplicate":
        files["second.xml"] = _hira_xml([dict(rows[0], ykiho="hira-002")], total=2)
        row_count = 2
        message = "pageNo 중복"
    elif case == "repeated_facility":
        # 40개 중 하나만 겹쳐 기존 5% 정제 합격선을 통과하던 입력이다.
        facilities = [dict(rows[0], ykiho=f"hira-{i:03d}") for i in range(39)]
        files = {
            "first.xml": _hira_xml(facilities[:20], total=40, page_size=20),
            "second.xml": _hira_xml(facilities[19:], total=40, page=2, page_size=20),
        }
        row_count = 40
        message = "시설 ID 중복"
    elif case == "page_size":
        files = {
            "first.xml": _hira_xml(rows, total=3),
            "second.xml": _hira_xml(
                [dict(rows[0], ykiho="hira-002")], total=3, page=2, page_size=2
            ),
            "third.xml": _hira_xml([dict(rows[0], ykiho="hira-003")], total=3, page=3),
        }
        row_count = 3
        message = "numOfRows가 일치하지 않는다"
    elif case == "missing_id":
        files["first.xml"] = _hira_xml([dict(rows[0], ykiho="   ")])
        message = "시설 ID가 없는 행"

    folder = write_snapshot(
        tmp_path,
        source,
        date(2026, 12, 1),
        files,
        source_url="https://example.test",
        base_date="2026-12-01",
        row_count=row_count,
    )

    with pytest.raises(ValueError, match=message):
        load_object(
            FakeS3(_objects(folder)),
            BUCKET,
            f"raw/{source}/2026-12-01/manifest.json",
            connect=lambda: psycopg.connect(migrated_db),
            tmp_dir=work,
        )

    with psycopg.connect(migrated_db) as conn:
        count = conn.execute(
            "SELECT count(*) FROM amenity WHERE source = %s",
            (source,),
        ).fetchone()[0]

    assert count == 0
    assert list(work.iterdir()) == []


@pytest.mark.parametrize("case", ["success", "stale_walk", "scores_failed", "changes_disabled"])
def test_refresh_dong_scores_transaction(migrated_db, tmp_path, monkeypatch, case):
    from sari import scores
    from sari.commute import build
    from sari.commute.graph import load_graph
    from tests.test_scores import C, _seed

    seed_published_scores = """
        INSERT INTO dong_safety_score (adm_cd10, safety_score, facility_counts, inputs_version)
        SELECT adm_cd10, 100, '{"cctv": 1, "bell": 1}'::jsonb, 'approved' FROM adm_dong
    """
    with psycopg.connect(migrated_db) as conn:
        _seed(conn)
        conn.execute("UPDATE amenity SET source = 'sbiz_store'")
        conn.execute(seed_published_scores)

        before = build.rep_points(conn)
        proposal = scores.propose_rep_points(conn, [C])[0]

        ensure_login_role(conn, "sari_loader", "sari_write", "test-only-password")

    expected = dict(before)
    expected[C] = (
        proposal.lat + (0.001 if case == "stale_walk" else 0),
        proposal.lon,
    )

    assert expected[C] != before[C]

    derived = tmp_path / "data" / "derived"
    derived.mkdir(parents=True)

    graph_path = derived / "commute_graph_v1.json"
    walk_path = derived / "dong_station_walk_v1.json"

    graph_path.write_text(
        json.dumps(
            {
                "version": 1,
                "lines": [
                    {
                        "id": "1",
                        "name": "1호선",
                        "operator": "test",
                    }
                ],
                "stations": [
                    {
                        "id": f"s{i}",
                        "name": f"역{i}",
                        "lat": lat,
                        "lng": lng,
                        "lines": ["1"],
                    }
                    for i, (lat, lng) in enumerate(before.values())
                ],
                "edges": [],
            }
        ),
        encoding="utf-8",
    )

    build.write_dong_walk(
        walk_path,
        expected,
        load_graph(graph_path),
        build.file_sha256(graph_path),
    )

    monkeypatch.setattr(
        load_handler,
        "__file__",
        str(tmp_path / "sari/jobs/load_handler.py"),
    )

    loader_dsn = make_conninfo(
        migrated_db,
        user="sari_loader",
        password="test-only-password",
    )
    monkeypatch.setenv("DATABASE_URL", loader_dsn)
    if case == "changes_disabled":
        monkeypatch.delenv("SARI_ALLOW_REP_POINT_CHANGES", raising=False)
    else:
        monkeypatch.setenv("SARI_ALLOW_REP_POINT_CHANGES", "true")

    compute = scores.compute_dong_scores

    def recompute(conn, stations, version):
        if case == "scores_failed":
            assert conn.execute("SELECT count(*) FROM dong_safety_score").fetchone()[0] == 0
            raise RuntimeError("synthetic access score failure")
        return compute(conn, stations, version, expected_dongs=3)

    monkeypatch.setattr(
        scores,
        "compute_dong_scores",
        recompute,
    )

    event = {"action": "refresh_dong_scores"}

    if case != "success":
        expected_error = {
            "stale_walk": build.StaleDongWalkError,
            "scores_failed": RuntimeError,
            "changes_disabled": ValueError,
        }[case]
        with pytest.raises(expected_error):
            load_handler.handler(event, None)

        with psycopg.connect(migrated_db) as conn:
            assert build.rep_points(conn) == before
            assert conn.execute("SELECT count(*) FROM dong_score").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM dong_safety_score").fetchone()[0] == 3
        return

    result = load_handler.handler(event, None)

    assert result["status"] == "refreshed"
    assert result["moved_dongs"] == [C]
    assert result["dongs"] == 3

    json.dumps(result)

    with psycopg.connect(migrated_db) as conn:
        assert build.rep_points(conn)[C] == pytest.approx(expected[C])
        assert conn.execute("SELECT count(*) FROM dong_score").fetchone()[0] == 3
        assert conn.execute("SELECT count(*) FROM dong_safety_score").fetchone()[0] == 0
        conn.execute(seed_published_scores)

    monkeypatch.delenv("SARI_ALLOW_REP_POINT_CHANGES")
    second = load_handler.handler(event, None)

    assert second["status"] == "refreshed"
    assert second["moved_dongs"] == []
    assert second["dongs"] == 3
    with psycopg.connect(migrated_db) as conn:
        assert conn.execute("SELECT count(*) FROM dong_safety_score").fetchone()[0] == 3


def test_refresh_dong_scores_rejects_extra_fields():
    with pytest.raises(ValueError, match="입력 필드 오류"):
        load_handler.handler(
            {
                "action": "refresh_dong_scores",
                "sql": "SELECT 1",
            },
            None,
        )


def test_monthly_refresh_dispatch(tmp_path, work, monkeypatch):
    source = "seoul-rent-backfill-2026-09-2026-11"
    collected = date(2026, 12, 1)

    folder = _snapshot(
        tmp_path / "src",
        source=source,
        collected=collected,
    )

    path = folder / "manifest.json"

    manifest = json.loads(path.read_text(encoding="utf-8"))

    manifest["collection_mode"] = "monthly_refresh"

    path.write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )

    s3 = FakeS3(_objects(folder))
    calls = []

    monkeypatch.setattr(
        load_handler,
        "load_monthly_rent",
        _recording_loader(calls),
    )

    monkeypatch.setattr(
        rent,
        "stage_rent_contracts",
        _never_load,
    )

    result = load_object(
        s3,
        BUCKET,
        f"raw/{source}/{collected}/manifest.json",
        connect=FakeConn,
        tmp_dir=work,
    )

    assert result["status"] == "loaded"
    assert len(calls) == 1


def test_monthly_manifest_with_legacy_source_does_not_dispatch_to_legacy_loader(
    tmp_path, work, monkeypatch
):
    folder = _snapshot(tmp_path / "src")
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["collection_mode"] = "monthly_refresh"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    calls = []
    monkeypatch.setitem(load_handler.LOADERS, rent.SOURCE, _recording_loader(calls))

    with pytest.raises(ValueError, match="월간 갱신 스냅샷의 출처"):
        load_object(FakeS3(_objects(folder)), BUCKET, VALID, connect=FakeConn, tmp_dir=work)

    assert calls == []


def test_monthly_refresh_runs_in_one_transaction(monkeypatch, tmp_path):
    folder = _snapshot(
        tmp_path,
        source="seoul-rent-backfill-2026-09-2026-11",
        collected=date(2026, 12, 1),
    )

    path = folder / "manifest.json"

    manifest = json.loads(path.read_text(encoding="utf-8"))

    manifest["collection_mode"] = "monthly_refresh"

    path.write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )

    conn = MagicMock()

    stage = Mock(return_value=None)
    refresh = Mock(side_effect=RuntimeError("통계 갱신 실패"))

    monkeypatch.setattr(
        rent,
        "stage_rent_contracts",
        stage,
    )

    monkeypatch.setattr(
        rent,
        "refresh_rent_stats",
        refresh,
    )

    with pytest.raises(RuntimeError, match="통계 갱신 실패"):
        load_handler.load_monthly_rent(conn, folder)

    conn.transaction.assert_called_once()

    stage.assert_called_once_with(conn, folder)

    refresh.assert_called_once_with(
        conn,
        date(2026, 12, 1),
        preserve_current_period=True,
    )

    exit_args = conn.transaction.return_value.__exit__.call_args.args

    assert exit_args[0] is RuntimeError


@pytest.mark.parametrize(
    ("approved", "published"),
    [
        ("", 0),
        ("rone-a_2024_00161", 0),
        ("rone-a_2024_00160", 3),
    ],
)
def test_rone_publishes_only_approved_source(monkeypatch, tmp_path, approved, published):
    source = "rone-a_2024_00160"

    folder = _snapshot(
        tmp_path,
        source=source,
    )

    monkeypatch.setenv(
        "SARI_APPROVED_RONE_SOURCE",
        approved,
    )

    stage = Mock(return_value=3)
    publish = Mock(return_value=3)

    monkeypatch.setattr(rone, "load_rates", stage)
    monkeypatch.setattr(rone, "publish_rates", publish)

    conn = MagicMock()

    result = load_handler.load_rone_rates(conn, folder)

    stage.assert_called_once_with(conn, folder)

    assert result["staged"] == 3
    assert result["published"] == published

    if published:
        publish.assert_called_once_with(conn, source)
    else:
        publish.assert_not_called()


def test_handler_dispatches_rone_publish(monkeypatch):
    source = "rone-a_2024_00160"

    publish = Mock(
        return_value={
            "status": "published",
            "source": source,
            "published": 3,
        }
    )

    monkeypatch.setattr(
        load_handler,
        "publish_rone_rates",
        publish,
    )

    result = load_handler.handler(
        {
            "action": "publish_rone_rates",
            "source": source,
        },
        None,
    )

    publish.assert_called_once_with(source)

    assert result["published"] == 3


def test_internal_rone_publish_requires_approval(
    monkeypatch,
):
    monkeypatch.delenv(
        "SARI_APPROVED_RONE_SOURCE",
        raising=False,
    )

    monkeypatch.setattr(
        load_handler,
        "_connect",
        _no_connect,
    )

    with pytest.raises(ValueError, match="승인되지 않은"):
        load_handler.publish_rone_rates("rone-a_2024_00160")


def test_monthly_refresh_rolls_back_real_db(migrated_db, tmp_path):
    original = make_snapshot(tmp_path / "original")

    collected = date(2026, 12, 1)

    rows = [
        raw_row(CTRT_DAY="20261120", RTFE="70"),
        raw_row(CTRT_DAY="20261015", RTFE="75"),
        raw_row(CTRT_DAY="20260915", RTFE="80"),
        raw_row(CTRT_DAY="20260831"),
    ]

    folder = write_snapshot(
        root=tmp_path / "monthly",
        source="seoul-rent-backfill-2026-09-2026-11",
        collected=collected,
        files={"page_000001.json": api_page(rows)},
        source_url="https://example.test",
        base_date=collected.isoformat(),
        row_count=len(rows),
    )

    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["collection_mode"] = "monthly_refresh"
    path.write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )

    queries = (
        "SELECT * FROM rent_contract ORDER BY natural_key",
        "SELECT * FROM load_unit ORDER BY source, unit",
        "SELECT * FROM rent_stats ORDER BY adm_cd10, type_mask, area_band",
    )

    with psycopg.connect(migrated_db) as conn:
        rent.stage_rent_contracts(conn, original)

        before = [conn.execute(query).fetchall() for query in queries]

        assert len(before[0]) == 2
        assert len(before[1]) == 2

    # 기존 계약은 갱신할 수 있지만, 통계 계산에 필요한
    # 과거 12개월의 계약 데이터가 부족하므로 실패해야 한다.
    with psycopg.connect(migrated_db) as conn:
        with pytest.raises(RentLoadError) as caught:
            load_handler.load_monthly_rent(conn, folder)

        assert caught.value.code == "missing_months"

    # 새 DB 연결에서도 기존 계약과 적재 기록이 보존돼야 한다.
    with psycopg.connect(migrated_db) as conn:
        after = [conn.execute(query).fetchall() for query in queries]

        assert after == before


def test_out_of_order_monthly_refresh_corrects_only_eligible_month_without_rewinding_stats(
    migrated_db, tmp_path
):
    def monthly(collected, months, rent_values, boundary):
        rows = [
            raw_row(
                CGG_CD="11140",
                STDG_CD="10300",
                CTRT_DAY=f"{month.replace('-', '')}15",
                RTFE=str(value),
            )
            for month, value in zip(reversed(months), rent_values, strict=True)
        ] + [raw_row(CTRT_DAY=boundary)]
        folder = write_snapshot(
            tmp_path,
            f"seoul-rent-backfill-{months[0]}-{months[-1]}",
            collected,
            {"page_000001.json": api_page(rows)},
            source_url="https://example.test",
            base_date=collected.isoformat(),
            row_count=len(rows),
        )
        path = folder / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(
            json.dumps(manifest | {"collection_mode": "monthly_refresh"}), encoding="utf-8"
        )
        return folder

    january = monthly(date(2027, 1, 1), ["2026-10", "2026-11", "2026-12"], [62, 61, 60], "20260930")
    december = monthly(
        date(2026, 12, 1), ["2026-09", "2026-10", "2026-11"], [92, 91, 90], "20260831"
    )
    with psycopg.connect(migrated_db) as conn:
        _seed_rent_refresh_data(conn, tmp_path / "seed")
        first = load_handler.load_monthly_rent(conn, january)
        assert first["stats"]["period_end"] == date(2026, 11, 30)
        stats_before = conn.execute(
            "SELECT n, rent_p50 FROM rent_stats ORDER BY adm_cd10, area_band, type_mask"
        ).fetchall()

        replay = load_handler.load_monthly_rent(conn, december)
        assert replay["contracts"]["replaced"] == ["2026-09"]
        assert replay["stats"]["period_start"] == date(2025, 12, 1)
        assert replay["stats"]["period_end"] == date(2026, 11, 30)

    with psycopg.connect(migrated_db) as conn:
        assert conn.execute(
            """
            SELECT c.contract_month, c.rent_man, u.snapshot_collected
            FROM rent_contract c
            JOIN load_unit u ON u.unit = c.contract_month AND u.source = %s
            WHERE c.contract_month BETWEEN '2026-09' AND '2026-12'
            ORDER BY c.contract_month
            """,
            (rent.SOURCE,),
        ).fetchall() == [
            ("2026-09", 90, date(2026, 12, 1)),
            ("2026-10", 60, date(2027, 1, 1)),
            ("2026-11", 61, date(2027, 1, 1)),
            ("2026-12", 62, date(2027, 1, 1)),
        ]
        assert conn.execute("SELECT DISTINCT period_end FROM rent_stats").fetchall() == [
            (date(2026, 11, 30),)
        ]
        assert (
            conn.execute(
                "SELECT n, rent_p50 FROM rent_stats ORDER BY adm_cd10, area_band, type_mask"
            ).fetchall()
            != stats_before
        )


def test_building_release_handler_checks_manifest(tmp_path, monkeypatch):
    folder = write_snapshot(
        tmp_path,
        "building-v1",
        date(2026, 12, 5),
        {"building.csv": b"test"},
        source_url="local-s6a-building-release",
        base_date="2026-10-31",
        row_count=1,
        area="derived",
    )

    digest = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()

    s3 = FakeS3(_objects(folder))
    conn = FakeConn()

    graph_path = tmp_path / "graph.json"

    loader = Mock(return_value={"status": "loaded"})
    connect = Mock(return_value=conn)

    monkeypatch.setenv("SARI_DATA_BUCKET", BUCKET)

    monkeypatch.setattr(
        load_handler.boto3,
        "client",
        lambda *args, **kwargs: s3,
    )

    monkeypatch.setattr(
        load_handler.build,
        "commute_paths",
        lambda: (graph_path, tmp_path / "walk.json"),
    )

    monkeypatch.setattr(
        load_handler.building_release,
        "load_release",
        loader,
    )

    monkeypatch.setattr(
        load_handler,
        "_connect",
        connect,
    )

    event = {
        "action": "load_building_release",
        "collected": "2026-12-05",
        "manifest_sha256": digest,
    }

    result = load_handler.handler(event, None)

    assert result == {"status": "loaded"}
    assert conn.entered
    assert conn.exited

    loader.assert_called_once()
    args = loader.call_args.args

    assert args[0] is conn
    assert args[2] == graph_path

    assert s3.downloaded == [
        "derived/building-v1/2026-12-05/manifest.json",
        "derived/building-v1/2026-12-05/building.csv",
    ]

    # 승인한 해시가 다르면 manifest 외에는 내려받지 않는다.
    loader.reset_mock()
    connect.reset_mock()
    s3.downloaded.clear()

    with pytest.raises(ValueError, match="발행 manifest의 SHA-256"):
        load_handler.handler(
            {
                **event,
                "manifest_sha256": "0" * 64,
            },
            None,
        )

    assert s3.downloaded == [
        "derived/building-v1/2026-12-05/manifest.json",
    ]

    loader.assert_not_called()
    connect.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"manifest_sha256": "invalid"},
        {"collected": "2026-13-01"},
        {"collected": "2026-12-05/other"},
        {"bucket": "other-bucket"},
        {"sql": "SELECT 1"},
    ],
)
def test_building_release_handler_rejects_invalid_input(changes, monkeypatch):
    loader = Mock()

    monkeypatch.setattr(
        load_handler,
        "load_building_release",
        loader,
    )

    event = {
        "action": "load_building_release",
        "collected": "2026-12-05",
        "manifest_sha256": "a" * 64,
        **changes,
    }

    with pytest.raises(ValueError):
        load_handler.handler(event, None)

    loader.assert_not_called()
