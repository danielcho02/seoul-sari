"""원본 스냅샷 → 지하철 그래프 JSON v1(graph.py 형식)과 검증 보고(S2b).

uv run python -m sari.commute.build <스냅샷 폴더...> --out data/derived/commute_graph_v1.json
    [--dong-walk]   # DATABASE_URL의 adm_dong 대표점으로 dong_station_walk_v1.json도 만든다
    [--min-stations N --min-lines N --min-edges N]   # 최소 개수(기본값은 Minimums)
    [--allow-gaps 범주,범주]  # 알고 넘길 gaps 범주(ALLOWABLE_GAPS). 허용한 항목은 stderr에 찍는다

보고의 failures(최소 개수 미달, 고립 역, 역사마스터와 맞지 않는 역간 소요시간 행)나 gaps가 있으면
종료 코드 1이고 파일을 쓰지 않는다. gaps 범주: uncovered_lines(간선 없는 노선),
stations_without_timetable(시간표 행이 없는 역), unknown_timetable_stations(역사마스터에 없는 시간표
역), lines_without_wait(배차가 없는 노선), disconnected_platforms(열차 간선이 없거나 끊긴 승강장),
oneway_inferred(시간표에 한 방향만 나오지만 허용 목록에 없어 양방향으로 둔 구간)는
--allow-gaps에 범주 이름을 하나씩 적어야 넘긴다. interval_suspect·timetable_suspect(단위·속도
이상)는 넘길 수 없다. timetable_filled(채운 시간표 구간)는 실패가 아니지만 stderr에 찍는다.
API는 load_dong_walk에 지금 그래프 파일의 file_sha256과 adm_dong 대표점을 넘긴다.
어느 쪽이든 만들 때와 다르면 StaleDongWalkError다.

- 역: 역사마스터(전 노선)가 기준이다. 환승역 하나로 묶는 규칙은 셋이다. 같은 역명(괄호·"역"
  제거)이고 300m 안, 이름이 다른 알려진 환승역(TRANSFER_ALIASES)이고 1km 안, 다른 노선이고
  100m 안. 묶은 쌍과 규칙은 보고에 남긴다. 환승 도보는 graph.py 기본값(params)을 쓴다.
- 간선: 1~8호선 서울교통공사 구간은 역간 소요시간(15057802)의 분·km를 쓴다. 나머지(코레일 1호선
  구간, 9호선, 신분당선 등)는 평일 07~09시 일반열차의 연속 정차 시각 차이의 중앙값이고, km는
  두 역 좌표의 직선거리 근사다. 급행은 MVP에서 뺀다. 시간표 구간의 시간이 같은 노선 측정
  경로의 SKIP_PAIR_PATH_RATIO배 이상이면 건너뛴 쌍으로 버리고, 더 짧으면 빠진 구간(순환선 닫는
  구간 등)으로 채운다. 순간이동 같은 틀린 값은 노선별 속도 상한(params.TIMETABLE_MAX_KMH)이 잡는다.
  상한 아래의 틀린 짧은 값은 채워지고 timetable_filled(stderr)로만 보이므로, 실데이터 첫 빌드에서
  그 목록을 확인한다.
  단방향 간선은 params.ONEWAY_SEGMENTS에 명시된 구간뿐이다.
  6호선 응암순환과 경춘선 청량리~상봉의 분석 시간대 운행을 반영한다.
  허용 목록 밖에서는 시간표 한 방향의 누락만으로 단방향을 추정하지 않는다.
- 대기: 노선별 평일 07~09시 역·방향별 배차간격 중앙값의 중앙값을 headway_min으로 넣는다
  (graph.py가 그 절반을 대기로 쓴다).
- 서울교통공사 역 좌표(15099316)는 역사마스터 좌표와 대조만 하고 보고한다.
"""

import argparse
import hashlib
import heapq
import json
import math
import os
import statistics
import sys
import warnings
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import psycopg

from sari.commute.calc import DongWalk, dong_station_walk, haversine_km
from sari.commute.graph import GRAPH_VERSION, Graph, isolated_stations, parse_graph
from sari.commute.national_snapshot import read_national_snapshot
from sari.commute.national_timetable import (
    MORNING_EXCLUDED_STATIONS,
    consolidate_duplicate_stations,
    merge_stop_times,
    supplement_service_master,
    to_stop_times,
)
from sari.commute.params import (
    EXCLUDED_TIMETABLE_SEGMENTS,
    NEAREST_K,
    ONEWAY_SEGMENTS,
    SKIP_PAIR_PATH_RATIO,
    TIMETABLE_DEFAULT_MAX_KMH,
    TIMETABLE_MAX_KMH,
)
from sari.commute.sources import (
    FRONTEND_LINE_IDS,
    CoordRow,
    IntervalRow,
    MasterRow,
    StopTime,
    normalize_line,
    normalize_name,
    parse_intervals,
    parse_metro_coords,
    parse_station_master,
    parse_timetable,
)
from sari.data.snapshot import read_snapshot

COMPLEX_RADIUS_M = 300  # 같은 이름 승강장을 환승역 하나로 볼 최대 거리
PROXIMITY_M = 100  # 이름이 달라도 다른 노선 승강장이 이만큼 가까우면 같은 환승역이다
ALIAS_MAX_M = 1000  # 별칭 환승역 거리 상한(같은 이름의 엉뚱한 역을 막는 안전장치)
# 노선마다 이름이 다른 환승역: 정규화 역명 → 대표 정규화 역명. 확실한 것만 넣고 근거를 단다.
# 확실하지 않은 쌍은 넣지 않고 보고의 near_unmerged(300m 안 다른 노선 미병합 쌍)로 확인한다.
TRANSFER_ALIASES = {
    "이수": "총신대입구",  # 4호선 총신대입구(이수)·7호선 이수: 공식 환승역(서울교통공사 노선도)
}
# 역간 소요시간 행 순서 가정 점검: 직선거리 > 적힌 km × 배수 + 여유면 보고한다.
INTERVAL_SUSPECT_FACTOR, INTERVAL_SUSPECT_SLACK_KM = 2.0, 0.3
# 역간 소요시간 단위 점검(km/분 → km/h). 도시철도 역간 평균은 정차 포함 25~50km/h쯤이라 이 범위를
# 벗어나면 초·분이나 km·m를 바꿔 읽었을 가능성이 크다.
INTERVAL_SPEED_KMH = (15.0, 80.0)
COORD_TOLERANCE_M = 200  # 두 원천의 역 좌표 차이 허용치(큰 역은 출입구·역사 중심이 다르다)
MORNING = (7 * 60, 9 * 60)  # 평일 출근 시간대 [07:00, 09:00)
SEOUL_BBOX = (37.413, 37.715, 126.734, 127.270)  # 서울시 경계 상자(위도·경도 최소·최대)
DONG_WALK_VERSION = 1
REP_POINT_TOLERANCE_DEG = 1e-7  # 약 1cm. 이보다 다르면 대표점을 옮긴 것으로 본다
REBUILD_HINT = "python -m sari.commute.build <스냅샷...> --dong-walk로 그래프와 함께 다시 만든다"
DONG_WALK_FILE = "dong_station_walk_v1.json"
BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = BACKEND_ROOT / "data" / "derived" / "commute_graph_v1.json"
LEGACY_OUT = BACKEND_ROOT.parent / "data" / "derived" / DEFAULT_OUT.name


def default_graph_path() -> Path:
    """그래프만 사용하는 명령도 기존 로컬 파일을 찾는다."""
    if not DEFAULT_OUT.is_file() and LEGACY_OUT.is_file():
        return LEGACY_OUT
    return DEFAULT_OUT


def commute_paths() -> tuple[Path, Path]:
    """환경변수를 우선하고, 기존 로컬 파일 쌍도 읽는다."""
    graph_override = os.environ.get("SARI_COMMUTE_GRAPH")
    walk_override = os.environ.get("SARI_DONG_WALK")
    walk = None if walk_override is None else Path(walk_override)
    if graph_override is not None:
        graph = Path(graph_override)
    else:
        graph = default_graph_path()
        old_walk = LEGACY_OUT.with_name(DONG_WALK_FILE)
        if walk is not None:
            # 기존 도보 파일을 지정한 환경에서는 새 그래프가 생겨도 파일 쌍을 유지한다.
            if LEGACY_OUT.is_file() and walk.resolve() == old_walk.resolve():
                graph = LEGACY_OUT
        elif (
            not DEFAULT_OUT.with_name(DONG_WALK_FILE).is_file()
            and LEGACY_OUT.is_file()
            and old_walk.is_file()
        ):
            graph = LEGACY_OUT
    return graph, graph.parent / DONG_WALK_FILE if walk is None else walk


SOURCES: dict[str, Callable[[bytes], list[Any]]] = {
    "seoul-station-master": parse_station_master,
    "seoul-metro-coords": parse_metro_coords,
    "seoul-metro-intervals": parse_intervals,
    "seoul-timetable": parse_timetable,
}

Segment = tuple[str, str, str]  # (노선, 역 코드 작은 쪽, 큰 쪽)
Directed = tuple[str, str, str]  # (노선, 출발역 코드, 도착역 코드)
# --allow-gaps로 알고 넘길 수 있는 gaps 범주. 단위·속도 이상(interval_suspect·timetable_suspect)은
# 그래프 값 자체가 틀린 것이라 넘길 수 없다.
ALLOWABLE_GAPS = (
    "uncovered_lines",
    "stations_without_timetable",
    "unknown_timetable_stations",
    "lines_without_wait",
    "disconnected_platforms",
    "oneway_inferred",
)


@dataclass(frozen=True)
class Minimums:
    """실데이터 최소 개수. 빈 응답(INFO-200)·잘린 페이지로 만든 그래프를 막는다."""

    stations: int = (
        500  # 역사마스터 784행(2026-10-19 샘플 list_total_count), 환승역을 묶어도 600 안팎
    )
    lines: int = 9  # 1~9호선만으로 9개
    edges: int = 250  # 1~8호선 서울교통공사 구간만 약 280개


class StaleDongWalkError(ValueError):
    """dong_station_walk가 지금과 다른 그래프나 대표점으로 만들어졌다."""


@dataclass(frozen=True)
class BuildReport:
    stations: int
    edges: int
    lines: int
    isolated: list[str]  # 0개여야 한다(graph.isolated_stations)
    lines_without_wait: list[str]  # 배차간격이 없어 기본 대기를 쓰는 노선
    coord_mismatches: list[tuple[str, str, float]]  # (노선, 역명, 차이 m)
    coord_unmatched: list[tuple[str, str]]  # 15099316 행 중 역사마스터에 없는 것
    interval_unmatched: list[tuple[str, str]]  # 15057802 행 중 역사마스터에 없는 것(간선 누락)
    unknown_timetable_stations: list[str]  # 시간표 역 코드 중 역사마스터에 없는 것
    outside_seoul: list[str]  # 서울 경계 상자 밖 역(경기 구간은 정상일 수 있다)
    # 시간표 행이 하나도 없는 역(역간 소요시간 구간 역 포함). 열차가 건너뛴 것처럼 보이거나
    # 그 노선 시간표가 통째로 빠졌다.
    stations_without_timetable: list[str]
    # 묶은 환승역 쌍 (역, 역, 규칙 same_name·alias·proximity, 거리 m)
    merges: list[tuple[str, str, str, float]]
    # 300m 안 다른 노선인데 묶이지 않은 쌍 (역, 역, 거리 m). 별칭 후보를 사람이 확인한다.
    near_unmerged: list[tuple[str, str, float]]
    # 간선이 하나도 없는 노선(역간 소요시간·시간표 없음) → 그 노선 역 (코드, 이름)
    uncovered_lines: dict[str, list[tuple[str, str]]]
    # 역간 소요시간 구간 중 좌표 직선거리가 적힌 km보다 훨씬 길거나(행 순서 가정이 깨졌을 수 있다)
    # 속도가 INTERVAL_SPEED_KMH 밖인 것(단위를 잘못 읽었을 수 있다).
    # (노선, 역, 역, km, 직선 km, km/h)
    interval_suspect: list[tuple[str, str, str, float, float, float]]
    # 버린 시간표 구간 (노선, 역, 역): 같은 노선 측정 경로를 다시 덮는 건너뛴 쌍
    timetable_skipped: list[tuple[str, str, str]]
    # 측정 경로보다 훨씬 짧아(SKIP_PAIR_PATH_RATIO 미만) 간선으로 채운 시간표 구간
    # (측정 자료에 빠진 구간, 순환선 닫는 구간 등). 실패는 아니지만 CLI가 stderr에 찍는다.
    timetable_filled: list[tuple[str, str, str]]
    # 시간표 간선 중 직선거리 속도가 노선별 상한(params.TIMETABLE_MAX_KMH)을 넘는 것
    # (노선, 역, 역, 직선 km, km/h)
    timetable_suspect: list[tuple[str, str, str, float, float]]
    # params.ONEWAY_SEGMENTS로 단방향으로 만든 구간 (노선, 출발역, 도착역)
    oneway_segments: list[tuple[str, str, str]]
    # 양방향으로 다니는 노선인데 시간표에 한 방향만 나온 구간 (노선, 역, 역). 허용 목록에 없으니
    # 양방향으로 두고 공백으로 알린다(방향 페이지 누락일 수 있다).
    oneway_inferred: list[tuple[str, str, str]]
    # 같은 환승역으로 묶여 버린 같은 노선 구간 (노선, 역, 역)
    self_edges: list[tuple[str, str, str]]
    # 열차 간선이 하나도 없거나 가장 큰 연결 성분 밖인 승강장 "환승역 id:노선"
    disconnected_platforms: list[str]
    # 프런트 노선 id가 아닌 노선(기본 색으로 그려진다). 표기를 sources.LINE_ALIASES에 더한다.
    unmapped_lines: list[str]
    # 그래프를 쓰지 않을 이유(최소 개수 미달, 고립 역, 맞지 않는 역간 소요시간 행). 비어야 ok.
    failures: list[str]
    # 공백·이상 범주 → 설명. 비어야 ok이고, CLI는 ALLOWABLE_GAPS 범주만 --allow-gaps로 넘긴다.
    gaps: dict[str, str]

    @property
    def ok(self) -> bool:
        return not self.failures and not self.gaps


def _meters(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> float:
    return haversine_km(a_lat, a_lng, b_lat, b_lng) * 1000


def _canonical(name: str) -> str:
    return TRANSFER_ALIASES.get(name, name)


def _merge_rule(a: MasterRow, b: MasterRow, meters: float) -> str | None:
    na, nb = normalize_name(a.name), normalize_name(b.name)
    if na == nb:
        return "same_name" if meters <= COMPLEX_RADIUS_M else None
    if _canonical(na) == _canonical(nb) and meters <= ALIAS_MAX_M:
        return "alias"
    if a.line != b.line and meters <= PROXIMITY_M:
        return "proximity"
    return None


def _scan_pairs(
    rows: list[MasterRow],
) -> tuple[list[tuple[str, str, str, float]], list[tuple[str, str, float]]]:
    """모든 역 쌍을 한 번 훑어 (묶을 쌍, 300m 안 다른 노선인데 규칙에 안 걸린 쌍)을 낸다."""
    merges, near = [], []
    for i, a in enumerate(rows):
        for b in rows[i + 1 :]:
            meters = _meters(a.lat, a.lng, b.lat, b.lng)
            rule = _merge_rule(a, b, meters)
            if rule:
                merges.append((a.code, b.code, rule, round(meters, 1)))
            elif a.line != b.line and meters <= COMPLEX_RADIUS_M:
                near.append((a.code, b.code, round(meters, 1)))
    return merges, near


def complex_merges(rows: list[MasterRow]) -> list[tuple[str, str, str, float]]:
    return _scan_pairs(rows)[0]


def _union(rows: list[MasterRow], merges: list[tuple[str, str, str, float]]) -> dict[str, str]:
    parent = {r.code: r.code for r in rows}

    def find(code: str) -> str:
        while parent[code] != code:
            parent[code] = parent[parent[code]]
            code = parent[code]
        return code

    for a, b, _, _ in merges:
        ra, rb = find(a), find(b)
        parent[max(ra, rb)] = min(ra, rb)
    return {code: find(code) for code in parent}


def group_complexes(rows: list[MasterRow]) -> dict[str, str]:
    """역 코드 → 환승역 id(묶음에서 가장 작은 코드)."""
    return _union(rows, complex_merges(rows))


def _usable(stop: StopTime) -> bool:
    return stop.weekday and not stop.express


def _in_morning(minute: float) -> bool:
    return MORNING[0] <= minute < MORNING[1]


def timetable_minutes(stops: list[StopTime], line_of: Mapping[str, str]) -> dict[Directed, float]:
    """평일 출근 시간대 일반열차의 연속 정차 시각 차이 → 방향별 인접 역 구간 중앙값(분)."""
    trips: dict[tuple[str, str, str], list[StopTime]] = defaultdict(list)
    for s in stops:
        if _usable(s):
            trips[(s.line, s.inout, s.train)].append(s)
    samples: dict[Directed, list[float]] = defaultdict(list)
    for trip in trips.values():
        trip.sort(key=lambda s: s.minute)
        for a, b in pairwise(trip):
            line = line_of.get(a.station)
            # 노선이 바뀌는 직결 운행 구간과 시각이 거꾸로인 행은 쓰지 않는다.
            if line is None or line != line_of.get(b.station) or b.minute <= a.minute:
                continue
            if _in_morning(a.minute):
                samples[(line, a.station, b.station)].append(b.minute - a.minute)
    return {seg: statistics.median(v) for seg, v in samples.items()}


def _undirected(
    directed: Mapping[Directed, float],
) -> tuple[dict[Segment, float], dict[Segment, tuple[str, str]]]:
    """방향별 분 → (구간별 분, 한 방향만 나온 구간 → (출발, 도착)).

    양방향이면 두 방향 중앙값의 평균을 쓴다. 한 방향만 나온 구간은 그 노선이 다른 구간에서
    양방향으로 다닐 때만 모은다(시간표를 한 방향만 받은 노선은 모으지 않는다). 간선 방향은 정하지
    않는다(ONEWAY_SEGMENTS만 단방향).
    """
    two_way_lines = {line for line, a, b in directed if (line, b, a) in directed}
    minutes: dict[Segment, float] = {}
    one_direction: dict[Segment, tuple[str, str]] = {}
    for (line, a, b), value in directed.items():
        lo, hi = sorted((a, b))
        back = directed.get((line, b, a))
        minutes[(line, lo, hi)] = value if back is None else statistics.fmean((value, back))
        if back is None and line in two_way_lines:
            one_direction[(line, lo, hi)] = (a, b)
    return minutes, one_direction


def _exclude_timetable_segments(
    timetable: dict[Segment, float],
    one_direction: dict[Segment, tuple[str, str]],
    by_code: Mapping[str, MasterRow],
) -> None:
    """알려진 지름길 간선을 제거하고 적용 대상의 누락을 알린다."""
    for segment in sorted(EXCLUDED_TIMETABLE_SEGMENTS):
        line, a, b = segment

        if segment in timetable:
            timetable.pop(segment)
        elif (
            a in by_code
            and b in by_code
            and normalize_line(by_code[a].line) == normalize_line(line)
            and normalize_line(by_code[b].line) == normalize_line(line)
        ):
            warnings.warn(
                f"제외 대상 시간표 간선 없음: {segment}",
                RuntimeWarning,
                stacklevel=2,
            )

        one_direction.pop(segment, None)


def _allowlisted_oneway(
    segments: Iterable[Segment], by_code: Mapping[str, MasterRow]
) -> dict[Segment, tuple[str, str]]:
    """params.ONEWAY_SEGMENTS에 있는 구간 → (출발, 도착). 역은 정규화 역명으로 맞춘다."""
    allowed = {(line, a, b) for line, order in ONEWAY_SEGMENTS.items() for a, b in pairwise(order)}
    out = {}
    for line, a, b in segments:
        key = normalize_line(line)
        na, nb = normalize_name(by_code[a].name), normalize_name(by_code[b].name)
        if (key, na, nb) in allowed:
            out[(line, a, b)] = (a, b)
        elif (key, nb, na) in allowed:
            out[(line, a, b)] = (b, a)
    return out


def line_headways(
    stops: list[StopTime],
    line_of: Mapping[str, str],
) -> dict[str, float]:
    """역·방향별 평일 출근시간대 배차간격의 중앙값."""

    departures = defaultdict(list)

    for s in stops:
        if not _usable(s) or not _in_morning(s.minute) or s.station not in line_of:
            continue

        source = "national" if s.train.startswith("national:") else "seoul"

        key = (
            line_of[s.station],
            s.station,
            s.inout,
            source,
        )

        departures[key].append(s.minute)

    station_gaps = defaultdict(list)

    for (line, station, _direction, source), times in departures.items():
        gaps = [b - a for a, b in pairwise(sorted(set(times))) if b > a]

        if gaps:
            station_gaps[(line, station, source)].append(statistics.median(gaps))

    per_line = defaultdict(list)

    stations = {(line, station) for line, station, _ in station_gaps}

    for line, station in sorted(stations):
        seoul = station_gaps.get((line, station, "seoul"))

        national = station_gaps.get((line, station, "national"))

        selected = seoul or national

        if selected:
            per_line[line].extend(selected)

    return {line: statistics.median(values) for line, values in per_line.items()}


INTERVAL_BRANCH_PREDECESSORS = {
    ("2", "용답"): "성수",
    ("2", "도림천"): "신도림",
    ("5", "둔촌동"): "강동",
}


def interval_edges(
    rows: list[IntervalRow],
    code_of: Mapping[tuple[str, str], str],
) -> tuple[
    dict[Segment, tuple[float, float]],
    list[tuple[str, str]],
]:
    """역간 소요시간 행에서 구간별 소요시간과 거리를 생성한다."""
    edges: dict[Segment, tuple[float, float]] = {}
    unmatched: list[tuple[str, str]] = []
    prev: tuple[str, str] | None = None

    for r in rows:
        name = normalize_name(r.name)
        code = code_of.get((r.line, name))

        if code is None:
            unmatched.append((r.line, r.name))
            prev = None
            continue

        if r.minutes is None or r.km is None or (r.minutes, r.km) == (0, 0):
            prev = (r.line, code)
            continue

        branch_start = INTERVAL_BRANCH_PREDECESSORS.get((r.line, name))

        if branch_start is not None:
            previous_code = code_of.get((r.line, normalize_name(branch_start)))

            if previous_code is None:
                unmatched.append((r.line, branch_start))
                prev = None
                continue

            prev = (r.line, previous_code)

        if prev is not None and prev[0] == r.line:
            lo, hi = sorted((prev[1], code))
            edges[(r.line, lo, hi)] = (r.minutes, r.km)

        prev = (r.line, code)

    return edges, unmatched


def cross_check_coords(
    master: list[MasterRow], coords: list[CoordRow], tolerance_m: float = COORD_TOLERANCE_M
) -> tuple[list[tuple[str, str, float]], list[tuple[str, str]]]:
    by_key = {(r.line, normalize_name(r.name)): r for r in master}
    mismatches, unmatched = [], []
    for c in coords:
        m = by_key.get((c.line, normalize_name(c.name)))
        if m is None:
            unmatched.append((c.line, c.name))
            continue
        meters = _meters(m.lat, m.lng, c.lat, c.lng)
        if meters > tolerance_m:
            mismatches.append((c.line, c.name, round(meters, 1)))
    return mismatches, unmatched


def _index(master: list[MasterRow]) -> tuple[dict[str, MasterRow], dict[tuple[str, str], str]]:
    by_code: dict[str, MasterRow] = {}
    code_of: dict[tuple[str, str], str] = {}
    for r in master:
        key = (r.line, normalize_name(r.name))
        if r.code in by_code:
            raise ValueError(f"역사마스터 역 코드 중복: {r.code} {r.line} {r.name}")
        by_code[r.code] = r
        # 같은 역이 두 법정 노선(예: 경의선·중앙선)에 있으면 같은 노선 id로 모인다.
        # 첫 코드로 대조하고, 나머지는 같은 이름 규칙으로 같은 환승역에 묶인다.
        code_of.setdefault(key, r.code)
    return by_code, code_of


def _in_seoul(lat: float, lng: float) -> bool:
    lat0, lat1, lng0, lng1 = SEOUL_BBOX
    return lat0 <= lat <= lat1 and lng0 <= lng <= lng1


def _edge_list(
    segments: Mapping[Segment, tuple[float, float | None]],
    by_code: Mapping[str, MasterRow],
    complex_of: Mapping[str, str],
    oneway: Mapping[Segment, tuple[str, str]],
) -> tuple[list[dict[str, Any]], dict[str, list[tuple[Any, ...]]]]:
    """→ (간선, {"interval_suspect", "timetable_suspect", "self_edges"} 보고 목록)."""
    edges: list[dict[str, Any]] = []
    suspect, timetable_suspect, self_edges = [], [], []
    lo_kmh, hi_kmh = INTERVAL_SPEED_KMH
    for (line, a, b), (minutes, km) in sorted(segments.items()):
        straight = haversine_km(by_code[a].lat, by_code[a].lng, by_code[b].lat, by_code[b].lng)
        if km is None:  # 시간표 구간: 좌표 직선거리 근사
            km = straight
            # 직선 km는 선로보다 짧아 느린 쪽으로는 판단할 수 없다. 상한만 본다(순간이동 방지).
            kmh = straight / minutes * 60 if minutes > 0 else math.inf
            if kmh > TIMETABLE_MAX_KMH.get(normalize_line(line), TIMETABLE_DEFAULT_MAX_KMH):
                timetable_suspect.append((line, a, b, round(straight, 3), round(kmh, 3)))
        else:
            kmh = km / minutes * 60 if minutes > 0 else math.inf
            too_long = straight > km * INTERVAL_SUSPECT_FACTOR + INTERVAL_SUSPECT_SLACK_KM
            if too_long or not lo_kmh <= kmh <= hi_kmh:
                suspect.append((line, a, b, km, round(straight, 3), round(kmh, 3)))
        first, second = oneway.get((line, a, b), (a, b))
        src, dst = complex_of[first], complex_of[second]
        if src == dst:
            self_edges.append((line, a, b))
            continue
        edge = {"from": src, "to": dst, "line": line, "minutes": minutes, "km": km}
        if (line, a, b) in oneway:
            edge["oneway"] = True
        edges.append(edge)
    report = {
        "interval_suspect": suspect,
        "timetable_suspect": timetable_suspect,
        "self_edges": self_edges,
    }
    return edges, report


def _station_list(
    master: list[MasterRow], by_code: Mapping[str, MasterRow], complex_of: Mapping[str, str]
) -> list[dict[str, Any]]:
    members: dict[str, list[MasterRow]] = defaultdict(list)
    for r in master:
        members[complex_of[r.code]].append(r)
    return [
        {
            "id": cid,
            "name": by_code[cid].name,
            "lat": statistics.fmean(r.lat for r in rows),
            "lng": statistics.fmean(r.lng for r in rows),
            "lines": sorted({r.line for r in rows}),
        }
        for cid, rows in sorted(members.items())
    ]


def _failures(
    graph_dict: Mapping[str, Any],
    isolated: list[str],
    interval_unmatched: list[tuple[str, str]],
    minimums: Minimums,
) -> list[str]:
    counts = {
        "역 수": (len(graph_dict["stations"]), minimums.stations),
        "노선 수": (len(graph_dict["lines"]), minimums.lines),
        "간선 수": (len(graph_dict["edges"]), minimums.edges),
    }
    failures = [f"{what}: {n} < 최소 {least}" for what, (n, least) in counts.items() if n < least]
    if isolated:
        failures.append(f"고립 역 {len(isolated)}개")
    if interval_unmatched:  # 행 순서로 간선을 이으므로 하나만 빠져도 구간이 끊긴다
        failures.append(f"역사마스터와 맞지 않는 역간 소요시간 행: {interval_unmatched}")
    return failures


GAP_LABELS = {
    "uncovered_lines": "간선이 없는 노선",
    "stations_without_timetable": "시간표 행이 없는 역",
    "unknown_timetable_stations": "역사마스터에 없는 시간표 역",
    "lines_without_wait": "배차(대기)가 없는 노선",
    "disconnected_platforms": "열차 간선이 없거나 끊긴 승강장",
    "oneway_inferred": "시간표에 한 방향만 나오는 구간(양방향으로 둠)",
    "interval_suspect": "의심스러운 역간 소요시간 구간",
    "timetable_suspect": "속도가 상한을 넘는 시간표 구간",
}


def _gaps(fields: Mapping[str, Any]) -> dict[str, str]:
    out = {}
    for key, label in GAP_LABELS.items():
        items = sorted(fields[key]) if key == "uncovered_lines" else fields[key]
        if items:
            out[key] = f"{label}: {len(items)}개 {items[:10]}"
    return out


def _measured_path_minutes(
    measured: Mapping[Segment, tuple[float, float]], line: str, a: str, b: str
) -> float:
    """같은 노선 역간 소요시간 구간만 따라 a → b 최단 분(다익스트라). 이어지지 않으면 inf."""
    adj: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for (seg_line, x, y), (minutes, _) in measured.items():
        if seg_line == line:
            adj[x].append((y, minutes))
            adj[y].append((x, minutes))
    best = {a: 0.0}
    heap = [(0.0, a)]
    while heap:
        d, u = heapq.heappop(heap)
        if u == b:
            return d
        if d > best[u]:
            continue
        for v, w in adj[u]:
            if d + w < best.get(v, math.inf):
                best[v] = d + w
                heapq.heappush(heap, (d + w, v))
    return math.inf


def disconnected_platforms(graph: Graph) -> list[str]:
    """승강장(환승역, 노선) 중 열차 간선이 없거나 가장 큰 연결 성분 밖인 것.

    역 단위 고립 검사는 환승역에 붙은 빈 노선(시간표 없음)을 못 잡는다. 승강장 단위로 본다.
    """
    neighbors: list[set[int]] = [set() for _ in graph.nodes]
    rides = [False] * len(graph.nodes)
    for v, incoming in enumerate(graph.reverse_adj):
        for u, _, transfers in incoming:
            neighbors[u].add(v)
            neighbors[v].add(u)
            if transfers == 0:
                rides[u] = rides[v] = True
    seen: set[int] = set()
    main: set[int] = set()
    for start in range(len(graph.nodes)):
        if start in seen:
            continue
        component, stack = {start}, [start]
        while stack:
            for nxt in neighbors[stack.pop()] - component:
                component.add(nxt)
                stack.append(nxt)
        seen |= component
        if len(component) > len(main):
            main = component
    return sorted(
        f"{sid}:{line}"
        for i, (sid, line) in enumerate(graph.nodes)
        if not rides[i] or i not in main
    )


def supplement_master(
    master: list[MasterRow],
    coords: list[CoordRow],
) -> list[MasterRow]:
    """공식 좌표 자료로 확인된 역사마스터 누락 역을 보완한다."""
    result = list(master)

    existing = {(r.line, normalize_name(r.name)) for r in master}
    codes = {r.code for r in master}

    # 좌표 CSV의 공식 외부역코드 200을 내부 코드 0200으로 정규화한다.
    supplements = {
        ("2", "까치산"): "0200",
    }

    for coord in coords:
        key = (coord.line, normalize_name(coord.name))

        if key not in supplements or key in existing:
            continue

        code = supplements[key]

        if code in codes:
            raise ValueError(f"보완 역사 코드 충돌: {code}")

        result.append(
            MasterRow(
                code=code,
                name=coord.name,
                line=coord.line,
                lat=coord.lat,
                lng=coord.lng,
            )
        )

        existing.add(key)
        codes.add(code)

    return result


DEFAULT_MINIMUMS = Minimums()


def build_graph(
    master: list[MasterRow],
    coords: list[CoordRow],
    intervals: list[IntervalRow],
    stops: list[StopTime],
    minimums: Minimums = DEFAULT_MINIMUMS,
) -> tuple[dict[str, Any], BuildReport]:
    master = supplement_master(master, coords)

    by_code, code_of = _index(master)
    line_of = {code: r.line for code, r in by_code.items()}

    merges, near = _scan_pairs(master)
    complex_of = _union(master, merges)

    measured, interval_unmatched = interval_edges(intervals, code_of)
    timetable, one_direction = _undirected(timetable_minutes(stops, line_of))
    _exclude_timetable_segments(timetable, one_direction, by_code)
    # 측정 자료에 없는 시간표 쌍을 같은 노선 측정 구간의 최단 경로와 비교한다. 시간이 그 경로의
    # SKIP_PAIR_PATH_RATIO 이상이면 같은 길을 다시 덮는 건너뛴 쌍(중간 역 시간표 누락·급행)이라
    # 버리고, 더 짧으면 측정 자료에 빠진 구간(순환선의 닫는 구간 등)이라 간선으로 남긴다.
    # 틀린 짧은 값(순간이동)은 _edge_list의 속도 상한이 잡는다. 측정 경로가 없으면 그냥 시간표
    # 간선이다. 측정 구간 자체는 아래에서 덮는다.
    skipped, filled = [], []
    for seg, minutes in sorted(timetable.items()):
        if seg in measured:
            continue
        path = _measured_path_minutes(measured, *seg)
        if path == math.inf:
            continue
        (filled if minutes < SKIP_PAIR_PATH_RATIO * path else skipped).append(seg)
    segments: dict[Segment, tuple[float, float | None]] = {
        seg: (minutes, None) for seg, minutes in timetable.items() if seg not in skipped
    }
    segments.update(measured)
    oneway = _allowlisted_oneway(segments, by_code)
    edges, edge_report = _edge_list(segments, by_code, complex_of, oneway)
    stations = _station_list(master, by_code, complex_of)
    headways = line_headways(stops, line_of)
    line_ids = sorted(set(line_of.values()))
    lines = [
        {"id": lid, "name": lid, **({"headway_min": headways[lid]} if lid in headways else {})}
        for lid in line_ids
    ]
    graph_dict = {"version": GRAPH_VERSION, "lines": lines, "stations": stations, "edges": edges}
    graph = parse_graph(graph_dict)  # 0분 간선 같은 형식 오류도 여기서 멈춘다
    isolated = isolated_stations(graph)

    mismatches, coord_unmatched = cross_check_coords(master, coords)
    fields: dict[str, Any] = dict(
        stations=len(stations),
        edges=len(edges),
        lines=len(lines),
        isolated=isolated,
        lines_without_wait=[lid for lid in line_ids if lid not in headways],
        coord_mismatches=mismatches,
        coord_unmatched=coord_unmatched,
        interval_unmatched=interval_unmatched,
        unknown_timetable_stations=sorted({s.station for s in stops} - by_code.keys()),
        outside_seoul=[s["id"] for s in stations if not _in_seoul(s["lat"], s["lng"])],
        stations_without_timetable=sorted(by_code.keys() - {s.station for s in stops}),
        **edge_report,
        timetable_skipped=skipped,
        timetable_filled=filled,
        oneway_segments=sorted((seg[0], *oneway[seg]) for seg in oneway),
        oneway_inferred=sorted(
            seg for seg in one_direction if seg in segments and seg not in oneway
        ),
        disconnected_platforms=disconnected_platforms(graph),
        merges=merges,
        near_unmerged=[(a, b, m) for a, b, m in near if complex_of[a] != complex_of[b]],
        uncovered_lines=_uncovered_lines(master, {line for line, _, _ in segments}),
        unmapped_lines=[lid for lid in line_ids if lid not in FRONTEND_LINE_IDS],
        failures=_failures(graph_dict, isolated, interval_unmatched, minimums),
    )
    return graph_dict, BuildReport(**fields, gaps=_gaps(fields))


def _uncovered_lines(
    master: list[MasterRow], covered_lines: set[str]
) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for r in master:
        if r.line not in covered_lines:
            out[r.line].append((r.code, r.name))
    return dict(sorted(out.items()))


def load_sources(folders: Iterable[Path]) -> dict[str, list[Any]]:
    rows: dict[str, list[Any]] = {source: [] for source in SOURCES}
    seen = set()
    for folder in folders:
        manifest, files = read_snapshot(folder)
        source = manifest["source"]
        if source not in SOURCES:
            raise ValueError(f"그래프에 쓰지 않는 출처: {source} ({folder})")
        seen.add(source)
        for data in files.values():
            rows[source].extend(SOURCES[source](data))
    missing = sorted(set(SOURCES) - seen)
    if missing:
        raise ValueError(f"스냅샷이 없는 출처: {missing}")
    return rows


def rep_points(conn: psycopg.Connection) -> dict[str, tuple[float, float]]:
    rows = conn.execute(
        "SELECT adm_cd10, ST_Y(rep_point), ST_X(rep_point) FROM adm_dong ORDER BY adm_cd10"
    ).fetchall()
    if not rows:
        raise ValueError("adm_dong이 비어 있다(S1a 적재 먼저)")
    return {code: (lat, lng) for code, lat, lng in rows}


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_dong_walk(
    path: Path, points: Mapping[str, tuple[float, float]], graph: Graph, graph_sha256: str
) -> None:
    """대표점별 가까운 역 k개와 도보 분. 만든 그래프의 sha256과 대표점을 함께 남긴다."""
    walks = dong_station_walk(points, graph.stations.values())
    payload = {
        "version": DONG_WALK_VERSION,
        "graph_sha256": graph_sha256,
        "k": NEAREST_K,
        "dongs": {
            code: {
                "lat": w.lat,
                "lng": w.lng,
                "nearest_km": w.nearest_km,
                "stations": [list(s) for s in w.stations],
            }
            for code, w in walks.items()
        },
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _rep_point_changes(
    stored: Mapping[str, DongWalk], current: Mapping[str, tuple[float, float]]
) -> list[str]:
    moved = sorted(
        code
        for code in stored.keys() & current.keys()
        if abs(stored[code].lat - current[code][0]) > REP_POINT_TOLERANCE_DEG
        or abs(stored[code].lng - current[code][1]) > REP_POINT_TOLERANCE_DEG
    )
    changes = {
        "옮김": moved,
        "새 동": sorted(current.keys() - stored.keys()),
        "없어진 동": sorted(stored.keys() - current.keys()),
    }
    return [f"{what} {codes[:5]}" for what, codes in changes.items() if codes]


def load_dong_walk(
    path: Path, *, graph_sha256: str, rep_points: Mapping[str, tuple[float, float]]
) -> dict[str, DongWalk]:
    """graph_sha256 = 지금 그래프 파일의 file_sha256, rep_points = 지금 adm_dong 대표점.

    만들 때와 하나라도 다르면 StaleDongWalkError다. 예전 도보 분을 조용히 쓰지 않는다.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != DONG_WALK_VERSION:
        raise ValueError(f"dong_station_walk 버전 {data.get('version')!r}을 모른다")
    built_for = data.get("graph_sha256")
    if built_for != graph_sha256:
        raise StaleDongWalkError(
            f"{path.name}: 다른 그래프(sha256 {built_for!r})로 만들었다"
            f"(지금 {graph_sha256!r}). {REBUILD_HINT}"
        )
    try:
        walks = {
            code: DongWalk(
                float(d["lat"]),
                float(d["lng"]),
                tuple((str(sid), float(minutes)) for sid, minutes in d["stations"]),
                float(d["nearest_km"]),
            )
            for code, d in data["dongs"].items()
        }
    except (KeyError, TypeError) as e:
        raise ValueError(f"{path.name} 형식 오류: {e!r}") from e
    changes = _rep_point_changes(walks, rep_points)
    if changes:
        raise StaleDongWalkError(
            f"{path.name}: 대표점이 만들 때와 다르다({'; '.join(changes)}). {REBUILD_HINT}"
        )
    return walks


def _allowed_gaps(text: str) -> frozenset[str]:
    names = [n.strip() for n in text.split(",") if n.strip()]
    bad = [n for n in names if n not in ALLOWABLE_GAPS]
    if not names or bad:
        raise argparse.ArgumentTypeError(
            f"넘길 수 없는 범주 {bad or text!r}. 쓸 수 있는 것: {', '.join(ALLOWABLE_GAPS)}"
        )
    return frozenset(names)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sari.commute.build")
    parser.add_argument("snapshots", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--dong-walk", action="store_true")
    parser.add_argument(
        "--national-timetable",
        type=Path,
        default=None,
        help="manifest가 있는 전국 철도 운행정보 스냅샷의 XLSX 경로",
    )
    parser.add_argument("--min-stations", type=int, default=DEFAULT_MINIMUMS.stations)
    parser.add_argument("--min-lines", type=int, default=DEFAULT_MINIMUMS.lines)
    parser.add_argument("--min-edges", type=int, default=DEFAULT_MINIMUMS.edges)
    parser.add_argument(
        "--allow-gaps",
        type=_allowed_gaps,
        default=frozenset(),
        metavar="범주,범주",
        help=f"알고 넘길 gaps 범주(쉼표로): {', '.join(ALLOWABLE_GAPS)}",
    )
    args = parser.parse_args(argv)

    rows = load_sources(args.snapshots)

    master = supplement_master(
        rows["seoul-station-master"],
        rows["seoul-metro-coords"],
    )

    if args.national_timetable is not None:
        master = supplement_service_master(master)

    # 실제 서비스 그래프는 프런트엔드 지원 노선으로 제한한다.

    excluded = [r for r in master if r.line not in FRONTEND_LINE_IDS]
    supported = [r for r in master if r.line in FRONTEND_LINE_IDS]

    supported_codes = {r.code for r in supported}

    rows["seoul-station-master"] = supported
    rows["seoul-timetable"] = [r for r in rows["seoul-timetable"] if r.station in supported_codes]

    if args.national_timetable is not None:
        national_rows, national_counts = read_national_snapshot(args.national_timetable)

        national_stops = to_stop_times(
            national_rows,
            supported,
        )

        original_count = len(rows["seoul-timetable"])

        rows["seoul-timetable"] = merge_stop_times(
            rows["seoul-timetable"],
            national_stops,
            supported,
        )

        print(
            "신규 시간표 노선별 정차 기록:",
            national_counts,
            file=sys.stderr,
        )

        print(
            "기존 시간표 정차 기록:",
            original_count,
            file=sys.stderr,
        )

        print(
            "신규 시간표 정차 기록:",
            len(national_stops),
            file=sys.stderr,
        )

        print(
            "통합 시간표 정차 기록:",
            len(rows["seoul-timetable"]),
            file=sys.stderr,
        )

    if args.national_timetable is not None:
        morning_excluded = [r for r in supported if r.code in MORNING_EXCLUDED_STATIONS]

        supported = [r for r in supported if r.code not in MORNING_EXCLUDED_STATIONS]

        rows["seoul-station-master"] = supported

        rows["seoul-timetable"] = [
            r for r in rows["seoul-timetable"] if r.station not in MORNING_EXCLUDED_STATIONS
        ]

        print(
            "출근시간대 미운행 제외 역사:",
            [(r.code, r.name) for r in morning_excluded],
            file=sys.stderr,
        )

    if args.national_timetable is not None:
        before = len(supported)

        supported, merged_stops = consolidate_duplicate_stations(
            supported,
            rows["seoul-timetable"],
        )

        rows["seoul-station-master"] = supported
        rows["seoul-timetable"] = merged_stops

        print(
            "중복 역사 통합:",
            before - len(supported),
            file=sys.stderr,
        )

    print("그래프 대상 역사:", len(supported), file=sys.stderr)
    print("제외 역사:", len(excluded), file=sys.stderr)
    print(
        "제외 노선:",
        sorted({r.line for r in excluded}),
        file=sys.stderr,
    )
    graph_dict, report = build_graph(
        rows["seoul-station-master"],
        rows["seoul-metro-coords"],
        rows["seoul-metro-intervals"],
        rows["seoul-timetable"],
        Minimums(args.min_stations, args.min_lines, args.min_edges),
    )
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    if report.timetable_filled:
        print(
            f"참고 timetable_filled(채운 시간표 구간): {report.timetable_filled}", file=sys.stderr
        )
    blocked = {k: v for k, v in report.gaps.items() if k not in args.allow_gaps}
    if report.failures or blocked:
        return 1
    if report.gaps:
        allowed = "\n".join(f"- {k}: {v}" for k, v in report.gaps.items())
        print(f"--allow-gaps로 허용한 공백:\n{allowed}", file=sys.stderr)
    text = json.dumps(graph_dict, ensure_ascii=False, separators=(",", ":"))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(text.encode("utf-8"))  # 읽는 쪽이 같은 바이트로 file_sha256을 낸다
    if args.dong_walk:
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            points = rep_points(conn)
        graph = parse_graph(graph_dict)
        write_dong_walk(args.out.parent / DONG_WALK_FILE, points, graph, file_sha256(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
