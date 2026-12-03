"""원본 스냅샷: `raw/<출처>/<수집일 YYYY-MM-DD>/` 아래 원본 파일과 manifest.json(docs/plan.md 3장).

로컬 배치 결과(예상 월세 예측 등)는 같은 규칙으로 `derived/<출처>/<날짜>/`에 쓴다.
로컬 경로 기준으로 쓴다. S3에는 같은 상대 경로로 올린다(`aws s3 cp --recursive`).
"""

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

MANIFEST = "manifest.json"
AREAS = ("raw", "derived")
# fullmatch로 쓴다(`$`는 끝 줄바꿈 앞에서도 맞는다). 적재 Lambda도 같은 규칙으로 S3 키를 검사한다.
SOURCE_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def s3_file_name(name: str, digest: object) -> str:
    """원본 바이트가 달라진 재수집에서도 기존 객체와 충돌하지 않는 이름."""
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError(f"manifest의 SHA-256 형식 오류: {name}")
    return f"{digest}-{name}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_snapshot(
    root: Path,
    source: str,
    collected: date,
    files: Mapping[str, bytes],
    *,
    source_url: str,
    base_date: str,
    row_count: int,
    area: str = "raw",
) -> Path:
    if area not in AREAS:
        raise ValueError(f"스냅샷 영역은 {AREAS} 중 하나다: {area!r}")
    if not SOURCE_RE.fullmatch(source):
        raise ValueError(f"출처 이름이 규칙에 맞지 않는다: {source!r}")
    for name in files:
        if not FILE_RE.fullmatch(name) or name == MANIFEST:
            raise ValueError(f"파일 이름이 규칙에 맞지 않는다: {name!r}")

    folder = root / area / source / collected.isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    manifest = {
        "source": source,
        "source_url": source_url,
        "base_date": base_date,
        "collected": collected.isoformat(),
        "row_count": row_count,
        "files": {name: _sha256(data) for name, data in files.items()},
    }
    (folder / MANIFEST).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return folder


def read_manifest(folder: Path) -> dict[str, Any]:
    """manifest를 읽고 파일 이름을 모두 검사한다. 원본은 read_file로 하나씩 읽는다."""
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    for name in manifest["files"]:
        if not FILE_RE.fullmatch(name):
            raise ValueError(f"manifest의 파일 이름이 규칙에 맞지 않는다: {name!r}")
    return manifest


def read_file(folder: Path, manifest: Mapping[str, Any], name: str) -> bytes:
    """manifest에 있는 원본 한 파일을 읽고 sha256을 확인한다. 다르면 ValueError."""
    if not FILE_RE.fullmatch(name) or name not in manifest["files"]:
        raise ValueError(f"manifest에 없는 파일이다: {name!r}")
    path = folder / name
    if manifest.get("s3_file_layout") == "sha256":
        addressed = folder / s3_file_name(name, manifest["files"][name])
        if addressed.is_file():
            path = addressed
    data = path.read_bytes()
    if _sha256(data) != manifest["files"][name]:
        raise ValueError(f"sha256 불일치: {name}")
    return data


def read_snapshot(folder: Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    """manifest와 원본 바이트를 모두 읽고 sha256을 확인한다. 다르면 ValueError.

    큰 스냅샷은 read_manifest·read_file로 나눠 읽는다(sari.data.rent는 계약월씩 읽는다).
    """
    manifest = read_manifest(folder)
    return manifest, {name: read_file(folder, manifest, name) for name in manifest["files"]}
