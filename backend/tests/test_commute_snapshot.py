import hashlib
import json
from datetime import date

import pytest

from sari.commute.snapshot import create_snapshot, restore_snapshot
from sari.data.snapshot import read_snapshot

GRAPH = "commute_graph_v1.json"
WALK = "dong_station_walk_v1.json"
DAY = date(2026, 11, 27)


@pytest.fixture
def data_root(tmp_path):
    root = tmp_path / "data"
    derived = root / "derived"
    derived.mkdir(parents=True)

    graph = b'{"version": 1}'
    (derived / GRAPH).write_bytes(graph)

    walk = {
        "graph_sha256": hashlib.sha256(graph).hexdigest(),
        "dongs": {"1111051500": []},
    }

    (derived / WALK).write_text(json.dumps(walk), encoding="utf-8")

    return root


def test_create_snapshot(data_root):
    folder = create_snapshot(data_root, DAY, DAY)
    manifest, files = read_snapshot(folder)

    assert folder == data_root / "derived" / "commute-v1" / DAY.isoformat()
    assert manifest["row_count"] == 1
    assert set(files) == {GRAPH, WALK}


def test_restore_snapshot(data_root, tmp_path):
    folder = create_snapshot(data_root, DAY, DAY)
    destination = tmp_path / "restored"

    restore_snapshot(folder, destination)

    for name in (GRAPH, WALK):
        assert (destination / name).read_bytes() == (data_root / "derived" / name).read_bytes()


def test_reject_corrupted_snapshot(data_root, tmp_path):
    folder = create_snapshot(data_root, DAY, DAY)
    (folder / GRAPH).write_bytes(b"corrupted")

    destination = tmp_path / "restored"

    with pytest.raises(ValueError):
        restore_snapshot(folder, destination)

    assert not destination.exists()


def test_reject_mismatched_graph(data_root):
    (data_root / "derived" / GRAPH).write_bytes(b"{}")

    with pytest.raises(ValueError, match="hash mismatch"):
        create_snapshot(data_root, DAY, DAY)


def test_refuse_overwrite_snapshot(data_root):
    create_snapshot(data_root, DAY, DAY)

    with pytest.raises(FileExistsError):
        create_snapshot(data_root, DAY, DAY)


def test_refuse_overwrite_existing_data(data_root, tmp_path):
    folder = create_snapshot(data_root, DAY, DAY)
    destination = tmp_path / "restored"
    destination.mkdir()

    (destination / WALK).write_bytes(b"existing")

    with pytest.raises(FileExistsError):
        restore_snapshot(folder, destination)

    assert (destination / WALK).read_bytes() == b"existing"
    assert not (destination / GRAPH).exists()


def test_restore_is_idempotent(data_root, tmp_path):
    folder = create_snapshot(data_root, DAY, DAY)
    destination = tmp_path / "restored"

    restore_snapshot(folder, destination)
    restore_snapshot(folder, destination)

    assert (destination / GRAPH).is_file()
    assert (destination / WALK).is_file()
