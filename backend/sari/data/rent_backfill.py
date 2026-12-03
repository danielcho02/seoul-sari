"""서울시 전월세 실거래 로컬 백필 수집기."""

import argparse
import calendar
import errno
import hashlib
import json
import os
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sari.data.rent_clean import clean_rows
from sari.data.rent_collect import fetch_page
from sari.data.rent_source import (
    iter_requested_months,
    month_range,
    parse_api_page,
    recent_closed_months,
)
from sari.data.snapshot import read_manifest


class IncompleteBackfillError(RuntimeError):
    """수집이 미완료되어 재개가 필요한 상태."""


def months_between(
    start: str,
    end: str,
    *,
    as_of: date | None = None,
) -> list[str]:
    months = month_range(start, end)
    today = as_of or date.today()

    if date.fromisoformat(f"{end}-01") >= today.replace(day=1):
        raise ValueError("종료 월은 이번 달보다 이전이어야 한다")

    return months


def parse_page(raw: bytes, page: int) -> tuple[int, list[date]]:
    """공통 API 페이지 검증 규칙을 적용한다."""
    total, _, dates = parse_api_page(json.loads(raw), page)
    return total, dates


@contextmanager
def _work_lock(work: Path) -> Iterator[None]:
    """같은 기간의 작업 폴더를 옮기거나 쓰는 동안 잠근다. 프로세스 종료 시 OS가 해제한다."""
    work.parent.mkdir(parents=True, exist_ok=True)
    with work.with_suffix(".lock").open("a+b") as lock:
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            raise RuntimeError(f"같은 기간의 백필이 이미 실행 중이다: {work}") from error
        yield


def collect(
    start_month: str,
    end_month: str,
    max_pages: int,
    root: Path,
    *,
    restart: bool = False,
    workers: int = 1,
    as_of: date | None = None,
    monthly_refresh: bool = False,
) -> Path:
    today = as_of or date.today()
    required = months_between(
        start_month,
        end_month,
        as_of=today,
    )

    if monthly_refresh:
        if (start_month, end_month) != recent_closed_months(today):
            raise ValueError("월간 갱신은 직전 3개 계약월만 허용한다")

    if not 1 <= max_pages <= 3500:
        raise ValueError("max_pages는 1~3500 범위여야 한다")

    if not 1 <= workers <= 4:
        raise ValueError("workers는 1~4 범위여야 한다")

    key = os.environ["SEOUL_OPEN_API_KEY"]
    collected = today.isoformat()

    source = f"seoul-rent-backfill-{start_month}-{end_month}"

    work = root / "raw" / ".rent-backfill-work" / source
    final = root / "raw" / source / collected

    with _work_lock(work):
        if final.exists():
            raise FileExistsError(f"이미 확정된 스냅샷: {final}")

        if restart and work.exists():
            archive = root / "raw" / ".rent-backfill-abandoned" / source / uuid4().hex
            archive.parent.mkdir(parents=True, exist_ok=True)
            work.rename(archive)
            print("이전 백필 작업 보관 경로:", archive)

        work.mkdir(exist_ok=True)
        _collect_pages(
            required,
            max_pages,
            key,
            work,
            final,
            workers=workers,
            monthly_refresh=monthly_refresh,
        )

    return final


def _page_requests(
    key: str,
    pages: range,
    workers: int,
    work: Path | None = None,
) -> Iterator[tuple[int, bytes | None]]:
    """페이지를 제한된 크기의 묶음으로 요청하고 순서대로 반환한다."""

    def request(page: int) -> tuple[int, bytes | None]:
        if work is not None:
            path = work / f"page_{page:06d}.json"

            if path.exists() and path.with_suffix(".sha256").exists():
                return page, None

        raw, _, _ = fetch_page(key, page)
        return page, raw

    if workers == 1:
        for page in pages:
            yield request(page)
        return

    with ThreadPoolExecutor(max_workers=workers) as executor:
        for offset in range(0, len(pages), workers):
            batch = pages[offset : offset + workers]
            yield from executor.map(request, batch)


def _collect_pages(
    required: list[str],
    max_pages: int,
    key: str,
    work: Path,
    final: Path,
    *,
    workers: int = 1,
    monthly_refresh: bool = False,
) -> None:
    # 이전 실행에서 남은 미완성 임시 파일 제거
    for part in work.glob("*.part"):
        part.unlink()

    # 재개 시 첫 페이지가 이전 실행과 같은지 확인
    cached_first = work / "page_000001.json"

    if cached_first.exists() and cached_first.with_suffix(".sha256").exists():
        live, _, _ = fetch_page(key, 1)

        if live != cached_first.read_bytes():
            raise RuntimeError(
                "수집 재개 전에 API 첫 페이지가 변경됐다. --restart로 처음부터 다시 수집하세요."
            )

        print("기존 첫 페이지 확인: 재개 가능")

    total_expected = None
    previous_date = None
    checksums = {}
    row_count = 0
    completed = False
    newest = None

    page = 0

    for page, fetched_raw in _page_requests(
        key,
        range(1, max_pages + 1),
        workers,
        work,
    ):
        path = work / f"page_{page:06d}.json"
        checksum_path = path.with_suffix(".sha256")

        raw: bytes | None = None

        if path.exists():
            if checksum_path.exists():
                raw = path.read_bytes()
                expected_hash = checksum_path.read_text(encoding="ascii").strip()

                if hashlib.sha256(raw).hexdigest() != expected_hash:
                    raise RuntimeError(f"{page}페이지 체크섬 불일치")
            else:
                # JSON 저장 후 체크섬 기록 전에 중단된 경우
                # 미검증 파일은 다시 수집한다.
                path.unlink()

        if raw is None:
            if fetched_raw is None:
                raise RuntimeError(f"{page}페이지 수집 결과가 없다")

            raw = fetched_raw

            part = path.with_suffix(".part")
            part.write_bytes(raw)
            part.replace(path)

            digest = hashlib.sha256(raw).hexdigest()
            checksum_part = checksum_path.with_name(checksum_path.name + ".part")
            checksum_part.write_text(
                digest,
                encoding="ascii",
            )
            checksum_part.replace(checksum_path)
        # 신규 페이지와 캐시 페이지 모두 검증
        total, dates = parse_page(raw, page)

        if total_expected is None:
            total_expected = total
            newest = dates[0]

        elif total != total_expected:
            raise ValueError("수집 중 API 전체 건수가 변경됐다")

        if previous_date is not None and dates[0] > previous_date:
            raise ValueError(f"{page}페이지에서 계약일 순서 역전")

        previous_date = dates[-1]

        checksums[path.name] = hashlib.sha256(raw).hexdigest()
        row_count += len(dates)

        if page == 1 or page % 10 == 0:
            print(f"{page}페이지 확인: {dates[-1]} ~ {dates[0]}")

        # 대상 시작 월보다 오래된 거래가 등장하면 수집 완료
        if dates[-1] < date.fromisoformat(required[0] + "-01"):
            completed = True
            break

    # 여기부터는 for문 밖, collect() 함수 안

    if not completed:
        print(
            "과거 경계에 아직 도달하지 않았다. "
            "원본은 작업 폴더에 보관됐다. "
            "max-pages를 늘려 다시 실행하면 된다."
        )

        raise IncompleteBackfillError(
            f"백필 미완료: {page}페이지까지 저장됨. --max-pages를 늘려 재실행하세요"
        )

    # 종료 월의 최신 방향 경계 확인
    if newest is None:
        raise ValueError("최신 계약일을 확인하지 못했다")

    newest_month = newest.strftime("%Y-%m")

    if newest_month < required[-1]:
        raise ValueError("요청한 종료 월의 계약이 없다")

    if newest_month == required[-1] and not monthly_refresh:
        raise ValueError("종료 월보다 최신 계약월이 없어 상한 경계를 확인하지 못했다")

    # 모든 페이지를 다시 조회해 처음 수집한 원본과 비교한다.
    # 단, 제공기관의 동일 시점 스냅샷을 보장하는 것은 아니다.
    for checked_page, current in _page_requests(
        key,
        range(1, page + 1),
        workers,
    ):
        if current is None:
            raise RuntimeError(f"{checked_page}페이지 재검증 응답이 없다")

        parse_page(current, checked_page)

        saved_name = f"page_{checked_page:06d}.json"

        if hashlib.sha256(current).hexdigest() != checksums[saved_name]:
            raise RuntimeError(
                f"{checked_page}페이지 API 응답 변경: --restart로 처음부터 다시 수집하세요."
            )

    manifest = {
        "source": final.parent.name,
        "source_url": ("https://data.seoul.go.kr/dataList/OA-21276/S/1/datasetView.do"),
        "base_date": final.name,
        "collected": final.name,
        "row_count": row_count,
        "files": checksums,
        "source_consistency": "two_pass_checked_not_atomic",
    }

    if monthly_refresh:
        manifest["collection_mode"] = "monthly_refresh"

    (work / "manifest.json").write_text(
        json.dumps(
            manifest,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 원본 검증 및 계약월별 정제
    verified = read_manifest(work)
    actual = {}

    for month, rows in iter_requested_months(work, verified, required[0], required[-1]):
        first = date.fromisoformat(f"{month}-01")

        last = date(
            first.year,
            first.month,
            calendar.monthrange(first.year, first.month)[1],
        )

        cleaned, report = clean_rows(rows, first, last)

        actual[month] = (
            len(rows),
            len(cleaned),
            report.invalid,
        )

    if set(actual) != set(required):
        missing = sorted(set(required) - set(actual))
        raise ValueError(f"계약월 누락: {missing}")

    final.parent.mkdir(parents=True, exist_ok=True)

    # 모든 검증이 완료되면 최종 스냅샷 확정
    work.rename(final)

    # 최종 manifest에 체크섬이 있으므로 보조 파일 정리
    for checksum_file in final.glob("page_*.sha256"):
        checksum_file.unlink()

    print("\n===== 월별 수집 결과 =====")

    for month in required:
        count, cleaned, invalid = actual[month]

        print(f"{month}: 원본 {count:,}건 / 정제 {cleaned:,}건 / 형식 오류 {invalid}건")

    print(f"\n저장한 원본: {len(checksums)}페이지 / {row_count:,}건")

    print("스냅샷 경로:", final)
    print("원본 무결성 검사: 통과")
    print("DB 적재: 미실행")


def collect_monthly(
    root: Path,
    *,
    as_of: date | None = None,
    max_pages: int = 350,
    workers: int = 4,
    restart: bool = False,
) -> Path:
    """한국 기준 직전 3개월의 전월세 원본을 다시 수집한다."""
    today = as_of or datetime.now(timezone(timedelta(hours=9))).date()

    start_month, end_month = recent_closed_months(today)

    return collect(
        start_month,
        end_month,
        max_pages,
        root,
        restart=restart,
        workers=workers,
        as_of=today,
        monthly_refresh=True,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument("--monthly", action="store_true", help="한국 기준 직전 3개 계약월 갱신")
    parser.add_argument("--start-month")
    parser.add_argument("--end-month")
    parser.add_argument("--max-pages", type=int)
    parser.add_argument(
        "--workers",
        type=int,
        choices=range(1, 5),
        help="동시 API 요청 수(기본값: 일반 백필 1, 월간 갱신 4)",
    )
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument(
        "--restart", action="store_true", help="이전 작업을 보관하고 첫 페이지부터 수집"
    )

    args = parser.parse_args(argv)

    if args.monthly:
        if args.start_month is not None or args.end_month is not None:
            parser.error("--monthly에는 --start-month와 --end-month를 지정할 수 없다")
        collect_monthly(
            args.root,
            max_pages=350 if args.max_pages is None else args.max_pages,
            workers=4 if args.workers is None else args.workers,
            restart=args.restart,
        )
        return

    if args.start_month is None or args.end_month is None:
        parser.error("일반 백필에는 --start-month와 --end-month가 필요하다")
    collect(
        args.start_month,
        args.end_month,
        150 if args.max_pages is None else args.max_pages,
        args.root,
        restart=args.restart,
        workers=1 if args.workers is None else args.workers,
    )


if __name__ == "__main__":
    main()
