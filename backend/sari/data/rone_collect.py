"""R-ONE 월별 전월세전환율 수집 및 원본 스냅샷 생성."""

import json
import time
import urllib.error
from calendar import monthrange
from datetime import date
from http.client import IncompleteRead
from pathlib import Path
from urllib.parse import urlencode

from sari.data.rone import TABLES, parse_rates
from sari.data.seoul_http import RETRYABLE_HTTP_CODES, get_opener
from sari.data.snapshot import read_snapshot, write_snapshot

API_URL = "https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do"
PAGE_SIZE = 100
MAX_PAGES = 200


def fetch_page(
    key: str,
    source: str,
    start_month: date,
    end_month: date,
    page: int,
) -> bytes:
    """공식 R-ONE API에서 원본 응답 한 페이지를 가져온다."""
    params = {
        "KEY": key,
        "Type": "json",
        "pIndex": page,
        "pSize": PAGE_SIZE,
        "STATBL_ID": TABLES[source],
        "DTACYCLE_CD": "MM",
        "ITM_ID": "100001",
        "START_WRTTIME": start_month.strftime("%Y%m"),
        "END_WRTTIME": end_month.strftime("%Y%m"),
    }

    url = f"{API_URL}?{urlencode(params)}"

    for attempt in range(1, 4):
        try:
            # 기존 프로젝트의 리다이렉트 차단 opener를 재사용한다.
            with get_opener().open(url, timeout=35) as response:
                return response.read()

        except urllib.error.HTTPError as error:
            error.close()

            if error.code not in RETRYABLE_HTTP_CODES:
                raise RuntimeError(f"R-ONE {page}페이지 HTTP 오류: {error.code}") from None

            reason = f"HTTP {error.code}"

        except (
            TimeoutError,
            urllib.error.URLError,
            IncompleteRead,
            ConnectionResetError,
        ) as error:
            reason = type(error).__name__

        if attempt == 3:
            raise RuntimeError(f"R-ONE {page}페이지 요청 3회 실패: {reason}") from None

        time.sleep(2**attempt)

    raise RuntimeError("R-ONE 수집이 정상적으로 종료되지 않았다")


def _page_info(raw: bytes) -> tuple[int, int]:
    """API 응답의 상태, 전체 행 수, 페이지 행 수를 확인한다."""
    try:
        sections = json.loads(raw)["SttsApiTblData"]
        head = next(s["head"] for s in sections if "head" in s)
        rows = next(s["row"] for s in sections if "row" in s)
        meta = {key: value for entry in head for key, value in entry.items()}

        if meta["RESULT"]["CODE"] != "INFO-000":
            raise ValueError("R-ONE API 오류")

        total = int(meta["list_total_count"])

        if not isinstance(rows, list) or total <= 0:
            raise ValueError("R-ONE 응답 형식 오류")

        return total, len(rows)

    except (KeyError, TypeError, ValueError, StopIteration):
        raise ValueError("R-ONE API 응답이 정상이 아니거나 데이터가 없다") from None


def collect_rates(
    key: str,
    source: str,
    start_month: date,
    end_month: date,
    collected: date,
    root: Path,
) -> Path:
    """지정한 기간의 전환율을 수집하고 검증된 스냅샷을 생성한다."""
    if not key:
        raise ValueError("RONE_API_KEY가 없다")

    if source not in TABLES:
        raise ValueError("지원하지 않는 R-ONE 통계표")

    if (
        start_month.day != 1
        or end_month.day != 1
        or start_month > end_month
        or end_month >= collected.replace(day=1)
    ):
        raise ValueError("R-ONE 조회 기간이 올바르지 않다")

    folder = root / "raw" / source / collected.isoformat()

    if folder.exists():
        raise FileExistsError(f"이미 수집된 스냅샷: {folder}")

    files: dict[str, bytes] = {}
    expected_total: int | None = None
    received = 0

    for page in range(1, MAX_PAGES + 1):
        raw = fetch_page(key, source, start_month, end_month, page)

        total, count = _page_info(raw)

        if expected_total is None:
            expected_total = total

            if total > PAGE_SIZE * MAX_PAGES:
                raise ValueError("R-ONE 수집 허용 범위를 초과했다")

        elif expected_total != total:
            raise ValueError("R-ONE 수집 중 전체 건수가 변경됐다")

        expected_count = min(
            PAGE_SIZE,
            total - received,
        )

        if count != expected_count:
            raise ValueError(f"R-ONE {page}페이지 행 수 불일치")

        files[f"page_{page:04d}.json"] = raw
        received += count

        if received == total:
            break

    if received != expected_total:
        raise ValueError("R-ONE 전체 수집이 완료되지 않았다")

    # 저장하기 전에 기존 적재기와 동일한 검증을 수행한다.
    rates = parse_rates(
        {
            "source": source,
            "row_count": received,
        },
        files,
    )

    months = {month for month, _ in rates}

    if min(months) < start_month or max(months) > end_month:
        raise ValueError("R-ONE 응답 기준월이 조회 기간을 벗어났다")

    latest = max(months)
    base_date = latest.replace(day=monthrange(latest.year, latest.month)[1])

    folder = write_snapshot(
        root=root,
        source=source,
        collected=collected,
        files=files,
        source_url=API_URL,
        base_date=base_date.isoformat(),
        row_count=received,
    )

    # 저장 후 SHA-256 무결성 검증.
    read_snapshot(folder)

    return folder
