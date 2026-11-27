import json
from datetime import date

import pytest

from sari.commute import collect
from sari.data.snapshot import read_snapshot

SERVICE = collect.MASTER_SERVICE


def response(rows, total=None):
    return json.dumps(
        {
            SERVICE: {
                "RESULT": {"CODE": "INFO-000"},
                "list_total_count": (len(rows) if total is None else total),
                "row": rows,
            }
        }
    ).encode("utf-8")


def test_decode_success():
    total, rows = collect.decode_page(response([{"id": "1"}]), SERVICE)

    assert total == 1
    assert rows == [{"id": "1"}]


def test_decode_no_data():
    raw = json.dumps({"RESULT": {"CODE": "INFO-200"}}).encode("utf-8")

    assert collect.decode_page(raw, SERVICE) == (0, [])


def test_decode_api_error():
    raw = json.dumps({"RESULT": {"CODE": "ERROR-300"}}).encode("utf-8")

    with pytest.raises(RuntimeError):
        collect.decode_page(raw, SERVICE)


def test_decode_invalid_total():
    with pytest.raises(ValueError):
        collect.decode_page(
            response([{"id": "1"}], total=0),
            SERVICE,
        )


def test_collect_multiple_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "PAGE_SIZE", 2)

    pages = {
        1: response([{"id": "1"}, {"id": "2"}], total=3),
        2: response([{"id": "3"}], total=3),
    }

    monkeypatch.setattr(
        collect,
        "fetch_page",
        lambda service, page, params: pages[page],
    )

    files, rows = collect.collect_pages(tmp_path, SERVICE, (), "master")

    assert len(files) == 2
    assert len(rows) == 3


def test_resume_without_new_request(tmp_path, monkeypatch):
    raw = response([{"id": "1"}])

    monkeypatch.setattr(
        collect,
        "fetch_page",
        lambda *args: raw,
    )

    first = collect.collect_pages(tmp_path, SERVICE, (), "master")

    def fail(*args):
        pytest.fail("캐시가 있는데 API를 다시 요청했다")

    monkeypatch.setattr(collect, "fetch_page", fail)

    second = collect.collect_pages(tmp_path, SERVICE, (), "master")

    assert first == second


def test_changed_total_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "PAGE_SIZE", 2)

    pages = {
        1: response([{"id": "1"}, {"id": "2"}], total=3),
        2: response([{"id": "3"}], total=4),
    }

    monkeypatch.setattr(
        collect,
        "fetch_page",
        lambda service, page, params: pages[page],
    )

    with pytest.raises(ValueError, match="총건수"):
        collect.collect_pages(tmp_path, SERVICE, (), "master")


def test_missing_rows_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "PAGE_SIZE", 2)

    monkeypatch.setattr(
        collect,
        "fetch_page",
        lambda *args: response([{"id": "1"}], total=3),
    )

    with pytest.raises(ValueError, match="행 수"):
        collect.collect_pages(tmp_path, SERVICE, (), "master")


def test_snapshot_preserves_original_bytes(tmp_path):
    raw = response([{"id": "1"}])
    files = {"master_0001.json": raw}

    folder = collect.save_snapshot(
        tmp_path,
        collect.MASTER_SOURCE,
        date(2026, 11, 27),
        files,
        collect.MASTER_URL,
        1,
        "2026-11-27",
    )

    manifest, saved = read_snapshot(folder)

    assert manifest["row_count"] == 1
    assert saved == files


def test_existing_snapshot_is_not_overwritten(tmp_path):
    args = (
        tmp_path,
        collect.MASTER_SOURCE,
        date(2026, 11, 27),
        {"master_0001.json": response([{"id": "1"}])},
        collect.MASTER_URL,
        1,
        "2026-11-27",
    )

    collect.save_snapshot(*args)

    with pytest.raises(FileExistsError):
        collect.save_snapshot(*args)


def test_timetable_collects_only_supported_lines(tmp_path, monkeypatch):
    from types import SimpleNamespace

    stations = [
        SimpleNamespace(code="0150", line="1", name="서울"),
        SimpleNamespace(code="9999", line="GTX", name="미지원역"),
    ]

    monkeypatch.setattr(
        collect,
        "read_snapshot",
        lambda folder: (
            {"source": collect.MASTER_SOURCE, "row_count": 2},
            {"master.json": b"master"},
        ),
    )

    monkeypatch.setattr(
        collect,
        "parse_station_master",
        lambda raw: stations,
    )

    requested = []

    def fake_collect_pages(work, service, params, prefix):
        requested.append(params)

        return {
            f"{prefix}_0001.json": b"timetable",
        }, [
            {
                "STATION_CD": params[0],
                "WEEK_TAG": params[1],
                "INOUT_TAG": params[2],
            }
        ]

    monkeypatch.setattr(collect, "collect_pages", fake_collect_pages)
    monkeypatch.setattr(collect, "parse_timetable", lambda raw: [object()])
    monkeypatch.setattr(collect, "save_snapshot", lambda *args: tmp_path)

    collect.collect_timetable(
        tmp_path,
        date(2026, 11, 27),
        tmp_path,
    )

    assert requested == [
        ("0150", "1", "1"),
        ("0150", "1", "2"),
    ]
