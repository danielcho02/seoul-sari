"""행정동↔법정동 매핑(행정안전부 jscode20260701, KIKmix) 수집·적재 (S1a).

    uv run python -m sari.data.kikmix fetch                # raw/kikmix/<오늘>/ 스냅샷(원본 zip)
    uv run python -m sari.data.kikmix load <스냅샷 폴더>   # adm_beop_map 적재(멱등)

zip은 디스크에 풀지 않고 KIKmix 파일 하나만 메모리에서 읽는다. adm_dong을 먼저 적재해야 한다.
"""

import argparse
import io
import logging
import re
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import psycopg

from sari.data.adm_dong import BASE_DATE, REPO_ROOT, LoadHeldError
from sari.data.guard import plan_unit_replacements
from sari.data.snapshot import read_snapshot, write_snapshot
from sari.db.env import database_url
from sari.db.rows import fetch_one

logger = logging.getLogger(__name__)

SOURCE = "kikmix"
ARCHIVE_FILE = "jscode20260701.zip"
MEMBER = "jscode20260701/KIKmix.20260701"
# 행정안전부 게시글 "행정기관(행정동) 및 관할구역(법정동) 변경내역(2026.7.1. 시행)" 첨부 1번
SOURCE_URL = "https://www.mois.go.kr/cmm/fms/FileDown.do?atchFileId=FILE_00146280tlU2Y2B&fileSn=0"
EXPECTED_BEOP = 467

# 행정동코드 지역명(시도 시군구 읍면동) 법정동코드 동리명 생성일자 [말소일자]
_LINE = re.compile(r"^(\d{10}) (.*?)\s*(\d{10}) (\S+)\s+(\d{8})(?:\s+(\d{8}))?\s*$")


@dataclass(frozen=True)
class BeopRow:
    adm_cd10: str
    beop_cd10: str
    beop_name: str


@dataclass(frozen=True)
class BeopLoadResult:
    rows: int
    beop_count: int
    checksum: str


def parse_seoul_mapping(text: str) -> list[BeopRow]:
    """서울 읍면동 단위 행정동 ↔ 법정동 행만 남긴다. 시도·구 단위 행과 말소 행은 뺀다."""
    rows: dict[tuple[str, str], BeopRow] = {}
    for line in text.splitlines()[1:]:
        if not line.startswith("11"):
            continue
        match = _LINE.match(line)
        if not match:
            raise ValueError(f"KIKmix 줄 형식 오류: {line.strip()!r}")
        adm_cd10, _region, beop_cd10, beop_name, _created, deleted = match.groups()
        # 끝 5자리가 0이면 시도·시군구 단위 코드다.
        if deleted or adm_cd10.endswith("00000") or beop_cd10.endswith("00000"):
            continue
        rows[(adm_cd10, beop_cd10)] = BeopRow(adm_cd10, beop_cd10, beop_name)
    return list(rows.values())


def _read_member(archive: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        return z.read(MEMBER).decode("cp949")


_CHECKSUM = """
SELECT md5(string_agg(adm_cd10 || beop_cd10 || beop_name, ',' ORDER BY adm_cd10, beop_cd10))
FROM adm_beop_map
"""


def load_beop_map(
    conn: psycopg.Connection, snapshot_dir: Path, expected_beop: int = EXPECTED_BEOP
) -> BeopLoadResult:
    manifest, files = read_snapshot(snapshot_dir)
    if manifest["base_date"] != BASE_DATE:
        raise ValueError(f"기준일이 {BASE_DATE}가 아니다: {manifest['base_date']}")
    rows = parse_seoul_mapping(_read_member(files[ARCHIVE_FILE]))
    beop_count = len({r.beop_cd10 for r in rows})
    if beop_count != expected_beop:
        raise ValueError(f"법정동 수 {beop_count}가 기대값 {expected_beop}와 다르다")

    codes = sorted({r.adm_cd10 for r in rows})
    snapshot = "/".join(snapshot_dir.resolve().parts[-3:])
    with conn.transaction():
        previous = conn.execute(
            "SELECT row_count FROM load_unit WHERE source = %s AND unit = %s", (SOURCE, BASE_DATE)
        ).fetchone()
        before = previous[0] if previous else 0
        if plan_unit_replacements({BASE_DATE: before}, {BASE_DATE: len(rows)}).held:
            raise LoadHeldError(f"{SOURCE} {BASE_DATE}: 행 수 {before} → {len(rows)}")

        unknown = conn.execute(
            "SELECT c FROM unnest(%s::text[]) AS c EXCEPT SELECT adm_cd10 FROM adm_dong ORDER BY 1",
            (codes,),
        ).fetchall()
        if unknown:
            raise ValueError(f"adm_dong에 없는 행정동: {', '.join(u[0] for u in unknown)}")
        unmapped = conn.execute(
            "SELECT adm_cd10 FROM adm_dong EXCEPT SELECT unnest(%s::text[]) ORDER BY 1", (codes,)
        ).fetchall()
        if unmapped:
            raise ValueError(f"매핑 없는 행정동: {', '.join(u[0] for u in unmapped)}")

        # 매핑은 기준일 하나에 대한 전체 집합이므로 통째로 바꾼다.
        conn.execute("DELETE FROM adm_beop_map")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO adm_beop_map (adm_cd10, beop_cd10, beop_name, code_base_date)"
                " VALUES (%s, %s, %s, %s)",
                [(r.adm_cd10, r.beop_cd10, r.beop_name, BASE_DATE) for r in rows],
            )
        (checksum,) = fetch_one(conn, _CHECKSUM)
        conn.execute(
            "INSERT INTO load_unit (source, unit, row_count, checksum, snapshot)"
            " VALUES (%s, %s, %s, %s, %s)"
            " ON CONFLICT (source, unit) DO UPDATE SET row_count = EXCLUDED.row_count,"
            " checksum = EXCLUDED.checksum, snapshot = EXCLUDED.snapshot, loaded_at = now()",
            (SOURCE, BASE_DATE, len(rows), checksum, snapshot),
        )
    result = BeopLoadResult(rows=len(rows), beop_count=beop_count, checksum=checksum)
    logger.info("adm_beop_map loaded: %s", result)
    return result


def fetch(root: Path, today: date) -> Path:
    # 고정 https URL만 연다.
    with urllib.request.urlopen(SOURCE_URL, timeout=120) as res:  # noqa: S310
        archive = res.read()
    rows = parse_seoul_mapping(_read_member(archive))
    return write_snapshot(
        root,
        SOURCE,
        today,
        {ARCHIVE_FILE: archive},
        source_url=SOURCE_URL,
        base_date=BASE_DATE,
        row_count=len(rows),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.data.kikmix")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_fetch = sub.add_parser("fetch")
    p_fetch.add_argument("--root", type=Path, default=REPO_ROOT / "data")
    p_load = sub.add_parser("load")
    p_load.add_argument("snapshot", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "fetch":
        logger.info("snapshot written: %s", fetch(args.root, date.today()))
        return
    with psycopg.connect(database_url()) as conn:
        load_beop_map(conn, args.snapshot)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
