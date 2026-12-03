"""서울시 전월세 API 원본 페이지를 계약월별로 읽는다.

원본 list_total_count는 API 전체 건수로 취급한다.
첫 번째·마지막 계약월은 불완전할 수 있으므로 반환하지 않는다.
원본 파일을 수정하거나 DB에 적재하지 않는다.
"""

import argparse
import calendar
import json
import re
from collections.abc import Iterator, Mapping
from datetime import date
from pathlib import Path
from typing import Any

from sari.data.rent_clean import API_KEY, clean_rows, parse_contract_date
from sari.data.snapshot import read_file, read_manifest

PAGE_SIZE = 1000
PAGE_RE = re.compile(r"page_(\d+)\.json")
RAW_BACKFILL_RE = re.compile(r"seoul-rent-backfill-(\d{4}-\d{2})-(\d{4}-\d{2})")


class MissingContractMonthsError(ValueError):
    """원본은 검증했지만 요청한 계약월의 양쪽 경계를 확인하지 못했다."""


def month_range(start_month: str, end_month: str) -> list[str]:
    """양끝 포함 월 목록."""
    first = date.fromisoformat(f"{start_month}-01")
    last = date.fromisoformat(f"{end_month}-01")

    if first > last:
        raise ValueError("시작 월이 종료 월보다 늦다")

    months = []
    year, month = first.year, first.month

    while (year, month) <= (last.year, last.month):
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)

    return months


def recent_closed_months(as_of: date) -> tuple[str, str]:
    """기준일 직전의 종료된 3개 계약월 범위를 반환한다."""
    index = as_of.year * 12 + as_of.month - 1

    start_year, start_month = divmod(index - 3, 12)
    end_year, end_month = divmod(index - 1, 12)

    return (
        f"{start_year:04d}-{start_month + 1:02d}",
        f"{end_year:04d}-{end_month + 1:02d}",
    )


def parse_api_total(value: object) -> int:
    """OA-21276의 전체 건수는 정수 또는 십진 정수 문자열이다."""
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        return int(value)
    raise ValueError("전체 건수는 정수여야 한다")


def parse_api_page(
    body: Any,
    page_number: int,
) -> tuple[int, list[dict[str, Any]], list[date]]:
    """수집기·백필·판독기 공통 페이지 검증."""

    if page_number < 1:
        raise ValueError(f"페이지 번호는 1부터 시작한다: {page_number}")

    if not isinstance(body, dict) or not isinstance(body.get(API_KEY), dict):
        raise ValueError(f"{page_number}페이지 API 응답 구조 오류")

    payload = body[API_KEY]
    result = payload.get("RESULT")

    if not isinstance(result, dict) or result.get("CODE") != "INFO-000":
        code = result.get("CODE") if isinstance(result, dict) else None
        raise ValueError(f"{page_number}페이지 API 오류: {code}")

    try:
        total = parse_api_total(payload["list_total_count"])
    except (KeyError, ValueError) as error:
        raise ValueError(f"{page_number}페이지 전체 건수 오류") from error

    rows = payload.get("row")

    if not isinstance(rows, list):
        raise ValueError(f"{page_number}페이지 row 형식 오류")

    expected = min(
        PAGE_SIZE,
        total - (page_number - 1) * PAGE_SIZE,
    )

    if expected <= 0 or len(rows) != expected:
        raise ValueError(f"{page_number}페이지 행 수 불일치: 예상 {expected}, 실제 {len(rows)}")

    dates = []

    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{page_number}페이지 거래 행 형식 오류")

        try:
            day = parse_contract_date(row)
        except ValueError as error:
            raise ValueError(f"{page_number}페이지 계약일 오류") from error

        dates.append(day)

    if any(a < b for a, b in zip(dates, dates[1:], strict=False)):
        raise ValueError(f"{page_number}페이지 계약일 순서 역전")

    return total, rows, dates


def iter_complete_months(
    folder: Path,
    manifest: Mapping[str, Any],
    *,
    include_first: bool = False,
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """경계가 확인된 계약월을 반환한다. 월간 갱신은 첫 월도 허용한다."""

    pages = []

    for name in manifest["files"]:
        match = PAGE_RE.fullmatch(name)

        if match is None:
            raise ValueError(f"예상하지 않은 원본 파일명: {name}")

        pages.append((int(match.group(1)), name))

    pages.sort()

    if not pages:
        raise ValueError("원본 페이지가 없다")

    if pages[0][0] != 1:
        raise ValueError(f"첫 페이지는 1이어야 한다: {pages[0][0]}")

    for (a, _), (b, _) in zip(pages, pages[1:], strict=False):
        if b != a + 1:
            raise ValueError(f"원본 페이지 누락: {a} 다음 {b}")

    expected_total = None
    raw_count = 0
    previous_date = None

    current_month = None
    current_rows = []
    seen_newer_month = include_first

    for page_number, name in pages:
        body = json.loads(read_file(folder, manifest, name))

        total, rows, dates = parse_api_page(body, page_number)

        if expected_total is None:
            expected_total = total
        elif total != expected_total:
            raise ValueError("페이지 간 API 전체 건수가 다르다")

        raw_count += len(rows)

        for row, day in zip(rows, dates, strict=True):
            if previous_date is not None and day > previous_date:
                raise ValueError(f"{name}: 계약일 순서 역전")

            previous_date = day
            month = day.strftime("%Y-%m")

            if current_month is None:
                current_month = month

            elif month != current_month:
                if seen_newer_month:
                    yield current_month, current_rows

                current_month = month
                current_rows = []
                seen_newer_month = True

            current_rows.append(row)

    if raw_count != manifest["row_count"]:
        raise ValueError(f"manifest 행 수 불일치: {manifest['row_count']} != {raw_count}")

    # 마지막 계약월은 과거 방향 경계가 확인되지
    # 않았으므로 반환하지 않는다.


def iter_requested_months(
    folder: Path,
    manifest: Mapping[str, Any],
    start_month: str,
    end_month: str,
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """전체 원본을 검증하면서 요청한 완전한 월만 반환한다."""

    expected = set(month_range(start_month, end_month))
    observed: set[str] = set()

    monthly_refresh = manifest.get("collection_mode") == "monthly_refresh"

    if monthly_refresh:
        collected = date.fromisoformat(manifest["collected"])

        if (start_month, end_month) != recent_closed_months(collected):
            raise ValueError("월간 갱신의 계약월 범위가 올바르지 않다")

    for month, rows in iter_complete_months(
        folder,
        manifest,
        include_first=monthly_refresh,
    ):
        if month in expected:
            if month in observed:
                raise ValueError(f"중복 계약월: {month}")

            observed.add(month)
            yield month, rows

    missing = sorted(expected - observed)

    if missing:
        raise MissingContractMonthsError(f"계약월 누락: {missing}")


def inspect_snapshot(folder: Path) -> None:
    manifest = read_manifest(folder)
    results = []

    if manifest.get("collection_mode") == "monthly_refresh":
        match = RAW_BACKFILL_RE.fullmatch(manifest["source"])
        if match is None:
            raise ValueError("월간 갱신 스냅샷의 출처가 올바르지 않다")
        start_month, end_month = match.groups()
        months = iter_requested_months(folder, manifest, start_month, end_month)
    else:
        months = iter_complete_months(folder, manifest)

    # 전체 원본을 읽고 검증한 뒤 결과를 출력한다.
    for month, rows in months:
        start = date.fromisoformat(f"{month}-01")
        end = date(
            start.year,
            start.month,
            calendar.monthrange(start.year, start.month)[1],
        )

        cleaned, report = clean_rows(rows, start, end)

        results.append((month, len(rows), len(cleaned), report.invalid))

    print("===== 원본 API 월별 판독 결과 =====")

    for month, raw_count, cleaned_count, invalid in results:
        print(f"{month}: 원본 {raw_count}건, 정제 {cleaned_count}건, 형식 오류 {invalid}건")

    print("완료된 계약월:", len(results))
    print("원본 스냅샷 검증: 통과")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--snapshot",
        type=Path,
        required=True,
    )
    args = parser.parse_args()

    inspect_snapshot(args.snapshot)
