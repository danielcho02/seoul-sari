"""지하철 그래프 원천 파서(S2b). 원본 바이트 → 행. 네트워크·DB를 쓰지 않는다.

- 역사마스터 OA-21232(서울 열린데이터 subwayStationMaster): 전 노선 역 id·이름·호선·좌표
- 역별 열차시간표 OA-22750(SearchSTNTimeTableByIDService): 역 하나·요일·방향의 열차 시각
- 서울교통공사 역 좌표 15099316, 역간 소요시간 15057802(data.go.kr 파일, 1~8호선)

열 이름은 모두 아래 상수에 모은다. 서울 열린데이터 두 서비스는 2026-10-19 샘플키
(`http://openapi.seoul.go.kr:8088/sample/json/<서비스>/1/5/...`) 응답으로 확인했다.
data.go.kr 두 파일은 내려받지 않아 열 이름이 미확인이다. 실제 파일을 받으면 여기만 고친다.
"""

import csv
import io
import json
import math
import re
from dataclasses import dataclass

from sari.commute.graph import check_point

# 역사마스터(확인함): {"subwayStationMaster": {"RESULT": {...}, "row": [{...}]}}
MASTER_SERVICE = "subwayStationMaster"
MASTER_CODE = "BLDN_ID"  # 시간표의 STATION_CD와 같은 값(예: 서울역 1호선 0150)
MASTER_NAME = "BLDN_NM"
MASTER_LINE = "ROUTE"  # 예: "1호선". 1~9호선 밖 노선의 표기는 미확인(샘플은 앞 5행만 준다)
# 그래프·경로(legs)의 노선 id는 프런트 노선 id다(노선 색·범례 키, 2026-10-19 합의).
FRONTEND_LINE_IDS = frozenset(
    {
        *map(str, range(1, 10)),
        "신분당",
        "경의중앙",
        "공항철도",
        "수인분당",
        "경춘",
        "우이신설",
        "신림",
    }
)
# 번호 없는 노선 표기 → 프런트 id. 실제 ROUTE 표기는 미확인이라 운행 이름과 흔한 법정·옛 이름을
# 함께 둔다(경의선·중앙선 = 경의중앙선, 분당선·수인선 = 수인분당선). 모르는 표기는 그대로 두고
# 빌드 보고 unmapped_lines에 남는다.
LINE_ALIASES = {
    "신분당선": "신분당",
    "경의중앙선": "경의중앙",
    "경의선": "경의중앙",
    "중앙선": "경의중앙",
    "공항철도1호선": "공항철도",
    "공항철도선": "공항철도",
    "수인분당선": "수인분당",
    "분당선": "수인분당",
    "수인선": "수인분당",
    "경춘선": "경춘",
    "우이신설선": "우이신설",
    "우이신설경전철": "우이신설",
    "신림선": "신림",
    "신림경전철": "신림",
    "경부선": "1",
    "경원선": "1",
    "경인선": "1",
    "장항선": "1",
    "일산선": "3",
    "과천선": "4",
    "안산선": "4",
    "진접선": "4",
    "7호선(인천)": "7",
    "별내선": "8",
    "9호선(연장)": "9",
    "신분당선(연장)": "신분당",
    "신분당선(연장2)": "신분당",
}
MASTER_LAT = "LAT"
MASTER_LNG = "LOT"

# 역별 열차시간표(확인함). 시각 "00:00:00"은 값 없음(출발역의 도착, 종착역의 출발)이다.
TT_LINE = "LINE_NUM"  # 예: "01호선"
TT_STATION = "STATION_CD"
TT_TRAIN = "TRAIN_NO"
TT_ARRIVE = "ARRIVETIME"
TT_LEAVE = "LEFTTIME"
TT_WEEK = "WEEK_TAG"  # 1 평일, 2 토요일, 3 휴일
TT_INOUT = "INOUT_TAG"  # 1 상행·내선, 2 하행·외선
TT_EXPRESS = "EXPRESS_YN"  # G 일반, D 급행(9호선 E열차가 D로 나온다)
TT_WEEKDAY = "1"
TT_EXPRESS_FLAG = "D"
NO_TIME = "00:00:00"

# 서울교통공사 역 좌표 15099316(미확인 — 파일을 받으면 확인)
COORD_LINE = "호선"
COORD_NAME = "역명"
COORD_LAT = "위도"
COORD_LNG = "경도"

# 서울교통공사 역간 소요시간 15057802(미확인). 행 순서가 노선 순서이고, 소요시간(분:초)과
# 역간거리는 앞 행 역에서 이 역까지라고 가정한다. 0/0 또는 둘 다 빈 칸인 행은 노선·지선의 첫 역이다.
INTERVAL_LINE = "호선"
INTERVAL_NAME = "역명"
INTERVAL_TIME = "소요시간"
INTERVAL_KM = "역간거리(km)"

_PAREN = re.compile(r"\(.*?\)")
_NUMBERED_LINE = re.compile(r"^0*([1-9])(호선)?$")
_MMSS = re.compile(r"^(\d+):([0-5]\d)$")
_HMS = re.compile(r"^(\d{2}):([0-5]\d):([0-5]\d)$")


@dataclass(frozen=True)
class MasterRow:
    code: str
    name: str
    line: str
    lat: float
    lng: float


@dataclass(frozen=True)
class CoordRow:
    line: str
    name: str
    lat: float
    lng: float


@dataclass(frozen=True)
class IntervalRow:
    line: str
    name: str
    minutes: float | None  # 앞 행 역 → 이 역. None = 빈 칸(첫 역)
    km: float | None


@dataclass(frozen=True)
class StopTime:
    line: str  # 시간표의 LINE_NUM 원문. 운행 구분용이고, 그래프 노선은 역사마스터에서 정한다.
    train: str
    station: str
    minute: float  # 자정부터 분. 출발 시각, 종착역이면 도착 시각
    inout: str
    weekday: bool
    express: bool


STATION_NAME_ALIASES = {
    "당고개": "불암산",
    "뚝섬유원지": "자양",
}


def normalize_name(name: str) -> str:
    """환승역 묶기·원천 간 대조용 역명 정규화."""
    name = _PAREN.sub("", name).strip()

    if name.endswith("역") and len(name) > 2:
        name = name[:-1]

    return STATION_NAME_ALIASES.get(name, name)


def normalize_line(line: str) -> str:
    """노선 표기 → 프런트 노선 id("01호선"·"1호선"·"1" → "1", "경의선" → "경의중앙").

    모든 원천이 이 함수를 거치므로 원천 사이 노선 대조와 그래프 노선 id가 같은 값을 쓴다.
    """
    line = line.strip()
    m = _NUMBERED_LINE.match(line)
    return m.group(1) if m else LINE_ALIASES.get(line, line)


def _api_rows(raw: bytes) -> list[dict]:
    """서울 열린데이터 JSON 응답 → 행. INFO-200(데이터 없음)은 빈 목록, 그 밖의 오류는 거부."""
    data = json.loads(raw)
    for value in data.values():
        if isinstance(value, dict) and "row" in value:
            return value["row"]
    result = data.get("RESULT", {})
    if result.get("CODE") == "INFO-200":
        return []
    raise ValueError(f"서울 열린데이터 오류 응답: {result}")


def _csv_rows(raw: bytes) -> list[dict]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp949")  # data.go.kr 파일은 대개 CP949다
    return list(csv.DictReader(io.StringIO(text)))


def _point(lat: str, lng: str, what: str) -> tuple[float, float]:
    try:
        point = float(lat), float(lng)
    except ValueError as e:
        raise ValueError(f"{what}: 좌표 숫자 오류 ({lat!r}, {lng!r})") from e
    check_point(*point, what)
    return point


def parse_station_master(raw: bytes) -> list[MasterRow]:
    rows = []
    for row in _api_rows(raw):
        try:
            code, name, line = row[MASTER_CODE], row[MASTER_NAME], row[MASTER_LINE]
            lat, lng = _point(row[MASTER_LAT], row[MASTER_LNG], f"역사마스터 {code}")
        except KeyError as e:
            raise ValueError(f"역사마스터 열 누락: {e}") from e
        rows.append(MasterRow(code.strip(), name.strip(), normalize_line(line), lat, lng))
    return rows


def _clock(value: str) -> float | None:
    if value == NO_TIME:
        return None
    m = _HMS.match(value)
    if not m:
        raise ValueError(f"시각 형식 오류: {value!r}")
    h, mi, s = map(int, m.groups())
    return h * 60 + mi + s / 60


def parse_timetable(raw: bytes) -> list[StopTime]:
    stops = []
    for row in _api_rows(raw):
        try:
            leave, arrive = _clock(row[TT_LEAVE]), _clock(row[TT_ARRIVE])
            minute = leave if leave is not None else arrive
            if minute is None:
                raise ValueError(f"시각이 없는 시간표 행: {row[TT_TRAIN]} {row[TT_STATION]}")
            stops.append(
                StopTime(
                    line=row[TT_LINE],
                    train=row[TT_TRAIN],
                    station=row[TT_STATION],
                    minute=minute,
                    inout=row[TT_INOUT],
                    weekday=row[TT_WEEK] == TT_WEEKDAY,
                    express=row[TT_EXPRESS] == TT_EXPRESS_FLAG,
                )
            )
        except KeyError as e:
            raise ValueError(f"시간표 열 누락: {e}") from e
    return stops


def parse_metro_coords(raw: bytes) -> list[CoordRow]:
    rows = []
    for row in _csv_rows(raw):
        try:
            name = row[COORD_NAME].strip()
            lat, lng = _point(row[COORD_LAT], row[COORD_LNG], f"역 좌표 {name}")
            rows.append(CoordRow(normalize_line(row[COORD_LINE]), name, lat, lng))
        except KeyError as e:
            raise ValueError(f"역 좌표 열 누락: {e}") from e
    return rows


def _non_negative(value: str, what: str) -> float | None:
    """빈 칸은 None(0분으로 바꾸면 0분 간선이 생긴다), "분:초" 또는 숫자. 음수·숫자 아님은 거부."""
    value = value.strip()
    if not value:
        return None
    m = _MMSS.match(value)
    try:
        number = int(m.group(1)) + int(m.group(2)) / 60 if m else float(value)
    except ValueError as e:
        raise ValueError(f"{what} 형식 오류: {value!r}") from e
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{what} 형식 오류: {value!r}")
    return number


def parse_intervals(raw: bytes) -> list[IntervalRow]:
    rows = []
    for row in _csv_rows(raw):
        try:
            name = row[INTERVAL_NAME].strip()
            minutes = _non_negative(row[INTERVAL_TIME], f"소요시간({name})")
            km = _non_negative(row[INTERVAL_KM], f"역간거리({name})")
            if (minutes is None) != (km is None):
                raise ValueError(f"역간 소요시간 {name}: 소요시간과 역간거리 중 하나만 비어 있다")
            rows.append(IntervalRow(normalize_line(row[INTERVAL_LINE]), name, minutes, km))
        except KeyError as e:
            raise ValueError(f"역간 소요시간 열 누락: {e}") from e
    return rows
