from datetime import date, time

import pytest
from openpyxl import Workbook

from sari.commute.national_snapshot import (
    create_national_snapshot,
    read_national_snapshot,
)
from sari.commute.national_timetable import read_national_timetable
from sari.data.snapshot import read_snapshot


def make_workbook(path, rows):
    workbook = Workbook()
    sheet = workbook.active

    sheet.append([f"column_{i}" for i in range(10)])

    for row in rows:
        sheet.append(row)

    workbook.save(path)
    workbook.close()


def test_read_national_timetable_xlsx(tmp_path):
    path = tmp_path / "timetable.xlsx"

    make_workbook(
        path,
        [
            (
                "T001",
                "R001",
                "수도권 도시철도 7호선",
                "장암",
                "도봉산",
                "일반",
                "평일",
                "장암",
                None,
                time(7, 10),
            ),
            (
                "T001",
                "R001",
                "수도권 도시철도 7호선",
                "장암",
                "도봉산",
                "일반",
                "평일",
                "도봉산",
                time(7, 13),
                None,
            ),
        ],
    )

    stops, counts = read_national_timetable(path)

    assert len(stops) == 2
    assert counts == {"7": 2}
    assert stops[0].station == "장암"
    assert stops[0].minute == 430
    assert stops[1].station == "도봉산"
    assert stops[1].minute == 433


def test_read_national_timetable_ignores_non_weekday(tmp_path):
    path = tmp_path / "timetable.xlsx"

    make_workbook(
        path,
        [
            (
                "T001",
                "R001",
                "수도권 도시철도 7호선",
                "장암",
                "도봉산",
                "일반",
                "토요일",
                "장암",
                None,
                time(7, 10),
            ),
        ],
    )

    stops, counts = read_national_timetable(path)

    assert stops == []
    assert counts == {}


def test_read_national_timetable_reports_invalid_row(tmp_path):
    path = tmp_path / "invalid.xlsx"

    make_workbook(
        path,
        [
            (
                "T001",
                "R001",
                "수도권 도시철도 7호선",
                "장암",
                "도봉산",
                "일반",
                "평일",
                "장암",
                None,
                "99:99",
            ),
        ],
    )

    with pytest.raises(ValueError, match="XLSX 2행 파싱 실패"):
        read_national_timetable(path)


def test_create_and_read_national_snapshot(tmp_path):
    source = tmp_path / "original.xlsx"

    make_workbook(
        source,
        [
            (
                "T001",
                "R001",
                "수도권 도시철도 7호선",
                "장암",
                "도봉산",
                "일반",
                "평일",
                "장암",
                None,
                time(7, 10),
            ),
        ],
    )

    folder = create_national_snapshot(
        tmp_path / "data",
        source,
        date(2026, 11, 27),
        "unknown",
    )

    manifest, files = read_snapshot(folder)

    assert manifest["source"] == "national-rail-timetable"
    assert manifest["row_count"] == 1
    assert files["national_rail_timetable.xlsx"] == source.read_bytes()

    stops, counts = read_national_snapshot(folder / "national_rail_timetable.xlsx")

    assert len(stops) == 1
    assert counts == {"7": 1}

    with pytest.raises(FileExistsError):
        create_national_snapshot(
            tmp_path / "data",
            source,
            date(2026, 11, 27),
            "unknown",
        )

    # 스냅샷의 XLSX 파일을 변조한다.
    (folder / "national_rail_timetable.xlsx").write_bytes(b"corrupted")

    with pytest.raises(ValueError):
        read_national_snapshot(folder / "national_rail_timetable.xlsx")

    assert source.is_file()


def test_reject_xlsx_without_manifest(tmp_path):
    path = tmp_path / "national_rail_timetable.xlsx"
    make_workbook(path, [])

    with pytest.raises(FileNotFoundError):
        read_national_snapshot(path)
