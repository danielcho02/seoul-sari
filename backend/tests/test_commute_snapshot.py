import hashlib
import json
import sys
from datetime import date

import psycopg
import pytest
from s3_fixtures import insert_dongs

from sari.commute import build
from sari.commute.build import StaleDongWalkError, rep_points
from sari.commute.snapshot import (
    create_snapshot,
    main,
    restore_snapshot,
    verify_representative_points,
)
from sari.data.snapshot import read_snapshot

GRAPH = "commute_graph_v1.json"
WALK = "dong_station_walk_v1.json"
DAY = date(2026, 11, 27)


@pytest.fixture
def data_root(tmp_path):
    root = tmp_path / "data"
    derived = root / "derived"
    derived.mkdir(parents=True)

    graph = json.dumps(
        {
            "version": 1,
            "lines": [{"id": "1", "name": "1호선", "operator": "test"}],
            "stations": [
                {"id": "fixture-station", "name": "역", "lat": 37.5, "lng": 127.0, "lines": ["1"]}
            ],
            "edges": [],
        }
    ).encode()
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


def test_commute_paths_reuse_an_existing_pair_until_the_new_pair_is_complete(
    data_root, tmp_path, monkeypatch
):
    old_dir = data_root / "derived"
    new_dir = tmp_path / "backend-data"
    new_dir.mkdir()
    new_graph = new_dir / GRAPH
    new_walk = new_dir / WALK
    monkeypatch.setattr(build, "DEFAULT_OUT", new_graph)
    monkeypatch.setattr(build, "LEGACY_OUT", old_dir / GRAPH)
    monkeypatch.delenv("SARI_COMMUTE_GRAPH", raising=False)
    monkeypatch.delenv("SARI_DONG_WALK", raising=False)

    assert build.default_graph_path() == old_dir / GRAPH
    assert build.commute_paths() == (old_dir / GRAPH, old_dir / WALK)
    monkeypatch.setenv("SARI_DONG_WALK", str(old_dir / WALK))
    assert build.commute_paths() == (old_dir / GRAPH, old_dir / WALK)
    monkeypatch.delenv("SARI_DONG_WALK")

    new_graph.write_bytes((old_dir / GRAPH).read_bytes())
    assert build.default_graph_path() == new_graph
    assert build.commute_paths() == (old_dir / GRAPH, old_dir / WALK)

    monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(new_graph))
    assert build.commute_paths() == (new_graph, new_walk)
    monkeypatch.delenv("SARI_COMMUTE_GRAPH")

    new_walk.write_bytes((old_dir / WALK).read_bytes())
    assert build.commute_paths() == (new_graph, new_walk)

    monkeypatch.setenv("SARI_DONG_WALK", str(old_dir / WALK))
    assert build.commute_paths() == (old_dir / GRAPH, old_dir / WALK)
    monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(new_graph))
    assert build.commute_paths() == (new_graph, old_dir / WALK)


def test_verify_uses_the_api_paths_unless_a_root_is_specified(migrated_db, data_root, monkeypatch):
    derived = data_root / "derived"
    with psycopg.connect(migrated_db) as conn:
        insert_dongs(conn)
        points = rep_points(conn)
        walk = {
            "version": 1,
            "graph_sha256": hashlib.sha256((derived / GRAPH).read_bytes()).hexdigest(),
            "dongs": {
                code: dict(lat=lat, lng=lng, stations=[["fixture-station", 1]], nearest_km=1)
                for code, (lat, lng) in points.items()
            },
        }
        (derived / WALK).write_text(json.dumps(walk), encoding="utf-8")
        assert verify_representative_points(conn, derived) == len(points)

    walk["dongs"][next(iter(points))]["lat"] += 0.001
    stale_walk = derived / "stale.json"
    stale_walk.write_text(json.dumps(walk), encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    monkeypatch.setenv("SARI_COMMUTE_GRAPH", str(derived / GRAPH))
    monkeypatch.setenv("SARI_DONG_WALK", str(stale_walk))
    monkeypatch.setattr(sys, "argv", ["snapshot", "verify"])
    with pytest.raises(StaleDongWalkError):
        main()

    monkeypatch.setattr(sys, "argv", ["snapshot", "--root", str(data_root), "verify"])
    main()
