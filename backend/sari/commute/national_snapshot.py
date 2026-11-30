"""전국도시철도운행정보 XLSX 원천 스냅샷 관리."""

import argparse
from datetime import date
from io import BytesIO
from pathlib import Path

from sari.commute.national_timetable import (
    NationalStop,
    read_national_timetable,
)
from sari.data.snapshot import read_snapshot, write_snapshot

SOURCE = "national-rail-timetable"
FILENAME = "national_rail_timetable.xlsx"
SOURCE_URL = "https://www.data.go.kr/data/15013206/standard.do"

DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "data"


def count_source_rows(data: bytes) -> int:
    from openpyxl import load_workbook

    workbook = load_workbook(
        BytesIO(data),
        read_only=True,
        data_only=True,
    )

    try:
        sheet = workbook.worksheets[0]

        return sum(
            1
            for row in sheet.iter_rows(
                min_row=2,
                values_only=True,
            )
            if any(value is not None for value in row)
        )
    finally:
        workbook.close()


def create_national_snapshot(
    root: Path,
    source: Path,
    collected: date,
    base_date: str,
) -> Path:
    folder = root / "raw" / SOURCE / collected.isoformat()

    if folder.exists() or folder.is_symlink():
        raise FileExistsError(folder)

    if source.suffix.lower() != ".xlsx":
        raise ValueError("XLSX file required")

    data = source.read_bytes()
    row_count = count_source_rows(data)

    if row_count <= 0:
        raise ValueError("Empty national timetable")

    return write_snapshot(
        root,
        SOURCE,
        collected,
        {FILENAME: data},
        source_url=SOURCE_URL,
        base_date=base_date,
        row_count=row_count,
    )


def read_national_snapshot(
    path: Path,
) -> tuple[list[NationalStop], dict[str, int]]:
    if path.name != FILENAME:
        raise ValueError("Unexpected national timetable filename")

    manifest, files = read_snapshot(path.parent)

    if manifest["source"] != SOURCE:
        raise ValueError("Unexpected national timetable source")

    if set(files) != {FILENAME}:
        raise ValueError("Unexpected national timetable files")

    return read_national_timetable(BytesIO(files[FILENAME]))


def main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument("source", type=Path)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--base-date", required=True)

    args = parser.parse_args()

    folder = create_national_snapshot(
        args.root,
        args.source,
        args.date,
        args.base_date,
    )

    print(f"National timetable snapshot created: {folder}")


if __name__ == "__main__":
    main()
