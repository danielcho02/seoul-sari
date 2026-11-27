"""서울 전월세 실거래 API 수집 및 로컬 스냅샷 검증.

현재는 시험 수집만 수행한다.
실제 적재용 seoul-rent 스냅샷은 별도 구현한다.
"""

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from datetime import date
from http.client import IncompleteRead
from pathlib import Path
from threading import local
from urllib.parse import quote, urlsplit

from sari.data.rent_clean import API_KEY, clean_rows, parse_contract_date
from sari.data.rent_source import parse_api_page
from sari.data.snapshot import read_snapshot, write_snapshot

PAGE_SIZE = 1000
MAX_PREVIEW_PAGES = 20
SOURCE = "seoul-rent-probe"

# 공식 서울시 API 주소
API_HOST = os.environ.get(
    "SEOUL_OPEN_API_HOST",
    "http://openapi.seoul.go.kr:8088",
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # 최초 요청에서 허용한 호스트와 전송 방식만 사용한다.
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
_THREAD_LOCAL = local()


def _get_opener():
    """각 작업 스레드에서 독립적인 HTTP opener를 사용한다."""
    if not hasattr(_THREAD_LOCAL, "opener"):
        _THREAD_LOCAL.opener = urllib.request.build_opener(_NoRedirect)

    return _THREAD_LOCAL.opener


def fetch_page(key: str, page_number: int) -> tuple[bytes, int, list[dict]]:
    """원본 응답 바이트, 전체 건수, 원본 행을 반환한다."""
    start = (page_number - 1) * PAGE_SIZE + 1
    end = start + PAGE_SIZE - 1

    url = f"{API_HOST}/{quote(key, safe='')}/json/{API_KEY}/{start}/{end}/"

    # 허용된 서울시 API 주소만 요청한다.
    parsed = urlsplit(url)

    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname != "openapi.seoul.go.kr"
        or (parsed.port if parsed.port is not None else 443)
        != (8088 if parsed.scheme == "http" else 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("허용되지 않은 서울시 API 주소")

    if parsed.scheme == "http" and os.environ.get("SARI_ALLOW_INSECURE_SEOUL_API") != "1":
        raise RuntimeError(
            "서울시 API가 HTTP를 사용합니다. "
            "docs/deploy.md의 로컬 전월세 수집 조건과 인증키 노출 위험을 확인한 뒤 "
            "SARI_ALLOW_INSECURE_SEOUL_API=1을 설정하세요."
        )

    for attempt in range(1, 4):
        try:
            with _get_opener().open(url, timeout=35) as response:
                raw = response.read()
                content_type = response.headers.get("Content-Type", "")

            # JSON이 아닌 응답도 재시도 대상으로 처리
            try:
                body = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                if attempt == 3:
                    raise RuntimeError(
                        f"{page_number}페이지 JSON 파싱 3회 실패 "
                        f"(응답 크기: {len(raw)}바이트, "
                        f"Content-Type: {content_type})"
                    ) from None

                print(f"{page_number}페이지 JSON 응답 오류. {attempt}/3회 시도, 재요청합니다.")
                time.sleep(2**attempt)
                continue

            total, rows, _ = parse_api_page(
                body,
                page_number,
            )

            return raw, total, rows

        except urllib.error.HTTPError as error:
            error.close()
            if error.code not in (429, 500, 502, 503, 504):
                raise RuntimeError(f"{page_number}페이지 HTTP 오류: {error.code}") from None

            reason = f"HTTP {error.code}"

        except (
            TimeoutError,
            urllib.error.URLError,
            IncompleteRead,
            ConnectionResetError,
        ) as error:
            reason = type(error).__name__

        if attempt == 3:
            raise RuntimeError(f"{page_number}페이지 요청 3회 실패: {reason}") from None

        print(f"{page_number}페이지 요청 실패({reason}). {attempt}/3회 시도, 재요청합니다.")
        time.sleep(2**attempt)

    # 모든 실행 경로에서 반환하거나 예외를 발생시키도록 보장
    raise RuntimeError(f"{page_number}페이지 수집이 정상적으로 종료되지 않았습니다")


def collect_preview(page_count: int, root: Path):
    """페이지 일부를 시험 수집하여 원본과 manifest를 검증한다."""
    if not 1 <= page_count <= MAX_PREVIEW_PAGES:
        raise ValueError(f"시험 수집은 1~{MAX_PREVIEW_PAGES}페이지로 제한한다")

    key = os.environ.get("SEOUL_OPEN_API_KEY", "")
    if not key:
        raise ValueError("SEOUL_OPEN_API_KEY가 없다")

    files = {}
    all_rows = []
    api_total = None
    previous_date = None

    for page in range(1, page_count + 1):
        raw, total, rows = fetch_page(key, page)

        if api_total is None:
            api_total = total
        elif total != api_total:
            raise ValueError("수집 도중 API 전체 건수가 변경됐다. 이번 스냅샷을 저장하지 않는다.")

        dates = [parse_contract_date(row) for row in rows]

        # 최신 계약일순 정렬이 유지되는지 검사한다.
        if any(a < b for a, b in zip(dates, dates[1:], strict=False)):
            raise ValueError(f"{page}페이지 내부 계약일 순서 역전")

        if previous_date is not None and previous_date < dates[0]:
            raise ValueError(f"{page}페이지에서 계약일 순서 역전")

        previous_date = dates[-1]

        files[f"page_{page:04d}.json"] = raw
        all_rows.extend(rows)

        print(f"{page}페이지: {len(rows)}건, 계약일 {dates[-1]} ~ {dates[0]}")

        if page < page_count:
            time.sleep(0.3)

    # 전체 페이지가 정상이었을 때만 스냅샷을 작성한다.
    today = date.today()

    folder = write_snapshot(
        root=root,
        source=SOURCE,
        collected=today,
        files=files,
        source_url=("https://data.seoul.go.kr/dataList/OA-21276/S/1/datasetView.do"),
        base_date=today.isoformat(),
        row_count=len(all_rows),
    )

    # 저장한 파일을 다시 읽으며 SHA-256 무결성 검사
    manifest, saved_files = read_snapshot(folder)

    # 여러 페이지에 걸친 신규 계약·중복 정제 검사
    first = min(parse_contract_date(row) for row in all_rows)
    last = max(parse_contract_date(row) for row in all_rows)
    cleaned, report = clean_rows(all_rows, first, last)

    print("\n===== 수집·저장 검증 결과 =====")
    print("API 전체 건수:", api_total)
    print("이번 시험 수집:", len(all_rows))
    print("저장한 원본 파일:", len(saved_files))
    print("manifest 행 수:", manifest["row_count"])
    print("수집 기간:", first, "~", last)
    print("정제 완료:", len(cleaned))
    print("갱신 제외:", report.renewal)
    print("구분 없음:", report.blank_flag)
    print("중복 제거:", report.duplicate)
    print("형식 오류:", report.invalid)
    print("스냅샷 경로:", folder)
    print("SHA-256 검증: 통과")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=int, default=10)
    parser.add_argument("--root", type=Path, default=Path("data"))
    args = parser.parse_args()

    collect_preview(args.pages, args.root)
