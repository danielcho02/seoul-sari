"""원본 스냅샷 → 지하철 그래프 JSON v1(graph.py 형식)과 검증 보고(S2b).

uv run python -m sari.commute.build <스냅샷 폴더...> --out data/derived/commute_graph_v1.json
    [--dong-walk]   # DATABASE_URL의 adm_dong 대표점으로 dong_station_walk_v1.json도 만든다
    [--min-stations N --min-lines N --min-edges N]   # 최소 개수(기본값은 Minimums)

보고의 failures가 비어 있지 않으면(최소 개수 미달, 고립 역, 역사마스터와 맞지 않는 역간 소요시간
행) 종료 코드 1이고 파일을 쓰지 않는다. API는 load_dong_walk에 지금 그래프 파일의 file_sha256과
adm_dong 대표점을 넘긴다. 어느 쪽이든 만들 때와 다르면 StaleDongWalkError다.

- 역: 역사마스터(전 노선)가 기준이다. 환승역 하나로 묶는 규칙은 셋이다. 같은 역명(괄호·"역"
  제거)이고 300m 안, 이름이 다른 알려진 환승역(TRANSFER_ALIASES)이고 1km 안, 다른 노선이고
  100m 안. 묶은 쌍과 규칙은 보고에 남긴다. 환승 도보는 graph.py 기본값(params)을 쓴다.
- 간선: 1~8호선 서울교통공사 구간은 역간 소요시간(15057802)의 분·km를 쓴다. 나머지(코레일 1호선
  구간, 9호선, 신분당선 등)는 평일 07~09시 일반열차의 연속 정차 시각 차이의 중앙값이고, km는
  두 역 좌표의 직선거리 근사다. 급행은 MVP에서 뺀다.
- 대기: 노선별 평일 07~09시 역·방향별 배차간격 중앙값의 중앙값을 headway_min으로 넣는다
  (graph.py가 그 절반을 대기로 쓴다).
- 서울교통공사 역 좌표(15099316)는 역사마스터 좌표와 대조만 하고 보고한다.
"""

import argparse
import hashlib
import json
import os
import statistics
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import psycopg

from sari.commute.calc import DongWalk, dong_station_walk, haversine_km
from sari.commute.graph import GRAPH_VERSION, Graph, isolated_stations, parse_graph
from sari.commute.params import NEAREST_K
from sari.commute.sources import (
    FRONTEND_LINE_IDS,
    CoordRow,
    IntervalRow,
    MasterRow,
    StopTime,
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
COORD_TOLERANCE_M = 200  # 두 원천의 역 좌표 차이 허용치(큰 역은 출입구·역사 중심이 다르다)
MORNING = (7 * 60, 9 * 60)  # 평일 출근 시간대 [07:00, 09:00)
SEOUL_BBOX = (37.413, 37.715, 126.734, 127.270)  # 서울시 경계 상자(위도·경도 최소·최대)
DONG_WALK_VERSION = 1
REP_POINT_TOLERANCE_DEG = 1e-7  # 약 1cm. 이보다 다르면 대표점을 옮긴 것으로 본다
REBUILD_HINT = "python -m sari.commute.build <스냅샷...> --dong-walk로 그래프와 함께 다시 만든다"
DONG_WALK_FILE = "dong_station_walk_v1.json"
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = REPO_ROOT / "data" / "derived" / "commute_graph_v1.json"

SOURCES: dict[str, Callable[[bytes], list[Any]]] = {
    "seoul-station-master": parse_station_master,
    "seoul-metro-coords": parse_metro_coords,
    "seoul-metro-intervals": parse_intervals,
    "seoul-timetable": parse_timetable,
}

Segment = tuple[str, str, str]  # (노선, 역 코드 작은 쪽, 큰 쪽)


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
    # 역간 소요시간도 시간표도 없는 역. 시간표가 빠진 역은 열차가 건너뛴 것처럼 보인다.
    stations_without_timetable: list[str]
    # 묶은 환승역 쌍 (역, 역, 규칙 same_name·alias·proximity, 거리 m)
    merges: list[tuple[str, str, str, float]]
    # 300m 안 다른 노선인데 묶이지 않은 쌍 (역, 역, 거리 m). 별칭 후보를 사람이 확인한다.
    near_unmerged: list[tuple[str, str, float]]
    # 간선이 하나도 없는 노선(역간 소요시간·시간표 없음) → 그 노선 역 (코드, 이름)
    uncovered_lines: dict[str, list[tuple[str, str]]]
    # 역간 소요시간 구간 중 좌표 직선거리가 적힌 km보다 훨씬 긴 것(행 순서 가정이 깨졌을 수 있다)
    interval_suspect: list[tuple[str, str, str, float, float]]  # (노선, 역, 역, km, 직선 km)
    # 프런트 노선 id가 아닌 노선(기본 색으로 그려진다). 표기를 sources.LINE_ALIASES에 더한다.
    unmapped_lines: list[str]
    # 그래프를 쓰지 않을 이유(최소 개수 미달, 고립 역, 맞지 않는 역간 소요시간 행). 비어야 ok.
    failures: list[str]

    @property
    def ok(self) -> bool:
        return not self.failures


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


def timetable_minutes(stops: list[StopTime], line_of: Mapping[str, str]) -> dict[Segment, float]:
    """평일 출근 시간대 일반열차의 연속 정차 시각 차이 → 인접 역 구간별 중앙값(분)."""
    trips: dict[tuple[str, str, str], list[StopTime]] = defaultdict(list)
    for s in stops:
        if _usable(s):
            trips[(s.line, s.inout, s.train)].append(s)
    samples: dict[Segment, list[float]] = defaultdict(list)
    for trip in trips.values():
        trip.sort(key=lambda s: s.minute)
        for a, b in pairwise(trip):
            line = line_of.get(a.station)
            # 노선이 바뀌는 직결 운행 구간과 시각이 거꾸로인 행은 쓰지 않는다.
            if line is None or line != line_of.get(b.station) or b.minute <= a.minute:
                continue
            if _in_morning(a.minute):
                lo, hi = sorted((a.station, b.station))
                samples[(line, lo, hi)].append(b.minute - a.minute)
    return {seg: statistics.median(v) for seg, v in samples.items()}


def line_headways(stops: list[StopTime], line_of: Mapping[str, str]) -> dict[str, float]:
    """노선별 배차간격(분) = 역·방향별 평일 07~09시 일반열차 출발 간격 중앙값의 중앙값."""
    departures: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for s in stops:
        if _usable(s) and _in_morning(s.minute) and s.station in line_of:
            departures[(line_of[s.station], s.station, s.inout)].append(s.minute)
    per_line: dict[str, list[float]] = defaultdict(list)
    for (line, _, _), times in departures.items():
        gaps = [b - a for a, b in pairwise(sorted(times)) if b > a]
        if gaps:
            per_line[line].append(statistics.median(gaps))
    return {line: statistics.median(v) for line, v in per_line.items()}


def interval_edges(
    rows: list[IntervalRow], code_of: Mapping[tuple[str, str], str]
) -> tuple[dict[Segment, tuple[float, float]], list[tuple[str, str]]]:
    """역간 소요시간 행(노선 순서) → 구간별 (분, km). 노선이 바뀌거나 0/0·빈 칸 행이면 새 구간."""
    edges: dict[Segment, tuple[float, float]] = {}
    unmatched: list[tuple[str, str]] = []
    prev: tuple[str, str] | None = None  # (노선, 역 코드)
    for r in rows:
        code = code_of.get((r.line, normalize_name(r.name)))
        if code is None:
            unmatched.append((r.line, r.name))
            prev = None
            continue
        if r.minutes is None or r.km is None or (r.minutes, r.km) == (0, 0):
            prev = (r.line, code)  # 노선·지선의 첫 역
            continue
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
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, float, float]]]:
    edges, suspect = [], []
    for (line, a, b), (minutes, km) in sorted(segments.items()):
        src, dst = complex_of[a], complex_of[b]
        straight = haversine_km(by_code[a].lat, by_code[a].lng, by_code[b].lat, by_code[b].lng)
        if km is None:  # 시간표 구간: 좌표 직선거리 근사
            km = straight
        elif straight > km * INTERVAL_SUSPECT_FACTOR + INTERVAL_SUSPECT_SLACK_KM:
            suspect.append((line, a, b, km, round(straight, 3)))
        if src != dst:
            edges.append({"from": src, "to": dst, "line": line, "minutes": minutes, "km": km})
    return edges, suspect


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


DEFAULT_MINIMUMS = Minimums()


def build_graph(
    master: list[MasterRow],
    coords: list[CoordRow],
    intervals: list[IntervalRow],
    stops: list[StopTime],
    minimums: Minimums = DEFAULT_MINIMUMS,
) -> tuple[dict[str, Any], BuildReport]:
    by_code, code_of = _index(master)
    line_of = {code: r.line for code, r in by_code.items()}
    merges, near = _scan_pairs(master)
    complex_of = _union(master, merges)

    measured, interval_unmatched = interval_edges(intervals, code_of)
    covered = {code for _, a, b in measured for code in (a, b)}
    # 양 끝이 모두 역간 소요시간에 있는 역이면 그 자료만 쓴다(시간표의 건너뛴 쌍을 막는다).
    segments: dict[Segment, tuple[float, float | None]] = {
        seg: (minutes, None)
        for seg, minutes in timetable_minutes(stops, line_of).items()
        if not (seg[1] in covered and seg[2] in covered)
    }
    segments.update(measured)
    edges, suspect = _edge_list(segments, by_code, complex_of)
    stations = _station_list(master, by_code, complex_of)
    headways = line_headways(stops, line_of)
    line_ids = sorted(set(line_of.values()))
    lines = [
        {"id": lid, "name": lid, **({"headway_min": headways[lid]} if lid in headways else {})}
        for lid in line_ids
    ]
    graph_dict = {"version": GRAPH_VERSION, "lines": lines, "stations": stations, "edges": edges}
    isolated = isolated_stations(parse_graph(graph_dict))  # 0분 간선 같은 형식 오류도 여기서 멈춘다

    mismatches, coord_unmatched = cross_check_coords(master, coords)
    report = BuildReport(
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
        stations_without_timetable=sorted(by_code.keys() - covered - {s.station for s in stops}),
        interval_suspect=suspect,
        merges=merges,
        near_unmerged=[(a, b, m) for a, b, m in near if complex_of[a] != complex_of[b]],
        uncovered_lines=_uncovered_lines(master, {line for line, _, _ in segments}),
        unmapped_lines=[lid for lid in line_ids if lid not in FRONTEND_LINE_IDS],
        failures=_failures(graph_dict, isolated, interval_unmatched, minimums),
    )
    return graph_dict, report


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sari.commute.build")
    parser.add_argument("snapshots", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--dong-walk", action="store_true")
    parser.add_argument("--min-stations", type=int, default=DEFAULT_MINIMUMS.stations)
    parser.add_argument("--min-lines", type=int, default=DEFAULT_MINIMUMS.lines)
    parser.add_argument("--min-edges", type=int, default=DEFAULT_MINIMUMS.edges)
    args = parser.parse_args(argv)

    rows = load_sources(args.snapshots)
    graph_dict, report = build_graph(
        rows["seoul-station-master"],
        rows["seoul-metro-coords"],
        rows["seoul-metro-intervals"],
        rows["seoul-timetable"],
        Minimums(args.min_stations, args.min_lines, args.min_edges),
    )
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    if not report.ok:
        return 1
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
