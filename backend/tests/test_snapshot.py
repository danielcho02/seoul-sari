import hashlib
import json
from datetime import date

import pytest

from sari.data.snapshot import (
    FILE_RE,
    SOURCE_RE,
    read_file,
    read_manifest,
    read_snapshot,
    write_snapshot,
)


def _write(tmp_path, **overrides):
    args = {
        "root": tmp_path,
        "source": "admdongkor",
        "collected": date(2026, 10, 19),
        "files": {"boundary.geojson": b'{"type":"FeatureCollection"}'},
        "source_url": "https://example.com/boundary.geojson",
        "base_date": "2026-07-01",
        "row_count": 3558,
    } | overrides
    return write_snapshot(**args)


def test_snapshot_layout_and_manifest(tmp_path):
    folder = _write(tmp_path)

    assert folder == tmp_path / "raw" / "admdongkor" / "2026-10-19"
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == {
        "source": "admdongkor",
        "source_url": "https://example.com/boundary.geojson",
        "base_date": "2026-07-01",
        "collected": "2026-10-19",
        "row_count": 3558,
        "files": {"boundary.geojson": hashlib.sha256(b'{"type":"FeatureCollection"}').hexdigest()},
    }


def test_derived_results_use_the_same_layout_under_derived(tmp_path):
    folder = _write(tmp_path, area="derived", source="rent-model")

    assert folder == tmp_path / "derived" / "rent-model" / "2026-10-19"
    assert read_snapshot(folder)[0]["source"] == "rent-model"


def test_read_snapshot_returns_manifest_and_bytes(tmp_path):
    folder = _write(tmp_path)

    manifest, files = read_snapshot(folder)

    assert manifest["base_date"] == "2026-07-01"
    assert files == {"boundary.geojson": b'{"type":"FeatureCollection"}'}


def test_files_are_read_one_at_a_time_only_by_manifest_name(tmp_path):
    folder = _write(tmp_path)
    manifest = read_manifest(folder)

    assert read_file(folder, manifest, "boundary.geojson") == b'{"type":"FeatureCollection"}'
    for name in ("../manifest.json", "other.json"):  # 경로 밖이나 manifest에 없는 이름
        with pytest.raises(ValueError, match="manifest에 없는"):
            read_file(folder, manifest, name)

    manifest_path = folder / "manifest.json"
    tampered = json.loads(manifest_path.read_text(encoding="utf-8"))
    tampered["files"]["../escape.json"] = "0" * 64
    manifest_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="파일 이름"):
        read_manifest(folder)


def test_read_snapshot_rejects_tampered_file(tmp_path):
    folder = _write(tmp_path)
    (folder / "boundary.geojson").write_bytes(b"tampered")

    with pytest.raises(ValueError, match="sha256"):
        read_snapshot(folder)


@pytest.mark.parametrize(
    "overrides",
    [
        {"source": "../etc"},
        {"source": "Admdong"},
        {"files": {"../x.json": b"{}"}},
        {"files": {"manifest.json": b"{}"}},
        {"area": "../raw"},
        {"source": "admdongkor\n"},  # `$`는 끝 줄바꿈 앞에서도 맞는다. 전체 일치로 막는다.
        {"files": {"boundary.geojson\n": b"{}"}},
    ],
)
def test_write_snapshot_rejects_unsafe_names(tmp_path, overrides):
    with pytest.raises(ValueError):
        _write(tmp_path, **overrides)


def test_name_rules_are_public_for_the_load_handler():
    # 적재 Lambda가 S3 키·manifest 파일 이름을 같은 규칙으로 검사한다(sari.jobs.load_handler).
    assert SOURCE_RE.fullmatch("seoul-rent") and not SOURCE_RE.fullmatch("../x")
    assert FILE_RE.fullmatch("2026-08_1.json") and not FILE_RE.fullmatch("sub/x.json")
