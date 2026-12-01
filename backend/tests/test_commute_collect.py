import json
from datetime import date
from unittest.mock import MagicMock, Mock
from urllib.error import HTTPError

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


def prepare_csv_inputs(tmp_path, monkeypatch):
    incoming = tmp_path / "raw" / "_incoming"
    incoming.mkdir(parents=True)

    (incoming / "metro_coords.csv").write_bytes(b"coords")
    (incoming / "metro_intervals.csv").write_bytes(b"intervals")

    monkeypatch.setattr(collect, "parse_metro_coords", lambda raw: [object()])
    monkeypatch.setattr(collect, "parse_intervals", lambda raw: [object()])

    return incoming


def test_csv_validates_both_before_saving(tmp_path, monkeypatch):
    prepare_csv_inputs(tmp_path, monkeypatch)

    monkeypatch.setattr(collect, "parse_intervals", lambda raw: [])

    with pytest.raises(ValueError, match="빈 CSV"):
        collect.collect_csv(
            tmp_path,
            date(2026, 11, 27),
            "2025-08-14",
            "2024-08-10",
        )

    assert not (tmp_path / "raw" / "seoul-metro-coords").exists()

    assert not (tmp_path / "raw" / "seoul-metro-intervals").exists()


def test_csv_collect_resumes_after_partial_save(tmp_path, monkeypatch):
    prepare_csv_inputs(tmp_path, monkeypatch)

    args = (
        tmp_path,
        date(2026, 11, 27),
        "2025-08-14",
        "2024-08-10",
    )

    original_save = collect.save_snapshot

    def fail_second(root, source, *args):
        if source == "seoul-metro-intervals":
            raise OSError("simulated save failure")

        return original_save(root, source, *args)

    monkeypatch.setattr(collect, "save_snapshot", fail_second)

    with pytest.raises(OSError):
        collect.collect_csv(*args)

    coords = tmp_path / "raw" / "seoul-metro-coords" / "2026-11-27"

    before = read_snapshot(coords)

    monkeypatch.setattr(collect, "save_snapshot", original_save)

    collect.collect_csv(*args)

    assert read_snapshot(coords) == before

    intervals = tmp_path / "raw" / "seoul-metro-intervals" / "2026-11-27"

    manifest, files = read_snapshot(intervals)

    assert manifest["row_count"] == 1
    assert files == {"metro_intervals.csv": b"intervals"}


def test_csv_identical_snapshot_can_be_reused(tmp_path, monkeypatch):
    prepare_csv_inputs(tmp_path, monkeypatch)

    args = (
        tmp_path,
        date(2026, 11, 27),
        "2025-08-14",
        "2024-08-10",
    )

    collect.collect_csv(*args)

    def fail(*args, **kwargs):
        pytest.fail("동일한 스냅샷을 다시 저장했다")

    monkeypatch.setattr(collect, "save_snapshot", fail)

    collect.collect_csv(*args)


def test_csv_changed_snapshot_is_rejected(tmp_path, monkeypatch):
    incoming = prepare_csv_inputs(tmp_path, monkeypatch)

    args = (
        tmp_path,
        date(2026, 11, 27),
        "2025-08-14",
        "2024-08-10",
    )

    collect.collect_csv(*args)

    coords = tmp_path / "raw" / "seoul-metro-coords" / "2026-11-27"

    before = read_snapshot(coords)

    (incoming / "metro_coords.csv").write_bytes(b"changed coords")

    with pytest.raises(FileExistsError, match="불일치"):
        collect.collect_csv(*args)

    assert read_snapshot(coords) == before


def test_csv_changed_base_date_is_rejected(tmp_path, monkeypatch):
    prepare_csv_inputs(tmp_path, monkeypatch)

    collect.collect_csv(
        tmp_path,
        date(2026, 11, 27),
        "2025-08-14",
        "2024-08-10",
    )

    with pytest.raises(FileExistsError, match="불일치"):
        collect.collect_csv(
            tmp_path,
            date(2026, 11, 27),
            "2025-08-15",
            "2024-08-10",
        )


@pytest.fixture
def fake_http(monkeypatch):
    monkeypatch.setenv("SARI_ALLOW_INSECURE_SEOUL_API", "1")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "fake/key")

    opener = Mock()
    sleep = Mock()

    monkeypatch.setattr(collect, "get_opener", lambda: opener)
    monkeypatch.setattr(collect.time, "sleep", sleep)

    return opener, sleep


def test_fetch_page_returns_original_bytes(fake_http):
    opener, sleep = fake_http

    raw = response([{"id": "1"}])

    http_response = MagicMock()
    http_response.__enter__.return_value.read.return_value = raw

    opener.open.return_value = http_response

    assert collect.fetch_page(SERVICE, 2) == raw

    opener.open.assert_called_once_with(
        f"{collect.API_HOST}/fake%2Fkey/json/{SERVICE}/1001/2000/",
        timeout=35,
    )

    sleep.assert_called_once_with(collect.REQUEST_DELAY)


def test_fetch_page_retries_timeout(fake_http):
    opener, sleep = fake_http

    raw = response([{"id": "1"}])

    http_response = MagicMock()
    http_response.__enter__.return_value.read.return_value = raw

    opener.open.side_effect = [
        TimeoutError(),
        http_response,
    ]

    assert collect.fetch_page(SERVICE, 1) == raw
    assert opener.open.call_count == 2

    assert [call.args[0] for call in sleep.call_args_list] == [2, collect.REQUEST_DELAY]


def test_fetch_page_retries_at_most_three_times(fake_http):
    opener, sleep = fake_http

    opener.open.side_effect = TimeoutError()

    with pytest.raises(
        RuntimeError,
        match="TimeoutError",
    ):
        collect.fetch_page(SERVICE, 1)

    assert opener.open.call_count == 3

    assert [call.args[0] for call in sleep.call_args_list] == [2, 4]


def test_fetch_page_does_not_retry_redirect(fake_http):
    opener, sleep = fake_http

    opener.open.side_effect = HTTPError(
        collect.API_HOST,
        302,
        "Found",
        {},
        None,
    )

    with pytest.raises(RuntimeError, match="HTTP 302"):
        collect.fetch_page(SERVICE, 1)

    opener.open.assert_called_once()
    sleep.assert_not_called()


def test_fetch_page_requires_http_permission(fake_http, monkeypatch):
    opener, _ = fake_http

    monkeypatch.delenv(
        "SARI_ALLOW_INSECURE_SEOUL_API",
        raising=False,
    )

    with pytest.raises(RuntimeError):
        collect.fetch_page(SERVICE, 1)

    opener.open.assert_not_called()


def test_fetch_page_rejects_other_host(fake_http, monkeypatch):
    opener, _ = fake_http

    monkeypatch.setattr(
        collect,
        "API_HOST",
        "http://example.com:8088",
    )

    with pytest.raises(
        ValueError,
        match="허용되지 않은 서울시 API 주소",
    ):
        collect.fetch_page(SERVICE, 1)

    opener.open.assert_not_called()
