from pathlib import Path
import shutil

root = Path(__file__).resolve().parent.parent
backend = root / "backend"
target = root / "infra" / ".lambda-src"

if not (backend / "sari" / "api" / "main.py").is_file():
    raise RuntimeError("Lambda API source not found")

if not (backend / "requirements.txt").is_file():
    raise RuntimeError("requirements.txt not found")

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

print(f"Lambda source prepared: {target}")
