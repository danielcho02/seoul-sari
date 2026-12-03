"""수집 Lambda의 출처 분기와 S3 스냅샷 발행 테스트."""

import io
import json
import socket
import urllib.request
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from sari.data.snapshot import read_manifest, read_snapshot, s3_file_name, write_snapshot
from sari.jobs import collect_handler, load_handler
from sari.jobs.collect_handler import handler

EVENT = {"source": "seoul-rent"}
BUCKET = "sari-data-test"


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.uploaded = []

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch):
        assert Bucket == BUCKET
        assert IfNoneMatch == "*"

        if Key in self.objects:
            raise ClientError(
                {
                    "Error": {"Code": "PreconditionFailed"},
                    "ResponseMetadata": {
                        "HTTPStatusCode": 412,
                    },
                },
                "PutObject",
            )

        self.objects[Key] = Body
        self.uploaded.append(Key)

    def get_object(self, *, Bucket, Key):
        assert Bucket == BUCKET

        return {
            "Body": io.BytesIO(self.objects[Key]),
        }

    def download_file(self, Bucket, Key, Filename):
        assert Bucket == BUCKET
        Path(Filename).write_bytes(self.objects[Key])


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("네트워크를 부르면 안 된다")

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        refuse,
    )
    monkeypatch.setattr(
        socket,
        "create_connection",
        refuse,
    )


@pytest.mark.parametrize("key", [None, ""])
def test_without_key_calls_nothing(monkeypatch, no_network, key):
    if key is None:
        monkeypatch.delenv(
            "SEOUL_OPEN_API_KEY",
            raising=False,
        )
    else:
        monkeypatch.setenv("SEOUL_OPEN_API_KEY", key)

    assert handler(EVENT, None) == {
        "status": "skipped",
        "reason": "no_api_key",
    }


def _snapshot(root, source, collected, *, first=b'{"page": 1}'):
    return write_snapshot(
        root,
        source,
        collected,
        {
            "page_0001.json": first,
            "page_0002.json": b'{"page": 2}',
        },
        source_url="https://example.test",
        base_date=collected.isoformat(),
        row_count=2,
    )


def test_upload_manifest_last(tmp_path):
    folder = _snapshot(
        tmp_path,
        "seoul-rent",
        date(2026, 12, 1),
    )

    s3 = FakeS3()

    key = collect_handler.upload_snapshot(s3, BUCKET, folder)

    prefix = "raw/seoul-rent/2026-12-01"
    files = read_manifest(folder)["files"]

    assert s3.uploaded == [
        *(f"{prefix}/{s3_file_name(name, digest)}" for name, digest in sorted(files.items())),
        f"{prefix}/manifest.json",
    ]

    assert key == f"{prefix}/manifest.json"


def test_upload_identical_snapshot_idempotently(tmp_path):
    folder = _snapshot(
        tmp_path,
        "seoul-rent",
        date(2026, 12, 1),
    )

    s3 = FakeS3()

    collect_handler.upload_snapshot(s3, BUCKET, folder)

    before = dict(s3.objects)
    uploaded = list(s3.uploaded)

    collect_handler.upload_snapshot(s3, BUCKET, folder)

    assert s3.objects == before
    assert s3.uploaded == uploaded


def test_upload_rejects_conflicting_object(tmp_path):
    folder = _snapshot(
        tmp_path,
        "seoul-rent",
        date(2026, 12, 1),
    )

    s3 = FakeS3()

    name = "page_0001.json"
    key = f"raw/seoul-rent/2026-12-01/{s3_file_name(name, read_manifest(folder)['files'][name])}"

    s3.objects[key] = b"different"

    with pytest.raises(ValueError, match="내용이 다른"):
        collect_handler.upload_snapshot(s3, BUCKET, folder)

    assert s3.objects == {key: b"different"}


def test_changed_retry_publishes_after_partial_upload_and_preserves_published_snapshot(
    tmp_path, monkeypatch
):
    source = "seoul-rent"
    collected = date(2026, 12, 1)
    first = _snapshot(tmp_path / "first", source, collected)
    changed = _snapshot(tmp_path / "changed", source, collected, first=b'{"page": 1, "new": true}')
    s3 = FakeS3()
    put = s3.put_object

    def fail_second_put(**kwargs):
        if kwargs["Key"].endswith("page_0002.json"):
            raise OSError("upload interrupted")
        put(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(s3, "put_object", fail_second_put)
        with pytest.raises(OSError, match="upload interrupted"):
            collect_handler.upload_snapshot(s3, BUCKET, first)

    assert len(s3.objects) == 1
    assert not any(key.endswith("manifest.json") for key in s3.objects)
    key = collect_handler.upload_snapshot(s3, BUCKET, changed)
    assert s3.uploaded[-1] == key
    before = dict(s3.objects)
    with pytest.raises(ValueError, match="내용이 다른.*manifest.json"):
        collect_handler.upload_snapshot(s3, BUCKET, first)
    assert s3.objects == before

    downloaded = tmp_path / "downloaded"
    prefix = key.rsplit("/", 1)[0]
    load_handler._download(s3, BUCKET, prefix, downloaded, source, collected.isoformat())
    manifest, files = read_snapshot(downloaded)
    assert manifest["s3_file_layout"] == "sha256"
    assert files == read_snapshot(changed)[1]

    copied = tmp_path / "copied"
    copied.mkdir()
    for object_key, data in s3.objects.items():
        (copied / Path(object_key).name).write_bytes(data)
    assert read_snapshot(copied) == (manifest, files)


def test_local_cli_publishes_monthly_manifest_last(tmp_path, monkeypatch, capsys):
    folder = _snapshot(tmp_path, "seoul-rent-backfill-2026-09-2026-11", date(2026, 12, 1))
    manifest = read_manifest(folder) | {"collection_mode": "monthly_refresh"}
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    s3 = FakeS3()
    monkeypatch.setattr(collect_handler.boto3, "client", lambda service: s3)

    collect_handler.main(["--bucket", BUCKET, str(folder)])

    key = capsys.readouterr().out.strip()
    assert key == s3.uploaded[-1]
    assert json.loads(s3.objects[key])["collection_mode"] == "monthly_refresh"


def test_upload_rejects_bad_checksum(tmp_path):
    folder = _snapshot(
        tmp_path,
        "seoul-rent",
        date(2026, 12, 1),
    )

    (folder / "page_0002.json").write_bytes(b"modified")

    s3 = FakeS3()

    with pytest.raises(ValueError, match="sha256"):
        collect_handler.upload_snapshot(s3, BUCKET, folder)

    assert s3.objects == {}


def test_handler_collects_rent(monkeypatch, no_network):
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "test-key")
    monkeypatch.setenv("SARI_DATA_BUCKET", BUCKET)

    s3 = FakeS3()

    monkeypatch.setattr(
        collect_handler.boto3,
        "client",
        lambda service: s3,
    )

    def collect(root, *, as_of):
        return _snapshot(root, "seoul-rent", as_of)

    monkeypatch.setattr(
        collect_handler.rent_backfill,
        "collect_monthly",
        collect,
    )

    result = handler(EVENT, None)

    assert result["status"] == "collected"
    assert result["source"] == "seoul-rent"
    assert result["row_count"] == 2
    assert s3.uploaded[-1] == result["manifest_key"]


def test_rone_without_approval(monkeypatch, no_network):
    monkeypatch.setenv("RONE_API_KEY", "test-key")

    monkeypatch.delenv(
        "SARI_APPROVED_RONE_SOURCE",
        raising=False,
    )

    assert handler({"source": "rone"}, None) == {
        "status": "skipped",
        "reason": "no_approved_source",
    }


def test_handler_collects_approved_rone(monkeypatch, no_network):
    source = "rone-a_2024_00160"

    monkeypatch.setenv("RONE_API_KEY", "test-key")
    monkeypatch.setenv("SARI_DATA_BUCKET", BUCKET)

    monkeypatch.setenv(
        "SARI_APPROVED_RONE_SOURCE",
        source,
    )

    s3 = FakeS3()

    monkeypatch.setattr(
        collect_handler.boto3,
        "client",
        lambda service: s3,
    )

    def collect(**kwargs):
        assert kwargs["source"] == source

        assert kwargs["start_month"] < kwargs["end_month"]

        return _snapshot(
            kwargs["root"],
            source,
            kwargs["collected"],
        )

    mocked = Mock(side_effect=collect)

    monkeypatch.setattr(
        collect_handler.rone_collect,
        "collect_rates",
        mocked,
    )

    result = handler({"source": "rone"}, None)

    mocked.assert_called_once()

    assert result["source"] == source
    assert result["status"] == "collected"
    assert s3.uploaded[-1] == result["manifest_key"]


def test_handler_rejects_unknown_source(
    no_network,
):
    with pytest.raises(ValueError, match="지원하지 않는"):
        handler({"source": "unknown"}, None)
