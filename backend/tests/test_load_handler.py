"""적재 Lambda(S3 manifest 이벤트 → /tmp 스냅샷 → 출처별 적재기) 테스트.

S3는 download_file만 흉내 내는 가짜로 대신한다(moto 없이). 적재기는 대부분 기록용 가짜로 바꾸고,
마지막 테스트 하나만 진짜 적재기와 DB(sari_loader 역할)로 끝까지 돌린다.
"""

import json
import logging
import re
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote_plus

import boto3
import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from s3_fixtures import insert_dongs, sbiz_csv, snapshot

from sari.commute import build
from sari.data import adm_dong, amenity, kikmix, rent
from sari.data.adm_dong import LoadHeldError
from sari.data.rent import RentLoadError
from sari.data.snapshot import read_snapshot, write_snapshot
from sari.db.migrate import ensure_login_role
from sari.jobs import load_handler
from sari.jobs.load_handler import GRAPH_SOURCES, LOADERS, load_object, parse_key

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
    }


def test_graph_sources_are_known_but_not_loaded_into_the_db():
    assert GRAPH_SOURCES == set(build.SOURCES)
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
