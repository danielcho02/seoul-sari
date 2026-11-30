"""통근 그래프 원천 데이터 수집 및 스냅샷 생성.

원본 API 응답과 CSV 바이트를 변경하지 않는다.
시간표 수집 실패 시 같은 수집일의 작업 폴더에서 재개한다.
"""

import argparse
import json
import os
import re
import time
import urllib.error
from datetime import date
from http.client import IncompleteRead
from pathlib import Path
from urllib.parse import quote

from sari.commute.sources import (
    FRONTEND_LINE_IDS,
    MASTER_SERVICE,
    parse_intervals,
    parse_metro_coords,
    parse_station_master,
    parse_timetable,
)
from sari.data.seoul_http import (
    RETRYABLE_HTTP_CODES,
    get_opener,
    validate_seoul_url,
)
from sari.data.snapshot import read_snapshot, write_snapshot

API_HOST = "http://openapi.seoul.go.kr:8088"
TIMETABLE_SERVICE = "SearchSTNTimeTableByIDService"

MASTER_SOURCE = "seoul-station-master"
TIMETABLE_SOURCE = "seoul-timetable"

MASTER_URL = "https://data.seoul.go.kr/dataList/OA-21232/S/1/datasetView.do"
TIMETABLE_URL = "https://data.seoul.go.kr/dataList/OA-101/A/1/datasetView.do"

PAGE_SIZE = 1000
REQUEST_DELAY = 0.3
MAX_ATTEMPTS = 3
TIMEOUT = 35


def decode_page(raw: bytes, service: str) -> tuple[int, list[dict]]:
    """API 응답 상태와 전체 행 수를 검증한다."""
    body = json.loads(raw)

    if not isinstance(body, dict):
        raise ValueError("API 응답이 객체가 아니다")

    payload = body.get(service, body)

    if not isinstance(payload, dict):
        raise ValueError("API 응답 형식 오류")

    code = payload.get("RESULT", {}).get("CODE")

    if code == "INFO-200":
        if payload.get("row"):
            raise ValueError("데이터 없음 응답에 행이 존재한다")
        return 0, []

    if code != "INFO-000":
        raise RuntimeError(f"{service}: API 응답 오류 {code}")

    total = int(payload["list_total_count"])
    rows = payload["row"]

    if (
        total <= 0
        or not isinstance(rows, list)
        or not rows
        or len(rows) > PAGE_SIZE
        or len(rows) > total
        or not all(isinstance(row, dict) for row in rows)
    ):
        raise ValueError(f"{service}: API 행 수 또는 형식 오류")

    return total, rows


def fetch_page(
    service: str,
    page: int,
    params: tuple[str, ...] = (),
) -> bytes:
    """서울시 API 원본 응답을 반환한다."""
    if service not in {MASTER_SERVICE, TIMETABLE_SERVICE}:
        raise ValueError("허용되지 않은 서비스")

    if page < 1:
        raise ValueError("페이지 번호 오류")

    if os.environ.get("SARI_ALLOW_INSECURE_SEOUL_API") != "1":
        raise RuntimeError("서울시 HTTP API 사용 허용 설정이 없다")

    key = os.environ.get("SEOUL_OPEN_API_KEY", "")

    if not key:
        raise ValueError("SEOUL_OPEN_API_KEY가 없다")

    start = (page - 1) * PAGE_SIZE + 1
    end = start + PAGE_SIZE - 1

    suffix = "/".join(quote(p, safe="") for p in params)
    url = f"{API_HOST}/{quote(key, safe='')}/json/{service}/{start}/{end}/"

    if suffix:
        url += suffix + "/"

    validate_seoul_url(url)

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with get_opener().open(url, timeout=TIMEOUT) as response:
                raw = response.read()

            decode_page(raw, service)
            time.sleep(REQUEST_DELAY)
            return raw

        except urllib.error.HTTPError as error:
            error.close()

            if error.code not in RETRYABLE_HTTP_CODES:
                raise RuntimeError(f"{service}: HTTP {error.code}") from None

            reason = f"HTTP {error.code}"

        except (
            TimeoutError,
            urllib.error.URLError,
            IncompleteRead,
            ConnectionResetError,
            json.JSONDecodeError,
            UnicodeDecodeError,
        ) as error:
            reason = type(error).__name__

        if attempt == MAX_ATTEMPTS:
            raise RuntimeError(f"{service}: {page}페이지 요청 실패 ({reason})") from None

        print(f"요청 재시도: {service}, page={page}, {reason}")
        time.sleep(2**attempt)

    raise RuntimeError("API 요청 실패")


def cached_page(
    work: Path,
    service: str,
    page: int,
    params: tuple[str, ...],
    prefix: str,
) -> tuple[str, bytes]:
    """저장한 원본 페이지를 재사용하거나 새로 요청한다."""
    work.mkdir(parents=True, exist_ok=True)

    name = f"{prefix}_{page:04d}.json"
    path = work / name

    if path.exists():
        raw = path.read_bytes()
        decode_page(raw, service)
        return name, raw

    raw = fetch_page(service, page, params)

    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(raw)
    temporary.replace(path)

    return name, raw


def collect_pages(
    work: Path,
    service: str,
    params: tuple[str, ...],
    prefix: str,
) -> tuple[dict[str, bytes], list[dict]]:
    """페이지 전체를 수집하고 API 총건수와 대조한다."""
    files = {}
    all_rows = []
    expected_total = None
    page = 1

    while True:
        name, raw = cached_page(work, service, page, params, prefix)
        total, rows = decode_page(raw, service)

        if expected_total is None:
            expected_total = total
        elif total != expected_total:
            raise ValueError("페이지 간 API 총건수 변경")

        expected_size = min(
            PAGE_SIZE,
            max(0, total - (page - 1) * PAGE_SIZE),
        )

        if len(rows) != expected_size:
            raise ValueError(f"{prefix}: {page}페이지 행 수 불일치")

        files[name] = raw
        all_rows.extend(rows)

        if len(all_rows) == expected_total:
            break

        page += 1

    return files, all_rows


def save_snapshot(
    root: Path,
    source: str,
    collected: date,
    files: dict[str, bytes],
    source_url: str,
    row_count: int,
    base_date: str,
) -> Path:
    """완료된 스냅샷을 생성하고 무결성을 재검증한다."""
    folder = root / "raw" / source / collected.isoformat()

    if folder.exists():
        raise FileExistsError(f"이미 존재하는 스냅샷: {folder}")

    folder = write_snapshot(
        root=root,
        source=source,
        collected=collected,
        files=files,
        source_url=source_url,
        base_date=base_date,
        row_count=row_count,
    )

    manifest, saved = read_snapshot(folder)

    if manifest["row_count"] != row_count or saved != files:
        raise ValueError("스냅샷 재검증 실패")

    print(f"저장 완료: {folder}")
    print(f"원본 파일: {len(saved)}개, 행 수: {row_count}")

    return folder


def collect_master(root: Path, collected: date) -> Path:
    """역사마스터 전체를 수집한다."""
    work = root / "raw" / ".commute-work" / collected.isoformat() / MASTER_SOURCE

    files, raw_rows = collect_pages(work, MASTER_SERVICE, (), "master")

    rows = [row for raw in files.values() for row in parse_station_master(raw)]

    codes = {row.code for row in rows}

    if not rows or len(rows) != len(raw_rows):
        raise ValueError("역사마스터 행 수 오류")

    if len(codes) != len(rows):
        raise ValueError("중복 역사 코드")

    if any(not re.fullmatch(r"[A-Za-z0-9]+", code) for code in codes):
        raise ValueError("역사 코드 형식 오류")

    print("역사 수:", len(rows))
    print("노선:", sorted({row.line for row in rows}))

    return save_snapshot(
        root,
        MASTER_SOURCE,
        collected,
        files,
        MASTER_URL,
        len(rows),
        collected.isoformat(),
    )


def collect_csv(
    root: Path,
    collected: date,
    coords_date: str,
    intervals_date: str,
) -> None:
    """CSV 원본을 기존 스냅샷 형식으로 저장한다."""
    incoming = root / "raw" / "_incoming"

    specs = (
        (
            "seoul-metro-coords",
            "metro_coords.csv",
            parse_metro_coords,
            "https://www.data.go.kr/data/15099316/fileData.do",
            coords_date,
        ),
        (
            "seoul-metro-intervals",
            "metro_intervals.csv",
            parse_intervals,
            "https://data.seoul.go.kr/dataList/OA-12034/F/1/datasetView.do",
            intervals_date,
        ),
    )

    # 모든 원천을 검증하기 전에는 스냅샷을 저장하지 않는다.
    prepared = []

    for source, filename, parser, url, base_date in specs:
        raw = (incoming / filename).read_bytes()
        rows = parser(raw)

        if not rows:
            raise ValueError(f"빈 CSV: {filename}")

        prepared.append((source, filename, raw, url, len(rows), base_date))

    pending = []

    # 기존 스냅샷도 모두 검증한 뒤 신규 저장을 시작한다.
    for source, filename, raw, url, row_count, base_date in prepared:
        folder = root / "raw" / source / collected.isoformat()

        if folder.is_symlink():
            raise ValueError(f"심볼릭 링크 스냅샷: {folder}")

        if not folder.exists():
            pending.append((source, filename, raw, url, row_count, base_date))
            continue

        manifest, saved = read_snapshot(folder)

        expected = {
            "source": source,
            "source_url": url,
            "collected": collected.isoformat(),
            "base_date": base_date,
            "row_count": row_count,
        }

        if any(manifest.get(key) != value for key, value in expected.items()) or saved != {
            filename: raw
        }:
            raise FileExistsError(f"기존 CSV 스냅샷 불일치: {folder}")

        print(f"기존 스냅샷 재사용: {folder}")

    for source, filename, raw, url, row_count, base_date in pending:
        save_snapshot(
            root,
            source,
            collected,
            {filename: raw},
            url,
            row_count,
            base_date,
        )


def collect_timetable(
    root: Path,
    collected: date,
    master_folder: Path,
) -> Path:
    """역사별 평일 양방향 시간표를 수집한다."""
    manifest, master_files = read_snapshot(master_folder)

    if manifest["source"] != MASTER_SOURCE:
        raise ValueError("역사마스터 스냅샷이 아니다")

    stations = [station for raw in master_files.values() for station in parse_station_master(raw)]

    if not stations or len(stations) != manifest["row_count"]:
        raise ValueError("역사마스터 행 수 불일치")

    if len({s.code for s in stations}) != len(stations):
        raise ValueError("중복 역사 코드")

    # 원본 역사마스터는 보존하고 지원 노선의 시간표만 수집한다.
    excluded = [s for s in stations if s.line not in FRONTEND_LINE_IDS]
    stations = [s for s in stations if s.line in FRONTEND_LINE_IDS]

    if not stations:
        raise ValueError("지원 노선에 해당하는 역사가 없다")

    print("수집 대상 역사:", len(stations))
    print("지원 범위 밖 역사:", len(excluded))
    print("제외 노선:", sorted({s.line for s in excluded}))
    work = root / "raw" / ".commute-work" / collected.isoformat() / TIMETABLE_SOURCE

    files = {}
    row_count = 0
    empty = []
    total_requests = len(stations) * 2

    for index, station in enumerate(stations, start=1):
        if not re.fullmatch(r"[A-Za-z0-9]+", station.code):
            raise ValueError("역사 코드 형식 오류")

        for direction in ("1", "2"):
            params = (station.code, "1", direction)
            prefix = f"tt_{station.code}_1_{direction}"

            pages, raw_rows = collect_pages(work, TIMETABLE_SERVICE, params, prefix)

            if any(
                row["STATION_CD"] != station.code
                or row["WEEK_TAG"] != "1"
                or row["INOUT_TAG"] != direction
                for row in raw_rows
            ):
                raise ValueError(f"시간표 요청 범위 불일치: {prefix}")

            parsed = [stop for raw in pages.values() for stop in parse_timetable(raw)]

            if len(parsed) != len(raw_rows):
                raise ValueError(f"시간표 파싱 행 수 오류: {prefix}")

            if not parsed:
                empty.append((station.code, station.name, station.line, direction))

            if files.keys() & pages.keys():
                raise ValueError("중복 시간표 파일명")

            files.update(pages)
            row_count += len(parsed)

            done = (index - 1) * 2 + int(direction)

            print(
                f"[{done}/{total_requests}] "
                f"{station.line}호선 {station.name} "
                f"{station.code} 방향 {direction}: "
                f"{len(parsed)}행"
            )

    print("시간표 전체 행 수:", row_count)
    print("데이터 없음 역·방향:", len(empty))

    for item in empty:
        print("INFO-200:", item)

    if row_count == 0:
        raise ValueError("전체 시간표가 비어 있다")

    return save_snapshot(
        root,
        TIMETABLE_SOURCE,
        collected,
        files,
        TIMETABLE_URL,
        row_count,
        collected.isoformat(),
    )


def main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "target",
        choices=("master", "csv", "timetable"),
    )
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument(
        "--collected",
        type=date.fromisoformat,
        default=date.today(),
    )
    parser.add_argument("--master-folder", type=Path)
    parser.add_argument("--coords-date", type=date.fromisoformat)
    parser.add_argument("--intervals-date", type=date.fromisoformat)

    args = parser.parse_args()

    if args.target == "master":
        collect_master(args.root, args.collected)

    elif args.target == "csv":
        if not args.coords_date or not args.intervals_date:
            parser.error("CSV 두 파일의 기준일을 지정해야 한다")

        collect_csv(
            args.root,
            args.collected,
            args.coords_date.isoformat(),
            args.intervals_date.isoformat(),
        )

    else:
        if args.master_folder is None:
            parser.error("--master-folder가 필요하다")

        collect_timetable(args.root, args.collected, args.master_folder)


if __name__ == "__main__":
    main()
