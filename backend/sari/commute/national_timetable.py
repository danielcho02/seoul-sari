from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import time
from io import BytesIO
from itertools import pairwise
from pathlib import Path

from sari.commute.sources import MasterRow, StopTime, normalize_line, normalize_name

TARGET_LINES = {
    "경의중앙선": "경의중앙",
    "경춘선": "경춘",
    "수인분당선": "수인분당",
    "인천국제공항선": "공항철도",
    "수도권 경량도시철도 신림선": "신림",
    "수도권 경량도시철도 우이신설선": "우이신설",
    "신분당선": "신분당",
    "수도권 도시철도 7호선": "7",
}


NAME_ALIASES = {
    "경의중앙": {
        "1양원": "양원",
        "1양정": "양정",
        "디엠시": "디지털미디어시티",
        "항공대": "화전",
        "홍대입": "홍대입구",
        "효창공": "효창공원앞",
    },
    "경춘": {
        "평내호": "평내호평",
    },
    "수인분당": {
        "강남구": "강남구청",
        "남동인": "남동인더스파크",
        "대모산": "대모산입구",
        "로데오": "압구정로데오",
        "매탄권": "매탄권선",
        "소래포": "소래포구",
        "수원시": "수원시청",
        "신수원": "수원",
        "신인천": "인천",
        "인천논": "인천논현",
        "신길온": "신길온천",
    },
}


@dataclass(frozen=True)
class NationalStop:
    line: str
    route: str
    train: str
    origin: str
    destination: str
    station: str
    minute: float
    external_code: str | None = None


def station_name(line: str, value: str) -> str:
    name = normalize_name(value)
    return NAME_ALIASES.get(line, {}).get(name, name)


def parse_clock(value) -> float | None:
    if value is None:
        return None

    if isinstance(value, time):
        return value.hour * 60 + value.minute + value.second / 60

    text = str(value).strip()
    parts = [part.strip() for part in text.split(":")]

    if not text or not any(parts):
        return None

    # 실제 신림선 원천 데이터에서 확인된 잘못된 시각.
    if text == ":0:59":
        return None

    if len(parts) not in (2, 3):
        raise ValueError(f"잘못된 시각: {value!r}")

    hour = int(parts[0])
    minute = int(parts[1])
    second = int(parts[2]) if len(parts) == 3 else 0

    if not (0 <= hour < 48 and 0 <= minute < 60 and 0 <= second < 60):
        raise ValueError(f"잘못된 시각: {value!r}")

    return hour * 60 + minute + second / 60


def split_numbered(
    value,
    separator: str,
) -> dict[str, str]:
    if value is None:
        return {}

    result = {}

    for item in str(value).split(separator):
        code, sep, content = item.partition("-")

        if not sep or not code.strip():
            raise ValueError(f"잘못된 정거장 항목: {item!r}")

        code = code.strip()

        if code in result:
            raise ValueError(f"중복 정거장 번호: {code}")

        result[code] = content.strip()

    return result


def split_airport_times(value) -> dict[str, str]:
    if value is None:
        return {}

    parts = [part.strip() for part in str(value).split("+")]

    if len(parts) % 2:
        raise ValueError(f"잘못된 공항철도 시각: {value!r}")

    result = {}

    for i in range(0, len(parts), 2):
        code = parts[i]

        if code in result:
            raise ValueError(f"중복 정거장 번호: {code}")

        result[code] = parts[i + 1]

    return result


def parse_row(row: tuple) -> list[NationalStop]:
    line = TARGET_LINES.get(row[2])

    if line is None:
        return []

    if row[6] != "평일" or row[5] != "일반":
        return []

    train = str(row[0]).strip()
    route = str(row[1]).strip()
    origin = station_name(line, str(row[3]))
    destination = station_name(line, str(row[4]))

    stations = str(row[7]).strip()
    arrival = row[8]
    departure = row[9]

    common = {
        "line": line,
        "route": route,
        "train": train,
        "origin": origin,
        "destination": destination,
    }

    if "+" not in stations and "," not in stations:
        minute = parse_clock(departure)

        if minute is None:
            minute = parse_clock(arrival)

        if minute is None:
            raise ValueError(f"시각 누락: {train} {stations}")

        return [
            NationalStop(
                **common,
                station=station_name(line, stations),
                minute=minute,
            )
        ]

    separator = "+" if "+" in stations else ","
    names = split_numbered(stations, separator)

    if line == "공항철도":
        arrivals = split_airport_times(arrival)
        departures = split_airport_times(departure)
    else:
        arrivals = split_numbered(arrival, separator)
        departures = split_numbered(departure, separator)

    unknown = (set(arrivals) | set(departures)) - set(names)

    if unknown:
        raise ValueError(f"정거장 번호 불일치: {unknown}")

    result = []

    terminal_code = next(reversed(names))

    for code, name in names.items():
        minute = parse_clock(departures.get(code))

        if minute is None:
            minute = parse_clock(arrivals.get(code))

        if minute is None:
            if code == terminal_code and station_name(line, name) == destination:
                continue

            raise ValueError(f"시각 누락: {train} {name}")

        result.append(
            NationalStop(
                **common,
                station=station_name(line, name),
                minute=minute,
                external_code=code,
            )
        )

    return result


def read_national_timetable(
    path: Path | BytesIO,
) -> tuple[list[NationalStop], dict[str, int]]:
    # 로컬 XLSX 가공 시에만 필요한 의존성.
    from openpyxl import load_workbook

    workbook = load_workbook(
        path,
        read_only=True,
        data_only=True,
    )

    stops = []
    counts = defaultdict(int)

    try:
        sheet = workbook.worksheets[0]

        for row_number, row in enumerate(
            sheet.iter_rows(
                min_row=2,
                values_only=True,
            ),
            start=2,
        ):
            try:
                parsed = parse_row(row)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"XLSX {row_number}행 파싱 실패: {exc}") from exc

            stops.extend(parsed)

            for stop in parsed:
                counts[stop.line] += 1

    finally:
        workbook.close()

    return stops, dict(counts)


# 확보한 평일 시간표에서 07:00~09:00 운행이 없는 역사.
# 원본 역사마스터는 보존하고 출근시간대 서비스 그래프에서만 제외한다.
MORNING_EXCLUDED_STATIONS = {
    "1285": "임진강",
    "1286": "운천",
}

# 역사마스터의 경원선 구간 중 경의중앙선 운행 역사.
MASTER_LINE_CORRECTIONS = {
    "1008": "경의중앙",
    "1009": "경의중앙",
    "1010": "경의중앙",
    "1011": "경의중앙",
    "1012": "경의중앙",
    "1013": "경의중앙",
    "1014": "경의중앙",
}


# 기존 역 좌표를 활용하는 공용 운행 역사.
# 새로운 코드는 공식 역사 코드가 아닌 내부 식별자이다.
SHARED_PLATFORMS = {
    "경의중앙": {
        "1953",  # 대곡
        "1003",  # 용산
    },
    "경춘": {
        "1019",  # 광운대
        "1203",  # 망우
        "1202",  # 상봉
        "1201",  # 중랑
        "1014",  # 청량리
        "1015",  # 회기
    },
    "수인분당": {
        "1013",  # 왕십리
        "1014",  # 청량리
        "1755",  # 한대앞
        "1756",  # 중앙
        "1757",  # 고잔
        "1758",  # 초지
        "1759",  # 안산
        "1760",  # 신길온천
        "1761",  # 정왕
        "1762",  # 오이도
    },
}


def supplement_service_master(
    master: list[MasterRow],
) -> list[MasterRow]:
    result = [
        replace(
            row,
            line=MASTER_LINE_CORRECTIONS.get(
                row.code,
                row.line,
            ),
        )
        for row in master
    ]

    by_code = {row.code: row for row in result}

    existing = {(row.line, normalize_name(row.name)) for row in result}

    for line, source_codes in SHARED_PLATFORMS.items():
        for source_code in sorted(source_codes):
            source = by_code.get(source_code)

            if source is None:
                continue

            key = (
                line,
                normalize_name(source.name),
            )

            if key in existing:
                continue

            internal_code = f"{source_code}:{line}"

            if internal_code in by_code:
                raise ValueError(f"공용 역사 코드 충돌: {internal_code}")

            extra = replace(
                source,
                code=internal_code,
                line=line,
            )

            result.append(extra)
            by_code[internal_code] = extra
            existing.add(key)

    return result


def to_stop_times(
    stops: list[NationalStop],
    master: list[MasterRow],
) -> list[StopTime]:
    index = defaultdict(list)

    for row in master:
        key = (row.line, normalize_name(row.name))
        index[key].append(row)

    trips = defaultdict(list)

    for stop in stops:
        key = (
            stop.line,
            stop.route,
            stop.train,
            stop.origin,
            stop.destination,
        )
        trips[key].append(stop)

    mapped = {}
    trip_edges = {}
    unmatched = set()

    for key, trip in trips.items():
        records = []

        for stop in trip:
            candidates = index[(stop.line, stop.station)]

            if not candidates:
                unmatched.add((stop.line, stop.station))
                continue

            exact = [row for row in candidates if row.code == stop.external_code]

            if len(exact) == 1:
                station = exact[0]
            elif len(candidates) == 1:
                station = candidates[0]
            else:
                raise ValueError(f"역사 매핑 모호: {stop.line} {stop.station}")

            records.append((stop, station.code))

        if len(records) < 2:
            continue

        mapped[key] = records

        trip_edges[key] = {(a[1], b[1]) for a, b in pairwise(records) if a[1] != b[1]}

    if unmatched:
        raise ValueError(f"미매핑 역사: {sorted(unmatched)}")

    directions = {}
    by_line = defaultdict(list)

    for key in mapped:
        by_line[key[0]].append(key)

    for keys in by_line.values():
        remaining = sorted(
            keys,
            key=lambda key: (
                -len(trip_edges[key]),
                key,
            ),
        )

        reference = set()
        opposite = set()

        while remaining:
            deferred = []
            progress = False

            for key in remaining:
                edges = trip_edges[key]
                reverse = {(b, a) for a, b in edges}

                same = bool(edges & reference or reverse & opposite)

                different = bool(edges & opposite or reverse & reference)

                if same and different:
                    raise ValueError(f"운행 방향 충돌: {key}")

                if not reference or same:
                    directions[key] = "1"
                    reference.update(edges)
                    opposite.update(reverse)

                elif different:
                    directions[key] = "2"
                    opposite.update(edges)
                    reference.update(reverse)

                else:
                    deferred.append(key)
                    continue

                progress = True

            if not progress:
                # 기존 운행 방향과 공통 간선이 없는
                # 독립 운행 구간을 별도로 판별한다.
                seed = deferred.pop(0)
                edges = trip_edges[seed]

                if not edges:
                    raise ValueError(f"운행 간선 없음: {seed}")

                directions[seed] = "1"

                reference.update(edges)
                opposite.update((b, a) for a, b in edges)

            remaining = deferred

    result = []

    for key, records in mapped.items():
        direction = directions[key]
        train_id = "national:" + "|".join(key[1:])

        previous = None
        offset = 0

        for stop, code in records:
            minute = stop.minute + offset

            if previous is not None and minute < previous:
                # 자정을 통과한 열차 운행편.
                if previous - minute > 720:
                    offset += 1440
                    minute += 1440
                else:
                    raise ValueError(f"정차 시각 역전: {key} {stop.station}")

            result.append(
                StopTime(
                    line=stop.line,
                    train=train_id,
                    station=code,
                    minute=minute,
                    inout=direction,
                    weekday=True,
                    express=False,
                )
            )

            previous = minute

    return result


NATIONAL_ONLY_LINES = frozenset(
    {
        "경의중앙",
        "경춘",
        "공항철도",
        "수인분당",
        "신림",
        "신분당",
        "우이신설",
    }
)


def merge_stop_times(
    seoul: list[StopTime],
    national: list[StopTime],
    master: list[MasterRow],
) -> list[StopTime]:
    line_of = {row.code: row.line for row in master}

    result = []

    for stop in seoul:
        line = line_of.get(stop.station)

        if line is None:
            continue

        if line in NATIONAL_ONLY_LINES:
            continue

        if normalize_line(stop.line) != line:
            continue

        result.append(stop)

    for stop in national:
        line = line_of.get(stop.station)

        if line is None:
            raise ValueError(f"신규 시간표 역사 누락: {stop.station}")

        if normalize_line(stop.line) != line:
            raise ValueError(f"신규 시간표 노선 불일치: {stop.station}")

        if line in NATIONAL_ONLY_LINES or line == "7":
            result.append(stop)

    return result


DUPLICATE_STATION_CODES = {
    "1001": "0150",
    "1949": "0309",
    "2753": "3753",
    "2754": "3754",
    "2755": "3755",
    "2756": "3756",
    "2757": "3757",
    "2758": "3758",
    "2759": "3759",
    "2760": "3760",
    "2761": "3761",
}


def consolidate_duplicate_stations(
    master: list[MasterRow],
    stops: list[StopTime],
) -> tuple[list[MasterRow], list[StopTime]]:
    by_code = {row.code: row for row in master}
    replacements = {}

    for old_code, new_code in DUPLICATE_STATION_CODES.items():
        old = by_code.get(old_code)
        new = by_code.get(new_code)

        if old is None:
            continue

        if new is None:
            raise ValueError(f"중복 역사 통합 대상 없음: {new_code}")

        if old.line != new.line or normalize_name(old.name) != normalize_name(new.name):
            raise ValueError(f"중복 역사 통합 불일치: {old_code}, {new_code}")

        replacements[old_code] = new_code

    result_master = [row for row in master if row.code not in replacements]

    result_stops = list(
        dict.fromkeys(
            replace(
                stop,
                station=replacements.get(
                    stop.station,
                    stop.station,
                ),
            )
            for stop in stops
        )
    )

    return result_master, result_stops
