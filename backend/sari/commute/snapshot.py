"""운영용 통근 가공 데이터의 스냅샷 생성 및 복구."""

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

import psycopg

from sari.api.areas import load_commute_data
from sari.commute.build import commute_paths, rep_points
from sari.commute.graph import parse_graph
from sari.data.snapshot import read_snapshot, write_snapshot
from sari.db.env import database_url

SOURCE = "commute-v1"
GRAPH = "commute_graph_v1.json"
WALK = "dong_station_walk_v1.json"
FILES = (GRAPH, WALK)

DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "data"


def validate_pair(files: dict[str, bytes]) -> int:
    if set(files) != set(FILES):
        raise ValueError("Unexpected commute snapshot files")

    graph_hash = hashlib.sha256(files[GRAPH]).hexdigest()
    walk = json.loads(files[WALK])

    if walk.get("graph_sha256") != graph_hash:
        raise ValueError("Commute graph hash mismatch")

    parse_graph(json.loads(files[GRAPH]))
    dongs = walk.get("dongs")

    if not isinstance(dongs, dict) or not dongs:
        raise ValueError("Missing dong walk data")

    return len(dongs)


def create_snapshot(
    root: Path,
    collected: date,
    base_date: date,
) -> Path:
    derived = root / "derived"
    folder = derived / SOURCE / collected.isoformat()

    if folder.exists() or folder.is_symlink():
        raise FileExistsError(folder)

    files = {name: (derived / name).read_bytes() for name in FILES}

    row_count = validate_pair(files)

    return write_snapshot(
        root,
        SOURCE,
        collected,
        files,
        source_url="local:backend/data/derived",
        base_date=base_date.isoformat(),
        row_count=row_count,
        area="derived",
    )


def restore_snapshot(
    folder: Path,
    destination: Path,
) -> None:
    manifest, files = read_snapshot(folder)

    if manifest["source"] != SOURCE:
        raise ValueError("Unexpected commute snapshot source")

    row_count = validate_pair(files)

    if manifest["row_count"] != row_count:
        raise ValueError("Commute snapshot row count mismatch")

    # 모든 파일을 확인한 후 복구를 시작한다.
    for name, data in files.items():
        path = destination / name

        if path.is_symlink():
            raise FileExistsError(path)

        if path.exists() and path.read_bytes() != data:
            raise FileExistsError(f"Refusing to overwrite: {path}")

    destination.mkdir(parents=True, exist_ok=True)

    for name, data in files.items():
        path = destination / name

        if not path.exists():
            with path.open("xb") as file:
                file.write(data)


def verify_representative_points(conn: psycopg.Connection, derived: Path | None = None) -> int:
    """명시한 디렉터리 또는 API가 읽는 파일을 DB 대표점과 대조한다."""
    graph, walk = commute_paths() if derived is None else (derived / GRAPH, derived / WALK)
    data = load_commute_data(graph, walk, rep_points(conn))
    return len(data.dongs)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path)

    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create")
    create.add_argument("--date", type=date.fromisoformat, required=True)
    create.add_argument("--base-date", type=date.fromisoformat, required=True)

    restore = commands.add_parser("restore")
    restore.add_argument("folder", type=Path)
    commands.add_parser("verify")

    args = parser.parse_args()
    root = args.root if args.root is not None else DEFAULT_ROOT

    if args.command == "create":
        folder = create_snapshot(
            root,
            args.date,
            args.base_date,
        )
        print(f"Commute snapshot created: {folder}")

    elif args.command == "restore":
        destination = root / "derived"
        restore_snapshot(args.folder, destination)
        print(f"Commute snapshot restored: {destination}")

    elif args.command == "verify":
        with psycopg.connect(database_url()) as conn:
            conn.read_only = True
            count = verify_representative_points(conn, root / "derived" if args.root else None)
        print(f"Commute representative points verified: {count}")


if __name__ == "__main__":
    main()
