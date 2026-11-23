"""전월세 백필 수집기의 완료·중단·재개·변경 감지 테스트."""

import json
from datetime import date
from pathlib import Path

import pytest

from sari.data import rent_backfill
from sari.data.rent_clean import API_KEY
from sari.data.rent_source import iter_complete_months
from sari.data.snapshot import read_manifest
from tests.test_rent_clean import raw_row


START = "2026-09"
END = "2026-10"
SOURCE = "seoul-rent-backfill-2026-09-2026-10"


@pytest.fixture(autouse=True)
def mock_api_key(monkeypatch):
    """실제 인증키 없이 백필 수집기를 테스트한다."""
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "test-api-key")


def make_page(contract_day: str, floor: str):
    """실제 API와 같은 구조의 합성 페이지 1,000건."""
    rows = [raw_row(CTRT_DAY=contract_day, FLR=floor) for _ in range(1000)]
    payload = {
        API_KEY: {
            "RESULT": {"CODE": "INFO-000"},
            "list_total_count": 4000,
            "row": rows,
        }
    }
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return raw, 4000, rows


@pytest.fixture
def pages():
    return {
        1: make_page("20261120", "1"),
        2: make_page("20261015", "2"),
        3: make_page("20260915", "3"),
        4: make_page("20260831", "4"),
    }


def paths(root):
    base = root / "raw"
    relative = Path(SOURCE) / date.today().isoformat()
    work = base / ".rent-backfill-work" / relative
    final = base / relative
    return work, final


def test_backfill_success(tmp_path, monkeypatch, pages):
    """양쪽 월 경계를 확인하면 최종 스냅샷을 생성한다."""
    calls = []

    def fake_fetch(key, page):
        calls.append(page)
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    rent_backfill.collect(START, END, 4, tmp_path)

    work, final = paths(tmp_path)

    assert final.is_dir()
    assert not work.exists()
    assert calls == [1, 2, 3, 4, 1, 2, 4]

    manifest = read_manifest(final)
    months = list(iter_complete_months(final, manifest))

    assert [month for month, _ in months] == ["2026-10", "2026-09"]
    assert manifest["row_count"] == 4000
    assert len(manifest["files"]) == 4


def test_incomplete_backfill_can_resume(tmp_path, monkeypatch, pages):
    """2페이지에서 중단한 뒤 저장 파일을 재사용한다."""
    calls = []

    def fake_fetch(key, page):
        calls.append(page)
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    rent_backfill.collect(START, END, 2, tmp_path)

    work, final = paths(tmp_path)

    assert work.is_dir()
    assert not final.exists()
    assert len(list(work.glob("page_*.json"))) == 2

    calls.clear()

    rent_backfill.collect(START, END, 4, tmp_path)

    assert final.is_dir()
    assert not work.exists()

    # 첫 페이지 재확인 + 새 페이지 2개 + 종료 재확인
    assert calls == [1, 3, 4, 1, 2, 4]


def test_changed_first_page_rejects_resume(tmp_path, monkeypatch, pages):
    """재개 전에 최신 페이지가 바뀌면 혼합 수집을 막는다."""

    def fake_fetch(key, page):
        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    rent_backfill.collect(START, END, 2, tmp_path)

    # 첫 페이지의 실제 거래 내용을 변경
    pages[1] = make_page("20261120", "9")

    with pytest.raises(RuntimeError, match="첫 페이지가 변경"):
        rent_backfill.collect(START, END, 4, tmp_path)

    work, final = paths(tmp_path)
    assert work.is_dir()
    assert not final.exists()


def test_changed_first_page_rejects_completion(tmp_path, monkeypatch, pages):
    """수집 종료 시 첫 페이지가 바뀌면 확정하지 않는다."""
    first_page_calls = 0

    def fake_fetch(key, page):
        nonlocal first_page_calls

        if page == 1:
            first_page_calls += 1
            if first_page_calls == 2:
                return make_page("20261120", "9")

        return pages[page]

    monkeypatch.setattr(rent_backfill, "fetch_page", fake_fetch)

    with pytest.raises(RuntimeError, match="첫 페이지가 변경"):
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
    rent_backfill.collect(START, END, 2, tmp_path)

    work, final = paths(tmp_path)

    # 저장된 두 번째 페이지를 변조
    cached = work / "page_000002.json"
    cached.write_bytes(make_page("20261015", "9")[0])

    # 첫 페이지는 그대로지만 중간 페이지가 손상된 상황
    with pytest.raises(RuntimeError, match="체크섬 불일치"):
        rent_backfill.collect(START, END, 4, tmp_path)

    assert work.exists()
    assert not final.exists()


def test_changed_middle_server_page_rejects_completion(tmp_path, monkeypatch, pages):
    """서버의 중간 페이지가 변경되면 스냅샷 확정을 거부한다."""
    calls = {}

    def fake_fetch(key, page):
        calls[page] = calls.get(page, 0) + 1

        # 2페이지를 다시 조회할 때 서버 내용이 변경된 상황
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
