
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

from sari.data.rent_clean import API_KEY, clean_rows
from sari.data.snapshot import read_file, read_manifest

PAGE_RE = re.compile(r"page_(\d+)\.json")


def iter_complete_months(
    folder: Path,
    manifest: Mapping[str, Any],
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """계약일 내림차순 원본에서 양쪽 경계가 확인된 달만 반환한다."""

    pages = []

    for name in manifest["files"]:
        match = PAGE_RE.fullmatch(name)
        if match is None:
            raise ValueError(f"예상하지 않은 원본 파일명: {name}")
        pages.append((int(match.group(1)), name))

    pages.sort()

    if not pages:
        raise ValueError("원본 페이지가 없다")

    for (a, _), (b, _) in zip(pages, pages[1:], strict=False):
        if b != a + 1:
            raise ValueError(f"원본 페이지 누락: {a} 다음 {b}")

    expected_total = None
    raw_count = 0
    previous_date = None

    current_month = None
    current_rows = []
    seen_newer_month = False

    for _, name in pages:
        body = json.loads(read_file(folder, manifest, name))
        payload = body[API_KEY]

        if payload["RESULT"]["CODE"] != "INFO-000":
            raise ValueError(f"{name}: 정상적인 API 응답이 아니다")

        total = int(payload["list_total_count"])

        if expected_total is None:
            expected_total = total
        elif total != expected_total:
            raise ValueError("페이지 간 API 전체 건수가 다르다")

        rows = payload["row"]
        raw_count += len(rows)

        for row in rows:
            value = str(row["CTRT_DAY"]).replace("-", "")
            day = date.fromisoformat(
                f"{value[:4]}-{value[4:6]}-{value[6:8]}"
            )

            if previous_date is not None and day > previous_date:
                raise ValueError(f"{name}: 계약일 순서 역전")

            previous_date = day
            month = day.strftime("%Y-%m")

            if current_month is None:
                current_month = month

            elif month != current_month:
                # 더 오래된 월로 이동할 때 이전 월을 확정한다.
                # 최초 월은 시작 경계를 확인하지 못했으므로 제외한다.
                if seen_newer_month:
                    yield current_month, current_rows

                current_month = month
                current_rows = []
                seen_newer_month = True

            current_rows.append(row)

    if raw_count != manifest["row_count"]:
        raise ValueError(
            f"manifest 행 수 불일치: "
            f"{manifest['row_count']} != {raw_count}"
        )

    # 마지막 월은 더 이전 월이 등장하지 않았으므로 반환하지 않는다.


def inspect_snapshot(folder: Path) -> None:
    manifest = read_manifest(folder)
    results = []

    # 전체 원본을 읽고 검증한 뒤 결과를 출력한다.
    for month, rows in iter_complete_months(folder, manifest):
        start = date.fromisoformat(f"{month}-01")
        end = date(
            start.year,
            start.month,
            calendar.monthrange(start.year, start.month)[1],
        )

        cleaned, report = clean_rows(rows, start, end)

        results.append(
            (month, len(rows), len(cleaned), report.invalid)
        )

    print("===== 원본 API 월별 판독 결과 =====")

    for month, raw_count, cleaned_count, invalid in results:
        print(
            f"{month}: 원본 {raw_count}건, "
            f"정제 {cleaned_count}건, 형식 오류 {invalid}건"
        )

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
