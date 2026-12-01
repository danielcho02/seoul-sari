import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
TARGET = ROOT / "infra" / ".lambda-src"
DERIVED = BACKEND / "data" / "derived"

COMMUTE_FILES = (
    "commute_graph_v1.json",
    "dong_station_walk_v1.json",
)


def validate_commute_data() -> None:
    for name in COMMUTE_FILES:
        if not (DERIVED / name).is_file():
            raise RuntimeError(f"Commute data not found: {DERIVED / name}")

    graph_path = DERIVED / COMMUTE_FILES[0]
    walk_path = DERIVED / COMMUTE_FILES[1]

    graph_hash = hashlib.sha256(graph_path.read_bytes()).hexdigest()
    walk_data = json.loads(walk_path.read_text(encoding="utf-8"))

    if walk_data.get("graph_sha256") != graph_hash:
        raise RuntimeError("Commute graph hash mismatch")


def prepare_package(destination: Path, include_commute: bool) -> None:
    shutil.copytree(
        BACKEND / "sari",
        destination / "sari",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )

    shutil.copy2(
        BACKEND / "requirements.txt",
        destination / "requirements.txt",
    )

    if include_commute:
        target_derived = destination / "data" / "derived"
        target_derived.mkdir(parents=True, exist_ok=True)

        for name in COMMUTE_FILES:
            source = DERIVED / name
            target = target_derived / name

            shutil.copy2(source, target)

            if source.read_bytes() != target.read_bytes():
                raise RuntimeError(f"Commute data copy mismatch: {name}")

            print(f"Commute data included: {name} ({target.stat().st_size} bytes)")

    print(f"Lambda source prepared: {destination}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--common-only", action="store_true")
    args = parser.parse_args()

    if not (BACKEND / "sari" / "api" / "main.py").is_file():
        raise RuntimeError("Lambda API source not found")

    if not (BACKEND / "requirements.txt").is_file():
        raise RuntimeError("requirements.txt not found")

    if TARGET.is_symlink():
        raise RuntimeError("Build target must not be a symbolic link")

    if not args.common_only:
        validate_commute_data()

    if TARGET.exists():
        shutil.rmtree(TARGET)

    prepare_package(
        TARGET / "common",
        include_commute=not args.common_only,
    )

    if not args.common_only:
        prepare_package(TARGET / "api", include_commute=True)


if __name__ == "__main__":
    main()
