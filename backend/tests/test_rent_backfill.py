"""전월세 백필 수집기의 완료·중단·재개·변경 감지 테스트."""

import json
from datetime import date, datetime
from http.client import IncompleteRead
from threading import Barrier, Lock
from unittest.mock import Mock

import pytest

from sari.data import rent_backfill, rent_collect
from sari.data.rent_clean import API_KEY
from sari.data.rent_source import (
    iter_complete_months,
    iter_requested_months,
    recent_closed_months,
)
from sari.data.snapshot import read_manifest
from tests.test_rent_clean import raw_row

START = "2026-09"
END = "2026-10"
SOURCE = "seoul-rent-backfill-2026-09-2026-10"


@pytest.fixture(autouse=True)
def mock_api_key(monkeypatch):
    """실제 인증키 없이 백필 수집기를 테스트한다."""
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "test-api-key")


def make_page(
    contract_day: str,
    floor: str,
    total: int = 4000,
    row_count: int = 1000,
):
    """실제 API 응답 구조의 합성 페이지를 생성한다."""
    rows = [raw_row(CTRT_DAY=contract_day, FLR=floor) for _ in range(row_count)]

    payload = {
        API_KEY: {
            "RESULT": {"CODE": "INFO-000"},
            "list_total_count": total,
            "row": rows,
        }
    }

    raw = json.dumps(
        payload,
        ensure_ascii=False,
    ).encode("utf-8")

    return raw, total, rows


@pytest.fixture
def pages():
    return {
        1: make_page("20261120", "1"),
        2: make_page("20261015", "2"),
        3: make_page("20260915", "3"),
        4: make_page("20260831", "4"),
    }


def paths(root):
    """날짜와 분리된 작업 경로 및 최종 스냅샷 경로."""
    base = root / "raw"
    work = base / ".rent-backfill-work" / SOURCE
    final = base / SOURCE / date.today().isoformat()
    return work, final


# -------------------------------------------------------
# 1. 정상 수집 및 재개
# -------------------------------------------------------


def test_backfill_success(tmp_path, monkeypatch, pages):
    """양쪽 월 경계를 확인하면 최종 스냅샷을 생성한다."""
    calls = []

    def fake_fetch(key, page):
        calls.append(page)
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    rent_backfill.main(
        ["--start-month", START, "--end-month", END, "--max-pages", "4", "--root", str(tmp_path)]
    )

    work, final = paths(tmp_path)

    assert final.is_dir()
    assert not work.exists()

    # 최초 수집 4페이지 + 전체 재확인 4페이지
    assert calls == [1, 2, 3, 4, 1, 2, 3, 4]

    manifest = read_manifest(final)
    assert "collection_mode" not in manifest
    months = list(iter_complete_months(final, manifest))

    assert [month for month, _ in months] == [
        "2026-10",
        "2026-09",
    ]
    assert manifest["row_count"] == 4000
    assert len(manifest["files"]) == 4
    assert manifest["source_consistency"] == "two_pass_checked_not_atomic"


def test_incomplete_backfill_can_resume(tmp_path, monkeypatch, pages):
    """2페이지에서 중단한 뒤 저장 파일을 재사용한다."""
    calls = []

    def fake_fetch(key, page):
        calls.append(page)
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    # 2페이지까지만 수집하므로 미완료 예외가 발생해야 한다.
    with pytest.raises(
        rent_backfill.IncompleteBackfillError,
        match="백필 미완료",
    ):
        rent_backfill.collect(START, END, 2, tmp_path)

    work, final = paths(tmp_path)

    assert work.is_dir()
    assert not final.exists()
    assert len(list(work.glob("page_*.json"))) == 2

    calls.clear()

    # 기존 1, 2페이지를 재사용하고 나머지를 수집
    rent_backfill.collect(START, END, 4, tmp_path)

    assert final.is_dir()
    assert not work.exists()

    # 첫 페이지 재개 확인 + 새 페이지 3,4
    # + 전체 페이지 1,2,3,4 재확인
    assert calls == [1, 3, 4, 1, 2, 3, 4]


# -------------------------------------------------------
# 2. 원천 변경 및 캐시 변조 감지
# -------------------------------------------------------


def test_changed_first_page_rejects_resume(tmp_path, monkeypatch, pages):
    """재개 전에 첫 페이지가 변경되면 혼합 수집을 막는다."""

    def fake_fetch(key, page):
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    with pytest.raises(
        rent_backfill.IncompleteBackfillError,
        match="백필 미완료",
    ):
        rent_backfill.collect(START, END, 2, tmp_path)

    # 첫 페이지의 실제 거래 내용을 변경한다.
    pages[1] = make_page("20261120", "9")

    with pytest.raises(
        RuntimeError,
        match="첫 페이지가 변경",
    ):
        rent_backfill.collect(START, END, 4, tmp_path)

    work, final = paths(tmp_path)

    assert work.is_dir()
    assert not final.exists()


def test_changed_first_page_rejects_completion(tmp_path, monkeypatch, pages):
    """수집 완료 직전 첫 페이지가 변경되면 확정하지 않는다."""
    first_page_calls = 0

    def fake_fetch(key, page):
        nonlocal first_page_calls

        if page == 1:
            first_page_calls += 1

            if first_page_calls == 2:
                return make_page("20261120", "9")

        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    with pytest.raises(
        RuntimeError,
        match="1페이지 API 응답 변경",
    ):
        rent_backfill.collect(START, END, 4, tmp_path)

    work, final = paths(tmp_path)

    assert work.is_dir()
    assert not final.exists()


def test_corrupted_cached_middle_page_is_rejected(tmp_path, monkeypatch, pages):
    """재개할 때 저장된 중간 페이지가 변조되면 거부한다."""

    def fake_fetch(key, page):
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    # 2페이지 수집 후 중단
    with pytest.raises(
        rent_backfill.IncompleteBackfillError,
        match="백필 미완료",
    ):
        rent_backfill.collect(START, END, 2, tmp_path)

    work, final = paths(tmp_path)

    # 저장된 2페이지의 JSON을 변경하되 체크섬은 유지
    cached = work / "page_000002.json"
    cached.write_bytes(make_page("20261015", "9")[0])

    # 체크섬이 일치하지 않으므로 재개를 거부해야 한다.
    with pytest.raises(
        RuntimeError,
        match="체크섬 불일치",
    ):
        rent_backfill.collect(START, END, 4, tmp_path)

    assert work.exists()
    assert not final.exists()


def test_changed_middle_server_page_rejects_completion(tmp_path, monkeypatch, pages):
    """서버의 중간 페이지가 변경되면 스냅샷 확정을 거부한다."""
    calls = {}

    def fake_fetch(key, page):
        calls[page] = calls.get(page, 0) + 1

        # 2페이지 재조회 시 서버 응답 변경
        if page == 2 and calls[page] == 2:
            return make_page("20261015", "9")

        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    with pytest.raises(
        RuntimeError,
        match="2페이지 API 응답 변경",
    ):
        rent_backfill.collect(START, END, 4, tmp_path)

    work, final = paths(tmp_path)

    assert work.exists()
    assert not final.exists()
    assert calls[2] == 2


@pytest.mark.parametrize(("changed", "day"), [(1, "20261120"), (2, "20261015")])
def test_restart_archives_stale_work_and_collects_stable_source(
    tmp_path, monkeypatch, pages, changed, day
):
    fetch = Mock(side_effect=lambda key, page: pages[page])
    monkeypatch.setattr(rent_backfill, "fetch_page", fetch)
    with pytest.raises(rent_backfill.IncompleteBackfillError):
        rent_backfill.collect(START, END, 2, tmp_path)

    pages[changed] = make_page(day, "9")
    with pytest.raises(RuntimeError, match="--restart"):
        rent_backfill.collect(START, END, 4, tmp_path)
    work, final = paths(tmp_path)
    previous = {p.name: p.read_bytes() for p in work.iterdir()}

    fetch.reset_mock()
    rent_backfill.main(
        [
            "--start-month",
            START,
            "--end-month",
            END,
            "--max-pages",
            "4",
            "--root",
            str(tmp_path),
            "--restart",
        ]
    )
    assert [call.args[1] for call in fetch.call_args_list] == [1, 2, 3, 4, 1, 2, 3, 4]
    assert (final / f"page_{changed:06d}.json").read_bytes() == pages[changed][0]
    (archive,) = (tmp_path / "raw" / ".rent-backfill-abandoned" / SOURCE).iterdir()
    assert {p.name: p.read_bytes() for p in archive.iterdir()} == previous

    with pytest.raises(FileExistsError, match="이미 확정된 스냅샷"):
        rent_backfill.collect(START, END, 4, tmp_path, restart=True)


def test_restart_during_collection_leaves_active_work_in_place(tmp_path, monkeypatch, pages):
    def fetch(key, page):
        if page == 2:
            with pytest.raises(RuntimeError, match="이미 실행 중"):
                rent_backfill.collect(START, END, 4, tmp_path, restart=True)
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fetch)
    rent_backfill.collect(START, END, 4, tmp_path)
    assert not (tmp_path / "raw" / ".rent-backfill-abandoned").exists()


# -------------------------------------------------------
# 3. 전체 페이지 재확인
# -------------------------------------------------------


def test_full_recheck_catches_page_four_of_six(tmp_path, monkeypatch):
    """기존 일부 재검사가 놓쳤던 4페이지 변경을 감지한다."""
    six = {
        1: make_page("20261120", "1", 6000),
        2: make_page("20261115", "2", 6000),
        3: make_page("20261015", "3", 6000),
        4: make_page("20261014", "4", 6000),
        5: make_page("20260915", "5", 6000),
        6: make_page("20260831", "6", 6000),
    }

    counts = {}

    def fetch(key, page):
        counts[page] = counts.get(page, 0) + 1

        # 두 번째 조회에서 4페이지의 내용만 변경
        if page == 4 and counts[page] == 2:
            return make_page("20261014", "9", 6000)

        return six[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fetch)

    with pytest.raises(
        RuntimeError,
        match="4페이지 API 응답 변경",
    ):
        rent_backfill.collect(START, END, 6, tmp_path)

    work, final = paths(tmp_path)

    assert work.exists()
    assert not final.exists()
    assert counts[4] == 2


# -------------------------------------------------------
# 4. 미완성 파일 복구 및 날짜 변경 후 재개
# -------------------------------------------------------


def test_missing_checksum_refetches_uncommitted_page(tmp_path, monkeypatch, pages):
    """체크섬 기록 전에 중단된 페이지를 다시 수집한다."""
    counts = {}

    def fetch(key, page):
        counts[page] = counts.get(page, 0) + 1
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fetch)

    with pytest.raises(
        rent_backfill.IncompleteBackfillError,
        match="백필 미완료",
    ):
        rent_backfill.collect(START, END, 2, tmp_path)

    work, final = paths(tmp_path)

    # JSON은 존재하지만 체크섬이 없는 미완성 상태
    (work / "page_000002.sha256").unlink()

    rent_backfill.collect(START, END, 4, tmp_path)

    assert final.exists()
    assert not work.exists()

    # 최초 수집 + 복구 재수집 + 전체 재확인
    assert counts[2] == 3


def test_resumes_when_calendar_day_changes(tmp_path, monkeypatch, pages):
    """날짜가 달라져도 같은 미완료 작업을 재개한다."""

    class FirstDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 23)

    class NextDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 24)

    monkeypatch.setattr(
        rent_backfill,
        "fetch_page",
        lambda key, page: pages[page],
    )

    monkeypatch.setattr(rent_backfill, "date", FirstDate)

    with pytest.raises(
        rent_backfill.IncompleteBackfillError,
        match="백필 미완료",
    ):
        rent_backfill.collect(START, END, 2, tmp_path)

    monkeypatch.setattr(rent_backfill, "date", NextDate)

    rent_backfill.collect(START, END, 4, tmp_path)

    final = tmp_path / "raw" / SOURCE / "2026-11-24"

    assert final.is_dir()
    assert not (tmp_path / "raw" / ".rent-backfill-work" / SOURCE).exists()


# -------------------------------------------------------
# 5. 페이지 행 수 검증
# -------------------------------------------------------


def test_backfill_rejects_short_page(tmp_path, monkeypatch, pages):
    """1,000건이어야 할 페이지에 1건만 있으면 거부한다."""
    pages[2] = make_page(
        "20261015",
        "2",
        row_count=1,
    )

    monkeypatch.setattr(
        rent_backfill,
        "fetch_page",
        lambda key, page: pages[page],
    )

    with pytest.raises(
        ValueError,
        match="2페이지 행 수 불일치",
    ):
        rent_backfill.collect(START, END, 4, tmp_path)


# -------------------------------------------------------
# 6. HTTP 보안 및 네트워크 재시도
# -------------------------------------------------------


def test_http_requires_explicit_opt_in(monkeypatch):
    """HTTP API는 명시적 허용 없이 요청할 수 없다."""
    monkeypatch.delenv(
        "SARI_ALLOW_INSECURE_SEOUL_API",
        raising=False,
    )

    monkeypatch.setattr(
        rent_collect,
        "API_HOST",
        "http://openapi.seoul.go.kr:8088",
    )

    with pytest.raises(
        RuntimeError,
        match="인증키 노출 위험",
    ):
        rent_collect.fetch_page("fake-key", 1)


def test_https_redirect_stops_without_a_second_request(monkeypatch):
    monkeypatch.setattr(rent_collect, "API_HOST", "https://openapi.seoul.go.kr")
    monkeypatch.delenv("SARI_ALLOW_INSECURE_SEOUL_API", raising=False)
    redirect = Mock(code=302, msg="Found")
    redirect.info.return_value = {"location": "http://openapi.seoul.go.kr:8088/"}
    transport = Mock(side_effect=[redirect])
    monkeypatch.setattr(rent_collect.urllib.request.AbstractHTTPHandler, "do_open", transport)

    with pytest.raises(RuntimeError, match="1페이지 HTTP 오류: 302") as caught:
        rent_collect.fetch_page("fake-key", 1)

    transport.assert_called_once()
    assert "fake-key" not in str(caught.value)


def test_incomplete_read_retries(monkeypatch, pages):
    """응답 본문 읽기 실패 이후 정상 응답이면 재시도 성공."""
    monkeypatch.setenv(
        "SARI_ALLOW_INSECURE_SEOUL_API",
        "1",
    )

    monkeypatch.setattr(
        rent_collect,
        "API_HOST",
        "http://openapi.seoul.go.kr:8088",
    )

    monkeypatch.setattr(
        rent_collect.time,
        "sleep",
        lambda seconds: None,
    )

    attempts = []

    class Response:
        headers = {"Content-Type": "application/json"}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def read(self):
            attempts.append(1)

            if len(attempts) == 1:
                raise IncompleteRead(
                    b"partial",
                    1000,
                )

            return pages[1][0]

    monkeypatch.setattr(
        rent_collect._get_opener(),
        "open",
        lambda *args, **kwargs: Response(),
    )

    raw, total, rows = rent_collect.fetch_page(
        "fake-key",
        1,
    )

    assert raw == pages[1][0]
    assert total == 4000
    assert len(rows) == 1000
    assert len(attempts) == 2


def test_parallel_backfill_success(tmp_path, monkeypatch, pages):
    """두 요청이 동시에 실행되고 전체 재검증까지 완료된다."""
    barrier = Barrier(2, timeout=5)
    lock = Lock()
    calls = []

    def fetch(key, page):
        with lock:
            calls.append(page)

        barrier.wait()

        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fetch)

    rent_backfill.collect(
        START,
        END,
        4,
        tmp_path,
        workers=2,
    )

    work, final = paths(tmp_path)

    assert final.is_dir()
    assert not work.exists()
    assert sorted(calls) == [1, 1, 2, 2, 3, 3, 4, 4]

    manifest = read_manifest(final)

    assert manifest["row_count"] == 4000
    assert len(manifest["files"]) == 4
    assert manifest["source_consistency"] == "two_pass_checked_not_atomic"

    months = list(iter_complete_months(final, manifest))

    assert [month for month, _ in months] == [
        "2026-10",
        "2026-09",
    ]


def test_parallel_backfill_resume(tmp_path, monkeypatch, pages):
    """기존 원본을 보존하고 부족한 페이지부터 수집한다."""
    lock = Lock()
    calls = []

    def fetch(key, page):
        with lock:
            calls.append(page)

        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fetch)

    with pytest.raises(rent_backfill.IncompleteBackfillError):
        rent_backfill.collect(
            START,
            END,
            2,
            tmp_path,
        )

    work, final = paths(tmp_path)

    assert len(list(work.glob("page_*.json"))) == 2

    calls.clear()

    rent_backfill.collect(
        START,
        END,
        4,
        tmp_path,
        workers=2,
    )

    assert final.is_dir()
    assert not work.exists()

    assert calls[0] == 1
    assert sorted(calls) == [1, 1, 2, 3, 3, 4, 4]

    manifest = read_manifest(final)

    assert manifest["row_count"] == 4000


def test_parallel_recheck_rejects_changed_page(tmp_path, monkeypatch, pages):
    """병렬 재검증에서도 원천 응답 변경을 감지한다."""
    lock = Lock()
    counts = {}

    def fetch(key, page):
        with lock:
            counts[page] = counts.get(page, 0) + 1
            attempt = counts[page]

        if page == 2 and attempt == 2:
            return make_page("20261015", "9")

        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fetch)

    with pytest.raises(
        RuntimeError,
        match="2페이지 API 응답 변경",
    ):
        rent_backfill.collect(
            START,
            END,
            4,
            tmp_path,
            workers=2,
        )

    work, final = paths(tmp_path)

    assert work.is_dir()
    assert not final.exists()
    assert counts[2] == 2


@pytest.mark.parametrize(
    ("as_of", "expected"),
    [
        (
            date(2026, 12, 1),
            ("2026-09", "2026-11"),
        ),
        (
            date(2027, 1, 1),
            ("2026-10", "2026-12"),
        ),
        (
            date(2027, 2, 28),
            ("2026-11", "2027-01"),
        ),
        (
            date(2027, 3, 1),
            ("2026-12", "2027-02"),
        ),
    ],
)
def test_recent_closed_months(as_of, expected):
    assert recent_closed_months(as_of) == expected


def test_monthly_refresh_without_current_month(tmp_path, monkeypatch, pages):
    calls = []

    def fake_fetch(key, page):
        calls.append(page)
        return pages[page]

    monkeypatch.setattr(
        rent_backfill,
        "fetch_page",
        fake_fetch,
    )

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 1, 6, tzinfo=tz)

    monkeypatch.setattr(rent_backfill, "datetime", FrozenDateTime)
    rent_backfill.main(["--monthly", "--max-pages", "4", "--workers", "1", "--root", str(tmp_path)])
    folder = tmp_path / "raw" / "seoul-rent-backfill-2026-09-2026-11" / "2026-12-01"

    manifest = read_manifest(folder)

    assert manifest["collection_mode"] == "monthly_refresh"

    assert manifest["source_consistency"] == ("two_pass_checked_not_atomic")

    assert calls == [1, 2, 3, 4, 1, 2, 3, 4]

    months = list(
        iter_requested_months(
            folder,
            manifest,
            "2026-09",
            "2026-11",
        )
    )

    assert [(month, len(rows)) for month, rows in months] == [
        ("2026-11", 1000),
        ("2026-10", 1000),
        ("2026-09", 1000),
    ]


def test_monthly_refresh_with_current_month(tmp_path, monkeypatch):
    current_pages = {
        1: make_page("20261201", "1", total=5000),
        2: make_page("20261120", "2", total=5000),
        3: make_page("20261015", "3", total=5000),
        4: make_page("20260915", "4", total=5000),
        5: make_page("20260831", "5", total=5000),
    }

    monkeypatch.setattr(
        rent_backfill,
        "fetch_page",
        lambda key, page: current_pages[page],
    )

    folder = rent_backfill.collect_monthly(
        tmp_path,
        as_of=date(2026, 12, 1),
        max_pages=5,
        workers=1,
    )

    manifest = read_manifest(folder)

    months = list(
        iter_requested_months(
            folder,
            manifest,
            "2026-09",
            "2026-11",
        )
    )

    assert [month for month, _ in months] == [
        "2026-11",
        "2026-10",
        "2026-09",
    ]


def test_monthly_refresh_requires_older_boundary(tmp_path, monkeypatch, pages):
    monkeypatch.setattr(
        rent_backfill,
        "fetch_page",
        lambda key, page: pages[page],
    )

    with pytest.raises(
        rent_backfill.IncompleteBackfillError,
    ):
        rent_backfill.collect_monthly(
            tmp_path,
            as_of=date(2026, 12, 1),
            max_pages=3,
            workers=1,
        )

    final = tmp_path / "raw" / "seoul-rent-backfill-2026-09-2026-11" / "2026-12-01"

    assert not final.exists()


def test_monthly_refresh_rejects_wrong_month_range(
    tmp_path,
):
    with pytest.raises(
        ValueError,
        match="직전 3개 계약월",
    ):
        rent_backfill.collect(
            "2026-09",
            "2026-10",
            4,
            tmp_path,
            as_of=date(2026, 12, 1),
            monthly_refresh=True,
        )
