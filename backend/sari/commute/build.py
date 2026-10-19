"""원본 스냅샷 → 지하철 그래프 JSON v1(graph.py 형식)과 검증 보고(S2b).

uv run python -m sari.commute.build <스냅샷 폴더...> --out data/derived/commute_graph_v1.json
    [--dong-walk]   # DATABASE_URL의 adm_dong 대표점으로 dong_station_walk_v1.json도 만든다

- 역: 역사마스터(전 노선)가 기준이다. 같은 역명(괄호·"역" 제거)이고 300m 안이면 환승역 하나로
  묶는다. 환승 도보는 graph.py 기본값(params)을 쓴다(역별 실측값이 아직 없다).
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
# 역간 소요시간 행 순서 가정 점검: 직선거리 > 적힌 km × 배수 + 여유면 보고한다.
INTERVAL_SUSPECT_FACTOR, INTERVAL_SUSPECT_SLACK_KM = 2.0, 0.3
COORD_TOLERANCE_M = 200  # 두 원천의 역 좌표 차이 허용치(큰 역은 출입구·역사 중심이 다르다)
MORNING = (7 * 60, 9 * 60)  # 평일 출근 시간대 [07:00, 09:00)
SEOUL_BBOX = (37.413, 37.715, 126.734, 127.270)  # 서울시 경계 상자(위도·경도 최소·최대)
DONG_WALK_VERSION = 1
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
    # 역간 소요시간 구간 중 좌표 직선거리가 적힌 km보다 훨씬 긴 것(행 순서 가정이 깨졌을 수 있다)
    interval_suspect: list[tuple[str, str, str, float, float]]  # (노선, 역, 역, km, 직선 km)

    @property
    def ok(self) -> bool:
        return not self.isolated


def _meters(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> float:
    return haversine_km(a_lat, a_lng, b_lat, b_lng) * 1000


def group_complexes(rows: list[MasterRow], radius_m: float = COMPLEX_RADIUS_M) -> dict[str, str]:
    """역 코드 → 환승역 id(묶음에서 가장 작은 코드). 같은 정규화 역명이고 radius_m 안이면 묶는다."""
    parent = {r.code: r.code for r in rows}

    def find(code: str) -> str:
        while parent[code] != code:
            parent[code] = parent[parent[code]]
            code = parent[code]
        return code

    by_name: dict[str, list[MasterRow]] = defaultdict(list)
    for r in rows:
        by_name[normalize_name(r.name)].append(r)
    for same in by_name.values():
        for i, a in enumerate(same):
            for b in same[i + 1 :]:
                if _meters(a.lat, a.lng, b.lat, b.lng) <= radius_m:
                    ra, rb = find(a.code), find(b.code)
                    parent[max(ra, rb)] = min(ra, rb)
    return {code: find(code) for code in parent}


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
    """역간 소요시간 행(노선 순서) → 구간별 (분, km). 노선이 바뀌거나 0/0 행이면 새 구간이다."""
    edges: dict[Segment, tuple[float, float]] = {}
    unmatched: list[tuple[str, str]] = []
    prev: tuple[str, str] | None = None  # (노선, 역 코드)
    for r in rows:
        code = code_of.get((r.line, normalize_name(r.name)))
        if code is None:
            unmatched.append((r.line, r.name))
            prev = None
            continue
        if prev is not None and prev[0] == r.line and (r.minutes, r.km) != (0, 0):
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
        if r.code in by_code or key in code_of:
            raise ValueError(f"역사마스터 중복: {r.code} {r.line} {r.name}")
        by_code[r.code] = r
        code_of[key] = r.code
    return by_code, code_of


def _in_seoul(lat: float, lng: float) -> bool:
    lat0, lat1, lng0, lng1 = SEOUL_BBOX
    return lat0 <= lat <= lat1 and lng0 <= lng <= lng1


def build_graph(
    master: list[MasterRow],
    coords: list[CoordRow],
    intervals: list[IntervalRow],
    stops: list[StopTime],
) -> tuple[dict[str, Any], BuildReport]:
    by_code, code_of = _index(master)
    line_of = {code: r.line for code, r in by_code.items()}
    complex_of = group_complexes(master)

    measured, interval_unmatched = interval_edges(intervals, code_of)
    covered = {code for _, a, b in measured for code in (a, b)}
    # 양 끝이 모두 역간 소요시간에 있는 역이면 그 자료만 쓴다(시간표의 건너뛴 쌍을 막는다).
    segments: dict[Segment, tuple[float, float | None]] = {
        seg: (minutes, None)
        for seg, minutes in timetable_minutes(stops, line_of).items()
        if not (seg[1] in covered and seg[2] in covered)
    }
    segments.update(measured)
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

    members: dict[str, list[MasterRow]] = defaultdict(list)
    for r in master:
        members[complex_of[r.code]].append(r)
    stations = [
        {
            "id": cid,
            "name": by_code[cid].name,
            "lat": statistics.fmean(r.lat for r in rows),
            "lng": statistics.fmean(r.lng for r in rows),
            "lines": sorted({r.line for r in rows}),
        }
        for cid, rows in sorted(members.items())
    ]
    headways = line_headways(stops, line_of)
    line_ids = sorted(set(line_of.values()))
    lines = [
        {"id": lid, "name": lid, **({"headway_min": headways[lid]} if lid in headways else {})}
        for lid in line_ids
    ]
    graph_dict = {"version": GRAPH_VERSION, "lines": lines, "stations": stations, "edges": edges}

    mismatches, coord_unmatched = cross_check_coords(master, coords)
    report = BuildReport(
        stations=len(stations),
        edges=len(edges),
        lines=len(lines),
        isolated=isolated_stations(parse_graph(graph_dict)),
        lines_without_wait=[lid for lid in line_ids if lid not in headways],
        coord_mismatches=mismatches,
        coord_unmatched=coord_unmatched,
        interval_unmatched=interval_unmatched,
        unknown_timetable_stations=sorted({s.station for s in stops} - by_code.keys()),
        outside_seoul=[s["id"] for s in stations if not _in_seoul(s["lat"], s["lng"])],
        stations_without_timetable=sorted(by_code.keys() - covered - {s.station for s in stops}),
        interval_suspect=suspect,
    )
    return graph_dict, report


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


def write_dong_walk(
    path: Path, points: Mapping[str, tuple[float, float]], graph: Graph, graph_sha256: str
) -> None:
    """대표점별 가까운 역 k개와 도보 분. 그래프가 바뀌면 다시 만든다(graph_sha256로 짝을 남긴다)."""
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


def load_dong_walk(path: Path) -> dict[str, DongWalk]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != DONG_WALK_VERSION:
        raise ValueError(f"dong_station_walk 버전 {data.get('version')!r}을 모른다")
    return {
        code: DongWalk(
            float(d["lat"]),
            float(d["lng"]),
            tuple((str(sid), float(minutes)) for sid, minutes in d["stations"]),
            float(d["nearest_km"]),
        )
        for code, d in data["dongs"].items()
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sari.commute.build")
    parser.add_argument("snapshots", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--dong-walk", action="store_true")
    args = parser.parse_args(argv)

    rows = load_sources(args.snapshots)
    graph_dict, report = build_graph(
        rows["seoul-station-master"],
        rows["seoul-metro-coords"],
        rows["seoul-metro-intervals"],
        rows["seoul-timetable"],
    )
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    if not report.ok:
        return 1
    text = json.dumps(graph_dict, ensure_ascii=False, separators=(",", ":"))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    if args.dong_walk:
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            points = rep_points(conn)
        sha = hashlib.sha256(text.encode()).hexdigest()
        write_dong_walk(args.out.parent / DONG_WALK_FILE, points, parse_graph(graph_dict), sha)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
