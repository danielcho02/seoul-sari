from pathlib import Path
import shutil

root = Path(__file__).resolve().parent.parent
backend = root / "backend"
target = root / "infra" / ".lambda-src"

derived = backend / "data" / "derived"

commute_files = (
    "commute_graph_v1.json",
    "dong_station_walk_v1.json",
)

if not (backend / "sari" / "api" / "main.py").is_file():
    raise RuntimeError("Lambda API source not found")

if not (backend / "requirements.txt").is_file():
    raise RuntimeError("requirements.txt not found")

for name in commute_files:
    if not (derived / name).is_file():
        raise RuntimeError(f"Commute data not found: {derived / name}")

if target.is_symlink():
    raise RuntimeError("Build target must not be a symbolic link")

if target.exists():
    shutil.rmtree(target)

shutil.copytree(
    backend / "sari",
    target / "sari",
    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
)

shutil.copy2(
    backend / "requirements.txt",
    target / "requirements.txt",
)

target_derived = target / "data" / "derived"
target_derived.mkdir(parents=True, exist_ok=True)

for name in commute_files:
    source = derived / name
    destination = target_derived / name

    shutil.copy2(source, destination)

    if source.read_bytes() != destination.read_bytes():
        raise RuntimeError(f"Commute data copy mismatch: {name}")

    print(f"Commute data included: {name} ({destination.stat().st_size} bytes)")

print(f"Lambda source prepared: {target}")