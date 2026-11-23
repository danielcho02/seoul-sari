"""서울시 전월세 실거래 로컬 백필 수집기."""

import argparse
import calendar
import hashlib
import json
import os
from datetime import date
from pathlib import Path

from sari.data.rent_clean import API_KEY, clean_rows
from sari.data.rent_collect import contract_date, fetch_page
from sari.data.rent_source import iter_complete_months
from sari.data.snapshot import read_manifest


def months_between(start: str, end: str) -> list[str]:
    first = date.fromisoformat(f"{start}-01")
    last = date.fromisoformat(f"{end}-01")

    if first > last or last >= date.today().replace(day=1):
        raise ValueError("시작 월 <= 종료 월 < 이번 달이어야 한다")

    result = []
    year, month = first.year, first.month

    while (year, month) <= (last.year, last.month):
        result.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)

    return result


def parse_page(raw: bytes, page: int):
    body = json.loads(raw)[API_KEY]

    if body["RESULT"]["CODE"] != "INFO-000":
        raise ValueError(f"{page}페이지 API 오류")

    total = int(body["list_total_count"])
    rows = body["row"]

    expected = min(1000, total - (page - 1) * 1000)

    if expected <= 0 or len(rows) != expected:
        raise ValueError(f"{page}페이지 행 수 오류")

    dates = [contract_date(row) for row in rows]

    if any(a < b for a, b in zip(dates, dates[1:], strict=False)):
        raise ValueError(f"{page}페이지 날짜 순서 오류")

    return total, dates


def collect(
    start_month: str,
    end_month: str,
    max_pages: int,
    root: Path,
):
    required = months_between(start_month, end_month)

    if not 1 <= max_pages <= 3500:
        raise ValueError("max_pages는 1~3500 범위여야 한다")

    key = os.environ["SEOUL_OPEN_API_KEY"]
    collected = date.today().isoformat()

    source = f"seoul-rent-backfill-{start_month}-{end_month}"

    work = root / "raw" / ".rent-backfill-work" / source / collected
    final = root / "raw" / source / collected

    if final.exists():
        raise FileExistsError(f"이미 확정된 스냅샷: {final}")

    work.mkdir(parents=True, exist_ok=True)

    # 이전 실행에서 남은 미완성 임시 파일 제거
    for part in work.glob("*.part"):
        part.unlink()

    # 재개 시 첫 페이지가 이전 실행과 같은지 확인
    cached_first = work / "page_000001.json"

    if cached_first.exists():
        live, _, _ = fetch_page(key, 1)

        if live != cached_first.read_bytes():
            raise RuntimeError(
                "수집 재개 전에 API 첫 페이지가 변경됐다. 기존 데이터와 혼합하지 않는다."
            )

        print("기존 첫 페이지 확인: 재개 가능")

    total_expected = None
    previous_date = None
    checksums = {}
    row_count = 0
    completed = False
    newest = None

    page = 0

    for page in range(1, max_pages + 1):
        path = work / f"page_{page:06d}.json"
        checksum_path = path.with_suffix(".sha256")

        if path.exists():
            # 기존 페이지를 재사용할 때 체크섬 검증
            if not checksum_path.exists():
                raise RuntimeError(
                    f"{page}페이지 체크섬 기록이 없습니다. "
                    "검증되지 않은 캐시는 재사용할 수 없습니다."
                )

            raw = path.read_bytes()

            expected_hash = checksum_path.read_text(encoding="ascii").strip()

            actual_hash = hashlib.sha256(raw).hexdigest()

            if actual_hash != expected_hash:
                raise RuntimeError(
                    f"{page}페이지 체크섬 불일치: 저장된 원본이 변경되었거나 손상되었습니다."
                )

        else:
            # 새로운 페이지를 API에서 수집
            raw, _, _ = fetch_page(key, page)

            # 임시 파일에 저장한 뒤 원본 파일 확정
            part = path.with_suffix(".part")
            part.write_bytes(raw)
            part.replace(path)

            # 체크섬을 별도 파일로 기록
            digest = hashlib.sha256(raw).hexdigest()

            checksum_part = checksum_path.with_name(checksum_path.name + ".part")
            checksum_part.write_text(digest, encoding="ascii")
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
        return

    # 종료 월의 최신 방향 경계 확인
    if newest is None or newest.strftime("%Y-%m") <= end_month:
        raise ValueError("종료 월보다 최신 계약월이 없어 상한 경계를 확인하지 못했다")

    # 수집 종료 시 첫 페이지 변경 여부 재검사
    live, _, _ = fetch_page(key, 1)

    if hashlib.sha256(live).hexdigest() != checksums["page_000001.json"]:
        raise RuntimeError("수집 중 API 첫 페이지가 변경됐다. 최종 스냅샷 확정을 보류한다.")

    # 수집 완료 직전 일부 페이지를 다시 요청해 변경 여부 검사
    checkpoints = {page}

    # 중간 페이지도 검사
    if page > 2:
        checkpoints.add(page // 2)

    # 긴 백필에서는 25페이지 간격으로 추가 검사
    checkpoints.update(range(25, page, 25))

    # 첫 페이지는 위에서 이미 검사함
    checkpoints.discard(1)

    for checked_page in sorted(checkpoints):
        current, _, _ = fetch_page(key, checked_page)

        saved_name = f"page_{checked_page:06d}.json"
        saved_hash = checksums[saved_name]
        current_hash = hashlib.sha256(current).hexdigest()

        if current_hash != saved_hash:
            raise RuntimeError(
                f"{checked_page}페이지 API 응답 변경: "
                "수집 도중 서버 데이터가 변경됐을 수 있습니다. "
                "스냅샷 확정을 중단합니다."
            )

    manifest = {
        "source": source,
        "source_url": ("https://data.seoul.go.kr/dataList/OA-21276/S/1/datasetView.do"),
        "base_date": collected,
        "collected": collected,
        "row_count": row_count,
        "files": checksums,
    }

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

    for month, rows in iter_complete_months(work, verified):
        if month not in required:
            continue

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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()

    parser.add_argument("--start-month", required=True)
    parser.add_argument("--end-month", required=True)
    parser.add_argument("--max-pages", type=int, default=150)
    parser.add_argument("--root", type=Path, default=Path("data"))

    args = parser.parse_args()

    collect(
        args.start_month,
        args.end_month,
        args.max_pages,
        args.root,
    )
