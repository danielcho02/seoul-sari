"""수집 Lambda의 출처 분기와 S3 스냅샷 발행 테스트."""

import io
import socket
import urllib.request
from datetime import date
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from sari.data.snapshot import write_snapshot
from sari.jobs import collect_handler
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


def _snapshot(root, source, collected):
    return write_snapshot(
        root,
        source,
        collected,
        {
            "page_0001.json": b'{"page": 1}',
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

    assert s3.uploaded == [
        f"{prefix}/page_0001.json",
        f"{prefix}/page_0002.json",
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

    key = "raw/seoul-rent/2026-12-01/page_0001.json"

    s3.objects[key] = b"different"

    with pytest.raises(ValueError, match="내용이 다른"):
        collect_handler.upload_snapshot(s3, BUCKET, folder)

    assert s3.objects == {key: b"different"}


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
