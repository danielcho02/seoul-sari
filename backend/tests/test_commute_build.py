"""S2b 실데이터 그래프 조립: 환승역 묶기, 시간표 → 역간 분·배차, 좌표 대조, 검증 보고, CLI.

합성 노선: 1호선 서울역-시청-종각(역간 소요시간) + 서울역-남영(코레일 구간, 시간표),
9호선 서대문-시청-광화문(시간표). 1호선 시청과 9호선 시청은 같은 이름·근접 → 환승역 하나.
"""

import json
from datetime import date
from pathlib import Path

import psycopg
import pytest

from sari.commute import build, sources
from sari.commute.build import (
    build_graph,
    cross_check_coords,
    group_complexes,
    interval_edges,
    line_headways,
    load_dong_walk,
    timetable_minutes,
)
from sari.commute.calc import (
    DongWalk,
    commute_minutes,
    dong_station_walk,
    haversine_km,
    route_legs,
)
from sari.commute.graph import parse_graph
from sari.commute.sources import CoordRow, IntervalRow, MasterRow, StopTime
from sari.data.snapshot import write_snapshot

M = [
    MasterRow("0150", "서울역", "1호선", 37.5560, 126.9720),
    MasterRow("0151", "시청", "1호선", 37.5657, 126.9771),
    MasterRow("0152", "종각", "1호선", 37.5702, 126.9829),
    MasterRow("1002", "남영", "1호선", 37.5410, 126.9713),
    MasterRow("4201", "서대문", "9호선", 37.5658, 126.9666),
    MasterRow("4202", "시청", "9호선", 37.5650, 126.9768),  # 1호선 시청에서 약 80m
    MasterRow("4203", "광화문", "9호선", 37.5710, 126.9765),
]
INTERVALS = [
    IntervalRow("1호선", "서울역", 0.0, 0.0),
    IntervalRow("1호선", "시청", 1.5, 1.1),
    IntervalRow("1호선", "종각", 2.0, 0.8),
]


def _hm(h: int, m: float) -> float:
    return h * 60 + m


def _trip(line: str, train: str, stops: list[tuple[str, float]], **kw) -> list[StopTime]:
    return [
        StopTime(
            line=line,
            train=train,
            station=code,
            minute=minute,
            inout=kw.get("inout", "1"),
            weekday=kw.get("weekday", True),
            express=kw.get("express", False),
        )
        for code, minute in stops
    ]


def _stops() -> list[StopTime]:
    out: list[StopTime] = []
    # 9호선 일반: 서대문→시청 2, 2.5, 2 → 중앙값 2 / 시청→광화문 3, 2.5, 3 → 3. 배차 10분.
    for i, (a, b) in enumerate([(2, 3), (2.5, 2.5), (2, 3)]):
        t = _hm(7, i * 10)
        out += _trip("09호선", f"C{i}", [("4201", t), ("4202", t + a), ("4203", t + a + b)])
    # 급행은 시청을 건너뛴다 → 서대문-광화문 간선이 생기면 안 된다.
    out += _trip("09호선", "E1", [("4201", _hm(7, 31)), ("4203", _hm(7, 33))], express=True)
    # 출근 시간대 밖 운행은 쓰지 않는다.
    out += _trip("09호선", "C9", [("4201", _hm(12, 0)), ("4202", _hm(12, 10))])
    # 코레일 1호선 서울역→남영 3분, 배차 6분. 주말 운행은 쓰지 않는다.
    for i in range(3):
        t = _hm(7, i * 6)
        out += _trip("01호선", f"K{i}", [("0150", t), ("1002", t + 3)])
    out += _trip("01호선", "W1", [("0150", _hm(7, 1)), ("1002", _hm(7, 30))], weekday=False)
    # 1호선 시청→종각(역간 소요시간 구간과 같은 값). 측정 구간 역에도 시간표가 있다.
    out += _trip("01호선", "S0", [("0151", _hm(7, 0)), ("0152", _hm(7, 2))])
    return out


def _line_of() -> dict[str, str]:
    return {r.code: r.line for r in M}


def test_same_name_within_300m_is_one_complex_but_2km_apart_is_not():
    rows = [
        *M,
        MasterRow("2611", "양평", "5호선", 37.5258, 126.8866),
        MasterRow("1215", "양평", "경의중앙선", 37.5435, 126.8866),  # 약 2km 떨어진 다른 역
    ]
    complex_of = group_complexes(rows)
    assert complex_of["0151"] == complex_of["4202"]
    assert complex_of["2611"] != complex_of["1215"]
    assert complex_of["0150"] != complex_of["0151"]


ISU = [
    MasterRow("0433", "총신대입구(이수)", "4호선", 37.4868, 126.9817),
    MasterRow("2734", "이수", "7호선", 37.4855, 126.9820),  # 약 150m: 근접 규칙 밖, 별칭으로 묶음
]


def test_alias_and_100m_proximity_merge_differently_named_stations():
    rows = [
        *ISU,
        MasterRow("9001", "가", "1호선", 37.6000, 127.0),
        MasterRow("9002", "나", "2호선", 37.6005, 127.0),  # 약 56m, 다른 노선 → 근접 규칙
        MasterRow("9003", "다", "3호선", 37.6200, 127.0),
        MasterRow("9004", "라", "4호선", 37.6215, 127.0),  # 약 167m → 묶지 않음(후보로만 보고)
        MasterRow("9005", "마", "5호선", 37.6300, 127.0),
        MasterRow("9006", "바", "5호선", 37.6305, 127.0),  # 같은 노선은 가까워도 묶지 않음
        MasterRow("9007", "사", "6호선", 37.6500, 127.0),
        MasterRow("9008", "사", "경의중앙선", 37.6572, 127.0),  # 같은 이름 약 800m → 따로
    ]
    merges = build.complex_merges(rows)
    assert [(a, b, rule) for a, b, rule, _ in merges] == [
        ("0433", "2734", "alias"),
        ("9001", "9002", "proximity"),
    ]
    complex_of = group_complexes(rows)
    assert complex_of["0433"] == complex_of["2734"] == "0433"
    assert len({complex_of[c] for c in ("9003", "9004", "9005", "9006", "9007", "9008")}) == 6


def test_every_alias_names_two_different_normalized_stations():
    for name, canonical in build.TRANSFER_ALIASES.items():
        assert name != canonical
        assert canonical not in build.TRANSFER_ALIASES  # 한 단계로 끝나야 한다


def test_timetable_minutes_are_median_of_consecutive_differences_without_express():
    minutes = timetable_minutes(_stops(), _line_of())
    # 키는 (노선, 출발역, 도착역)으로 방향을 남긴다.
    assert minutes == {
        ("9호선", "4201", "4202"): 2.0,
        ("9호선", "4202", "4203"): 3.0,
        ("1호선", "0150", "1002"): 3.0,
        ("1호선", "0151", "0152"): 2.0,
    }


def test_headway_is_median_weekday_morning_gap_and_wait_is_half():
    headways = line_headways(_stops(), _line_of())
    assert headways == {"9호선": 10.0, "1호선": 6.0}
    graph_dict, _ = build_graph(M, [], INTERVALS, _stops())
    graph = parse_graph(graph_dict)
    assert graph.lines["9호선"].wait_min == 5.0
    assert graph.lines["1호선"].wait_min == 3.0


@pytest.mark.parametrize("start", [(0.0, 0.0), (None, None)], ids=["zero", "blank"])
def test_interval_edges_follow_row_order_and_restart_at_zero_rows(start):
    rows = [
        *INTERVALS,
        IntervalRow("1호선", "남영", *start),  # 0/0 또는 빈 칸 행 = 새 구간(지선) 시작
        IntervalRow("1호선", "서울역", 3.0, 1.7),
        IntervalRow("1호선", "없는역", 1.0, 1.0),
    ]
    code_of = {(r.line, sources.normalize_name(r.name)): r.code for r in M}
    edges, unmatched = interval_edges(rows, code_of)
    assert edges == {
        ("1호선", "0150", "0151"): (1.5, 1.1),
        ("1호선", "0151", "0152"): (2.0, 0.8),
        ("1호선", "0150", "1002"): (3.0, 1.7),
    }
    assert unmatched == [("1호선", "없는역")]


def test_coordinate_cross_check_reports_far_and_unmatched_rows():
    coords = [
        CoordRow("1호선", "서울역", 37.5562, 126.9722),  # 약 30m
        CoordRow("1호선", "시청", 37.5700, 126.9771),  # 약 480m
        CoordRow("1호선", "없는역", 37.5, 127.0),
    ]
    mismatches, unmatched = cross_check_coords(M, coords)
    assert [(line, name) for line, name, _ in mismatches] == [("1호선", "시청")]
    assert 450 < mismatches[0][2] < 510
    assert unmatched == [("1호선", "없는역")]


def test_built_graph_loads_and_runs_commute_with_a_transfer():
    graph_dict, report = build_graph(M, [], INTERVALS, _stops())
    assert report.isolated == []
    assert report.lines_without_wait == []
    graph = parse_graph(graph_dict)
    complex_of = group_complexes(M)
    city_hall = graph.stations[complex_of["0151"]]
    assert set(city_hall.lines) == {"1호선", "9호선"}
    assert len(graph.stations) == 6

    by_pair = {(e.src, e.dst, e.line): e for e in graph.edges}
    interval = by_pair[("0150", complex_of["0151"], "1호선")]
    assert (interval.minutes, interval.km) == (1.5, 1.1)
    timetable = by_pair[("4201", complex_of["4202"], "9호선")]
    assert timetable.minutes == 2.0
    # 시간표 간선의 km는 좌표 직선거리 근사다.
    assert timetable.km == pytest.approx(haversine_km(37.5658, 126.9666, 37.5650, 126.9768))

    walks = dong_station_walk({"d": (37.5658, 126.9660)}, graph.stations.values())
    result = commute_minutes(graph, 37.5703, 126.9830, walks).dongs["d"]
    assert (result.mode, result.transfers) == ("subway", 1)
    assert result.minutes < 30


def test_report_lists_isolated_stations_lines_without_wait_and_outside_seoul():
    lonely = MasterRow("4701", "외딴역", "우이신설선", 37.80, 127.05)  # 서울 경계 상자 밖
    _, report = build_graph([*M, lonely], [], INTERVALS, _stops())
    assert report.isolated == ["4701"]
    assert report.lines_without_wait == ["우이신설선"]
    assert report.outside_seoul == ["4701"]
    assert report.stations_without_timetable == ["4701"]
    assert report.ok is False


def test_report_lists_merges_uncovered_lines_and_near_unmerged_pairs():
    near = MasterRow("4204", "정동", "9호선", 37.5585, 126.9720)  # 서울역에서 약 280m, 다른 이름
    _, report = build_graph([*M, *ISU, near], [], INTERVALS, _stops())
    assert [(a, b, rule) for a, b, rule, _ in report.merges] == [
        ("0151", "4202", "same_name"),
        ("0433", "2734", "alias"),
    ]
    # 노선에 역간 소요시간도 시간표도 없어 간선이 하나도 없는 역(커버리지 공백)
    assert report.uncovered_lines == {
        "4호선": [("0433", "총신대입구(이수)")],
        "7호선": [("2734", "이수")],
    }
    assert [(a, b) for a, b, _ in report.near_unmerged] == [("0150", "4204")]


def test_zero_minute_interval_edge_fails_instead_of_hiding_the_timetable_value():
    # 0분 간선은 시간표 값(서울역-남영 3분)을 덮고 경로를 공짜로 만든다 → 조립을 멈춘다.
    rows = [IntervalRow("1호선", "남영", None, None), IntervalRow("1호선", "서울역", 0.0, 1.7)]
    with pytest.raises(ValueError, match="0보다"):
        build_graph(M, [], [*INTERVALS, *rows], _stops())


def test_report_fails_below_minimum_counts_and_on_unmatched_interval_rows():
    _, empty = build_graph([], [], [], [])
    assert empty.ok is False
    assert [f.split(":")[0] for f in empty.failures] == ["역 수", "노선 수", "간선 수"]

    tiny = build.Minimums(stations=1, lines=1, edges=1)
    rows = [*INTERVALS, IntervalRow("1호선", "없는역", 1.0, 1.0)]
    _, report = build_graph(M, [], rows, _stops(), minimums=tiny)
    assert report.ok is False
    assert report.failures == ["역사마스터와 맞지 않는 역간 소요시간 행: [('1호선', '없는역')]"]

    _, fine = build_graph(M, [], INTERVALS, _stops(), minimums=tiny)
    assert (fine.ok, fine.failures) == (True, [])


def test_cli_fails_on_an_empty_station_master(tmp_path, capsys):
    dirs = _write_sources(tmp_path, [])
    out = tmp_path / "graph.json"
    assert build.main([*map(str, dirs), "--out", str(out)]) == 1
    assert not out.exists()
    assert json.loads(capsys.readouterr().out)["failures"]


def test_split_route_names_become_one_frontend_line_and_unknown_lines_are_reported():
    def row(code: str, name: str, route: str, lat: float) -> dict:
        return {
            sources.MASTER_CODE: code,
            sources.MASTER_NAME: name,
            sources.MASTER_LINE: route,
            sources.MASTER_LAT: str(lat),
            sources.MASTER_LNG: "126.9645",
        }

    rows = [
        row("1201", "용산", "중앙선", 37.5299),
        row("1251", "용산", "경의선", 37.5300),  # 같은 역이 두 법정 노선에 나뉘어 있어도
        row("1202", "이촌", "중앙선", 37.5221),
        row("4801", "원시", "서해선", 37.3000),
    ]
    payload = {sources.MASTER_SERVICE: {"RESULT": {"CODE": "INFO-000"}, "row": rows}}
    master = sources.parse_station_master(json.dumps(payload, ensure_ascii=False).encode())
    graph_dict, report = build_graph(master, [], [], [])
    yongsan = [s for s in graph_dict["stations"] if s["name"] == "용산"]
    assert [s["lines"] for s in yongsan] == [["경의중앙"]]  # 한 환승역·한 노선으로 묶인다
    assert report.unmapped_lines == ["서해선"]


def test_timetable_skip_pair_between_interval_stations_is_dropped_and_reported():
    # 시청 시간표가 빠져 열차가 서울역→종각으로 건너뛴 것처럼 보여도 역간 소요시간 구간이 우선이다.
    skip = _trip("01호선", "K9", [("0150", _hm(7, 40)), ("0152", _hm(7, 44))])
    graph_dict, report = build_graph(M, [], INTERVALS, [*_stops(), *skip])
    pairs = {frozenset((e["from"], e["to"])) for e in graph_dict["edges"]}
    assert frozenset(("0150", "0152")) not in pairs
    assert frozenset(("0150", "1002")) in pairs  # 역간 소요시간 밖 역과의 구간은 남긴다
    # 서울역→종각 4분 ≥ 0.8 × 측정 경로(1.5 + 2.0분): 측정 구간을 다시 덮는 건너뛴 쌍이다.
    assert report.timetable_skipped == [("1호선", "0150", "0152")]
    assert report.timetable_filled == []


YONGSAN = MasterRow("1003", "용산", "1호선", 37.5299, 126.9645)


def _km(north: float, east: float) -> tuple[float, float]:
    return 37.6 + north * 0.009, 126.92 + east * 0.0113  # 위도 1km ≈ 0.009°, 경도 1km ≈ 0.0113°


# 6호선: 새절-응암 양방향 + 응암순환(params.ONEWAY_SEGMENTS, 단방향). 역 사이 약 1km.
G6 = [
    MasterRow("2611", "새절", "6호선", *_km(-1.0, 0.0)),
    MasterRow("2612", "응암", "6호선", *_km(0.0, 0.0)),
    MasterRow("2613", "역촌", "6호선", *_km(0.9, 0.5)),
    MasterRow("2614", "불광", "6호선", *_km(1.8, 0.0)),
    MasterRow("2615", "독바위", "6호선", *_km(1.8, -1.0)),
    MasterRow("2616", "연신내", "6호선", *_km(0.9, -1.5)),
    MasterRow("2617", "구산", "6호선", *_km(0.0, -1.0)),
]
# 15057802가 한 구간(run)으로 새절→응암→…→구산을 적고 닫는 구산→응암 행이 없는 경우.
# 응암은 구간 중간 역이다(run 끝이 아니다).
G6_INTERVALS = [IntervalRow("6호선", "새절", 0.0, 0.0)] + [
    IntervalRow("6호선", r.name, 2.0, 1.0) for r in G6[1:]
]
G6_STOPS = [
    *_trip(
        "06호선",
        "L1",
        [(r.code, _hm(7, 2 * i)) for i, r in enumerate(G6)] + [("2612", _hm(7, 14))],
    ),
    *_trip("06호선", "L2", [("2612", _hm(7, 20)), ("2611", _hm(7, 22))], inout="2"),
]


def test_one_way_loop_from_the_allowlist_and_closure_at_a_mid_run_junction():
    graph_dict, report = build_graph(G6, [], G6_INTERVALS, G6_STOPS)
    # 닫는 구산→응암 2분 < 0.8 × 측정 경로 10분 → 채운다(응암이 구간 중간 역이어도).
    assert report.timetable_filled == [("6호선", "2612", "2617")]
    # 단방향은 params.ONEWAY_SEGMENTS(응암순환)에 있는 구간만이다. 새절-응암은 양방향.
    assert report.oneway_segments == [
        ("6호선", "2612", "2613"),
        ("6호선", "2613", "2614"),
        ("6호선", "2614", "2615"),
        ("6호선", "2615", "2616"),
        ("6호선", "2616", "2617"),
        ("6호선", "2617", "2612"),
    ]
    assert report.oneway_inferred == []
    graph = parse_graph(graph_dict)
    walks = {"d": DongWalk(*_km(0.9, 0.5), (("2613", 1.0),), 0.0)}
    result = commute_minutes(graph, *_km(0.0, 0.0), walks).dongs["d"]
    # 역촌→불광→독바위→연신내→구산 8분 + 닫는 구간 2분. 거꾸로 타면 역촌→응암 2분이다.
    wait = graph.lines["6호선"].wait_min
    assert result.mode == "subway"
    assert result.minutes == pytest.approx(1 + wait + 10)


def test_missing_direction_page_keeps_edges_two_way_and_is_a_gap():
    # 9호선은 양방향으로 다니는데 시청→서대문(4202 하행) 시간표 페이지 하나가 빠졌다.
    # 허용 목록에 없는 구간은 단방향으로 만들지 않고 oneway_inferred 공백으로 막는다.
    back = _trip("09호선", "R1", [("4203", _hm(8, 0)), ("4202", _hm(8, 3))], inout="2")
    graph_dict, report = build_graph(M, [], INTERVALS, [*_stops(), *back], TINY)
    assert all("oneway" not in e for e in graph_dict["edges"])
    assert report.oneway_segments == []
    assert report.oneway_inferred == [("9호선", "4201", "4202")]
    assert list(report.gaps) == ["oneway_inferred"]
    assert report.ok is False
    graph = parse_graph(graph_dict)
    city_hall = group_complexes(M)["4202"]
    assert ("4201", "9호선") in {(e.dst, e.line) for e in graph.edges if e.src == city_hall}


def test_loop_closure_shorter_than_the_measured_path_is_kept_and_reported():
    # 2호선 순환 A-B-C-D: 15057802에는 A..D만 있고 닫는 D→A 행이 없다. 시간표 D→A 2분은
    # 측정 경로(반대쪽으로 6분)를 다시 덮는 것이 아니라 빠진 구간이다 → 간선으로 남긴다.
    ring = [
        MasterRow("0201", "가", "2호선", 37.500, 127.000),
        MasterRow("0202", "나", "2호선", 37.509, 127.000),
        MasterRow("0203", "다", "2호선", 37.509, 127.011),
        MasterRow("0204", "라", "2호선", 37.500, 127.011),
    ]
    rows = [
        IntervalRow("2호선", "가", 0.0, 0.0),
        IntervalRow("2호선", "나", 2.0, 1.0),
        IntervalRow("2호선", "다", 2.0, 1.0),
        IntervalRow("2호선", "라", 2.0, 1.0),
    ]
    close = _trip("02호선", "R1", [("0204", _hm(7, 0)), ("0201", _hm(7, 2))])
    graph_dict, report = build_graph(ring, [], rows, close)
    pairs = {frozenset((e["from"], e["to"])) for e in graph_dict["edges"]}
    assert frozenset(("0201", "0204")) in pairs
    assert report.timetable_filled == [("2호선", "0201", "0204")]
    assert report.timetable_skipped == []


LINE7 = [
    MasterRow(f"27{i}0", name, "7호선", 37.600 + i * 0.009, 127.05)
    for i, name in enumerate(["가", "나", "다", "라", "마"])
]  # 역 사이 약 1km
LINE7_INTERVALS = [IntervalRow("7호선", "가", 0.0, 0.0)] + [
    IntervalRow("7호선", name, 2.0, 1.0) for name in ["나", "다", "라", "마"]
]


def test_one_minute_teleports_are_filled_but_caught_by_the_speed_cap():
    # 측정 가..마(구간마다 2분). 나→라 1분(직선 2km = 120km/h), 가→마 1분(4km = 240km/h)은
    # 비율 규칙으로는 채워지지만 7호선 상한 80km/h에 걸린다. timetable_suspect는 넘길 수 없다.
    # 코드 27{i}0: 가=2700, 나=2710, 라=2730, 마=2740.
    stops = [
        *_trip("07호선", "T1", [("2700", _hm(7, 0)), ("2740", _hm(7, 1))]),
        *_trip("07호선", "T2", [("2710", _hm(7, 10)), ("2730", _hm(7, 11))]),
    ]
    _, report = build_graph(LINE7, [], LINE7_INTERVALS, stops)
    assert report.timetable_filled == [("7호선", "2700", "2740"), ("7호선", "2710", "2730")]
    assert [(a, b) for _, a, b, *_ in report.timetable_suspect] == [
        ("2700", "2740"),
        ("2710", "2730"),
    ]
    assert "timetable_suspect" in report.gaps
    assert report.ok is False


def test_speed_cap_is_per_line_so_shinbundang_passes_but_240_kmh_fails():
    # 신분당선 청계산입구→판교 약 7.8km를 5분(약 94km/h): 신분당 상한 130km/h 안이다.
    pair = [
        MasterRow("4307", "청계산입구", "신분당선", 37.4480, 127.0560),
        MasterRow("4308", "판교", "신분당선", 37.3948, 127.1112),
    ]
    assert 7.5 < haversine_km(37.4480, 127.0560, 37.3948, 127.1112) < 8.1
    ok_trip = _trip("신분당선", "S1", [("4307", _hm(7, 0)), ("4308", _hm(7, 5))])
    _, fine = build_graph(pair, [], [], ok_trip)
    assert fine.timetable_suspect == []
    # 같은 구간을 2분(약 234km/h)이면 신분당 상한도 넘는다.
    fast = _trip("신분당선", "S2", [("4307", _hm(7, 0)), ("4308", _hm(7, 2))])
    _, bad = build_graph(pair, [], [], fast)
    assert [(a, b) for _, a, b, *_ in bad.timetable_suspect] == [("4307", "4308")]


def test_timetable_pair_between_separate_interval_runs_is_kept():
    # 남영-용산은 따로 시작하는 구간(0/0 행)이라 서울역과 남영 사이에 측정된 역이 없다.
    # 두 역이 모두 역간 소요시간에 나온다는 이유만으로 서울역-남영 시간표 간선을 버리면 안 된다.
    rows = [
        *INTERVALS,
        IntervalRow("1호선", "남영", 0.0, 0.0),
        IntervalRow("1호선", "용산", 2.0, 1.3),
    ]
    graph_dict, report = build_graph([*M, YONGSAN], [], rows, _stops())
    pairs = {frozenset((e["from"], e["to"])) for e in graph_dict["edges"]}
    assert frozenset(("0150", "1002")) in pairs
    assert report.timetable_skipped == []


def test_same_line_edge_inside_one_complex_is_reported():
    twin = MasterRow("0153", "종각", "1호선", 37.5703, 126.9830)  # 0152와 약 15m, 같은 환승역
    hop = _trip("01호선", "K8", [("0152", _hm(7, 50)), ("0153", _hm(7, 51))])
    graph_dict, report = build_graph([*M, twin], [], INTERVALS, [*_stops(), *hop])
    assert report.self_edges == [("1호선", "0152", "0153")]
    assert all(e["from"] != e["to"] for e in graph_dict["edges"])


def test_interval_edge_far_longer_than_stated_km_is_reported():
    rows = [*INTERVALS[:2], IntervalRow("1호선", "종각", 2.0, 0.1)]  # 실제 직선 약 0.75km
    _, report = build_graph(M, [], rows, _stops())
    assert [(line, a, b) for line, a, b, *_ in report.interval_suspect] == [
        ("1호선", "0151", "0152")
    ]


def test_interval_speed_outside_15_to_80_kmh_is_suspect():
    # 90은 초를 분으로 읽은 값(0.7km/h), 3km를 2분은 90km/h. 둘 다 좌표 직선거리 검사는 통과한다.
    rows = [
        IntervalRow("1호선", "서울역", 0.0, 0.0),
        IntervalRow("1호선", "시청", 90.0, 1.1),
        IntervalRow("1호선", "종각", 2.0, 3.0),
    ]
    _, report = build_graph(M, [], rows, _stops())
    assert [(a, b, round(kmh, 1)) for _, a, b, *_, kmh in report.interval_suspect] == [
        ("0150", "0151", 0.7),
        ("0151", "0152", 90.0),
    ]
    _, fine = build_graph(M, [], INTERVALS, _stops())
    assert fine.interval_suspect == []


TINY = build.Minimums(stations=1, lines=1, edges=1)


def test_measured_line_with_no_timetable_is_a_gap():
    # 1호선 시간표가 통째로 빠졌다. 역간 소요시간이 간선을 채워도 배차(대기)와 시간표 확인이 없다.
    nine_only = [s for s in _stops() if s.line == "09호선"]
    _, report = build_graph(M, [], INTERVALS, nine_only, TINY)
    assert report.lines_without_wait == ["1호선"]
    assert report.stations_without_timetable == ["0150", "0151", "0152", "1002"]
    assert {"lines_without_wait", "stations_without_timetable"} <= set(report.gaps)


# 2호선 시청은 1호선·9호선 시청과 같은 환승역으로 묶여 역 단위로는 고립되지 않지만, 2호선에는
# 간선이 하나도 없다(빈 시간표). 승강장 단위로는 끊겨 있다.
CITY_HALL_2 = MasterRow("2601", "시청", "2호선", 37.5655, 126.9770)


def test_coverage_gaps_fail_the_build_even_without_isolated_stations():
    ghost = _trip("01호선", "K7", [("9999", _hm(7, 0))])
    _, report = build_graph([*M, CITY_HALL_2], [], INTERVALS, [*_stops(), *ghost], TINY)
    assert report.isolated == []
    assert report.failures == []
    assert report.disconnected_platforms == ["0151:2호선"]
    assert report.ok is False
    assert list(report.gaps) == [
        "uncovered_lines",
        "stations_without_timetable",
        "unknown_timetable_stations",
        "lines_without_wait",
        "disconnected_platforms",
    ]
    assert report.gaps["uncovered_lines"].startswith("간선이 없는 노선: 1개")

    rows = [*INTERVALS[:2], IntervalRow("1호선", "종각", 2.0, 0.1)]
    _, suspect = build_graph(M, [], rows, _stops(), TINY)
    assert list(suspect.gaps) == ["interval_suspect"]

    _, fine = build_graph(M, [], INTERVALS, _stops(), TINY)
    assert (fine.ok, fine.gaps) == (True, {})


# 합성 데이터는 실데이터 기본 최소 개수(역·노선·간선)보다 작아서 CLI 테스트에서 낮춘다.
SMALL = ["--min-stations", "1", "--min-lines", "1", "--min-edges", "1"]


def _write_sources(
    root: Path, master: list[MasterRow], stops: list[StopTime] | None = None
) -> list[Path]:
    master_payload = {
        sources.MASTER_SERVICE: {
            "RESULT": {"CODE": "INFO-000"},
            "row": [
                {
                    sources.MASTER_CODE: r.code,
                    sources.MASTER_NAME: r.name,
                    sources.MASTER_LINE: r.line,
                    sources.MASTER_LAT: str(r.lat),
                    sources.MASTER_LNG: str(r.lng),
                }
                for r in master
            ],
        }
    }
    tt_rows = [
        {
            sources.TT_LINE: s.line,
            sources.TT_TRAIN: s.train,
            sources.TT_STATION: s.station,
            sources.TT_ARRIVE: "00:00:00",
            sources.TT_LEAVE: f"{int(s.minute // 60):02d}:{int(s.minute % 60):02d}:"
            f"{round(s.minute % 1 * 60):02d}",
            sources.TT_INOUT: s.inout,
            sources.TT_WEEK: "1" if s.weekday else "2",
            sources.TT_EXPRESS: "D" if s.express else "G",
        }
        for s in (_stops() if stops is None else stops)
    ]
    tt_payload = {"SearchSTNTimeTableByIDService": {"RESULT": {"CODE": "INFO-000"}, "row": tt_rows}}
    coord_header = ",".join(
        [sources.COORD_LINE, sources.COORD_NAME, sources.COORD_LAT, sources.COORD_LNG]
    )
    interval_header = ",".join(
        [sources.INTERVAL_LINE, sources.INTERVAL_NAME, sources.INTERVAL_TIME, sources.INTERVAL_KM]
    )
    files = {
        "seoul-station-master": {"master-1.json": json.dumps(master_payload).encode()},
        "seoul-metro-coords": {
            "coords.csv": f"{coord_header}\n1,서울역,37.5561,126.9721\n".encode()
        },
        "seoul-metro-intervals": {
            "intervals.csv": (
                f"{interval_header}\n1,서울역,0:00,0\n1,시청,1:30,1.1\n1,종각,2:00,0.8\n"
            ).encode("cp949")
        },
        "seoul-timetable": {"tt-all.json": json.dumps(tt_payload).encode()},
    }
    return [
        write_snapshot(
            root,
            source,
            date(2026, 10, 19),
            payload,
            source_url="https://example.invalid",
            base_date="2026-10-19",
            row_count=1,
        )
        for source, payload in files.items()
    ]


def test_cli_builds_graph_json_from_snapshots(tmp_path, capsys):
    dirs = _write_sources(tmp_path, M)
    out = tmp_path / "derived" / "commute_graph_v1.json"
    assert build.main([*map(str, dirs), "--out", str(out), *SMALL]) == 0
    graph = parse_graph(json.loads(out.read_text(encoding="utf-8")))
    assert len(graph.stations) == 6
    assert set(graph.lines) == {"1", "9"}  # 역사마스터 ROUTE "1호선"·"9호선" → 프런트 id
    printed = json.loads(capsys.readouterr().out)
    assert printed["isolated"] == []
    assert printed["unmapped_lines"] == []

    # 서대문 근처 동 → 종각: 9호선 서대문→시청, 환승, 1호선 시청→종각. 역 이름은 표시 이름이다.
    walks = dong_station_walk({"d": (37.5658, 126.9660)}, graph.stations.values())
    batch = commute_minutes(graph, 37.5703, 126.9830, walks)
    legs = route_legs(graph, batch, ["d"])["d"]
    assert [leg["mode"] for leg in legs] == ["walk", "ride", "transfer", "ride", "walk"]
    rides = [leg for leg in legs if leg["mode"] == "ride"]
    assert [(r["line"], r["from_station"], r["to_station"], r["stops"]) for r in rides] == [
        ("9", "서대문", "시청", 1),
        ("1", "시청", "종각", 1),
    ]


def test_cli_fails_and_writes_nothing_when_a_station_is_isolated(tmp_path, capsys):
    dirs = _write_sources(tmp_path, [*M, MasterRow("4701", "외딴역", "우이신설선", 37.6, 127.0)])
    out = tmp_path / "graph.json"
    assert build.main([*map(str, dirs), "--out", str(out), *SMALL]) == 1
    assert not out.exists()
    assert json.loads(capsys.readouterr().out)["isolated"] == ["4701"]


def test_cli_fails_on_coverage_gaps_unless_allowed(tmp_path, capsys):
    dirs = [*map(str, _write_sources(tmp_path, [*M, CITY_HALL_2]))]
    out = tmp_path / "graph.json"
    assert build.main([*dirs, "--out", str(out), *SMALL]) == 1
    assert not out.exists()
    assert json.loads(capsys.readouterr().out)["uncovered_lines"] == {"2": [["2601", "시청"]]}

    # 범주마다 따로 허용한다. 하나만 허용하면 나머지 공백으로 여전히 실패한다.
    assert build.main([*dirs, "--out", str(out), *SMALL, "--allow-gaps", "uncovered_lines"]) == 1
    assert not out.exists()
    capsys.readouterr()

    allow = "uncovered_lines,stations_without_timetable,lines_without_wait,disconnected_platforms"
    assert build.main([*dirs, "--out", str(out), *SMALL, "--allow-gaps", allow]) == 0
    assert out.exists()
    err = capsys.readouterr().err
    assert "--allow-gaps" in err
    assert "- uncovered_lines: 간선이 없는 노선: 1개 ['2']" in err


@pytest.mark.parametrize("names", ["interval_suspect", "timetable_suspect", "all", "nope", ""])
def test_cli_never_allows_suspect_intervals_or_a_blanket_override(tmp_path, names, capsys):
    dirs = [*map(str, _write_sources(tmp_path, M))]
    with pytest.raises(SystemExit) as exc:
        build.main([*dirs, "--out", str(tmp_path / "g.json"), *SMALL, "--allow-gaps", names])
    assert exc.value.code == 2  # argparse 사용법 오류
    assert "--allow-gaps" in capsys.readouterr().err


def test_cli_prints_filled_timetable_pairs_without_failing(tmp_path, capsys):
    # 종각→서울역 2분은 측정 경로(3.5분)의 두 끝 사이를 채운다. 실패는 아니지만 stderr에 보인다.
    extra = _trip("01호선", "F1", [("0152", _hm(8, 0)), ("0150", _hm(8, 2))], inout="2")
    dirs = [*map(str, _write_sources(tmp_path, M, [*_stops(), *extra]))]
    assert build.main([*dirs, "--out", str(tmp_path / "g.json"), *SMALL]) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out)["timetable_filled"] == [["1", "0150", "0152"]]
    assert "timetable_filled" in printed.err


def test_cli_rejects_missing_source(tmp_path):
    dirs = _write_sources(tmp_path, M)[:2]
    with pytest.raises(ValueError, match="seoul-metro-intervals"):
        build.main([*map(str, dirs), "--out", str(tmp_path / "g.json")])


P = {"1111051500": (37.5658, 126.9660)}


def _write_walk(tmp_path: Path, graph_sha256: str = "ab") -> Path:
    graph = parse_graph(build_graph(M, [], INTERVALS, _stops())[0])
    path = tmp_path / "dong_station_walk_v1.json"
    build.write_dong_walk(path, P, graph, graph_sha256)
    return path


def test_dong_walk_json_round_trip_with_matching_graph_and_rep_points(tmp_path):
    path = _write_walk(tmp_path)
    walks = load_dong_walk(path, graph_sha256="ab", rep_points=P)
    assert walks["1111051500"].stations[0][0] == "4201"


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d.update(graph_sha256="cd"),
        lambda d: d.pop("graph_sha256"),
    ],
    ids=["other-graph", "no-graph-hash"],
)
def test_dong_walk_built_for_another_graph_is_rejected(tmp_path, edit):
    path = _write_walk(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(build.StaleDongWalkError, match="--dong-walk"):
        load_dong_walk(path, graph_sha256="ab", rep_points=P)


@pytest.mark.parametrize(
    "current",
    [
        {"1111051500": (37.5668, 126.9660)},  # scores.apply_rep_point로 대표점을 옮김
        {**P, "1111052000": (37.57, 126.97)},  # 새 동
        {},  # 동이 사라짐
    ],
    ids=["moved", "added", "removed"],
)
def test_dong_walk_built_from_other_rep_points_is_rejected(tmp_path, current):
    path = _write_walk(tmp_path)
    with pytest.raises(build.StaleDongWalkError, match="대표점"):
        load_dong_walk(path, graph_sha256="ab", rep_points=current)


def test_malformed_dong_walk_is_a_clear_value_error(tmp_path):
    path = _write_walk(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["dongs"]["1111051500"]["stations"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="형식 오류"):
        load_dong_walk(path, graph_sha256="ab", rep_points=P)


def _insert_dong(dsn: str) -> None:
    square = "MULTIPOLYGON(((126.96 37.56,126.97 37.56,126.97 37.57,126.96 37.57,126.96 37.56)))"
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO adm_dong (adm_cd10, adm_cd8, sgg_cd5, gu_name, dong_name, geom,"
            " rep_point, code_base_date) VALUES ('1111051500', '11010515', '11110', '종로구',"
            " '청운효자동', ST_GeomFromText(%s, 4326), ST_SetSRID(ST_MakePoint(126.965, 37.565),"
            " 4326), '2026-07-01')",
            (square,),
        )


def test_rep_points_are_read_from_adm_dong(migrated_db):
    _insert_dong(migrated_db)
    with psycopg.connect(migrated_db) as conn:
        points = build.rep_points(conn)
    assert points == {"1111051500": (pytest.approx(37.565), pytest.approx(126.965))}


def test_cli_dong_walk_only_loads_with_the_graph_it_was_built_from(
    tmp_path, migrated_db, monkeypatch, capsys
):
    _insert_dong(migrated_db)
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    out = tmp_path / "derived" / "commute_graph_v1.json"
    first = [*map(str, _write_sources(tmp_path / "a", M)), "--out", str(out), "--dong-walk"]
    assert build.main([*first, *SMALL]) == 0
    walk_path = out.parent / build.DONG_WALK_FILE
    with psycopg.connect(migrated_db) as conn:
        points = build.rep_points(conn)
    walks = load_dong_walk(walk_path, graph_sha256=build.file_sha256(out), rep_points=points)
    assert set(walks) == {"1111051500"}

    # 그래프만 다시 만들면(종각 좌표가 바뀜) 예전 dong_station_walk는 쓰지 못한다.
    moved = [
        r if r.code != "0152" else MasterRow("0152", "종각", "1호선", 37.5705, 126.9829) for r in M
    ]
    second = [*map(str, _write_sources(tmp_path / "b", moved)), "--out", str(out)]
    assert build.main([*second, *SMALL]) == 0
    with pytest.raises(build.StaleDongWalkError, match="--dong-walk"):
        load_dong_walk(walk_path, graph_sha256=build.file_sha256(out), rep_points=points)


def test_interval_branch_predecessors():
    from sari.commute.build import interval_edges
    from sari.commute.sources import IntervalRow

    rows = [
        IntervalRow("2", "시청", 0, 0),
        IntervalRow("2", "용답", 3.0, 2.3),
        IntervalRow("2", "신설동", 1.5, 1.2),
        IntervalRow("2", "도림천", 1.5, 1.0),
        IntervalRow("5", "하남검단산", 0, 0),
        IntervalRow("5", "둔촌동", 110 / 60, 1.2),
    ]

    code_of = {
        ("2", "시청"): "0201",
        ("2", "성수"): "0211",
        ("2", "용답"): "0244",
        ("2", "신설동"): "0246",
        ("2", "신도림"): "0234",
        ("2", "도림천"): "0247",
        ("5", "하남검단산"): "2566",
        ("5", "강동"): "2549",
        ("5", "둔촌동"): "2555",
    }

    edges, unmatched = interval_edges(rows, code_of)

    assert unmatched == []

    assert edges[("2", "0211", "0244")] == (3.0, 2.3)
    assert edges[("2", "0234", "0247")] == (1.5, 1.0)
    assert edges[("5", "2549", "2555")] == (110 / 60, 1.2)

    assert ("2", "0201", "0244") not in edges
    assert ("2", "0246", "0247") not in edges
    assert ("5", "2555", "2566") not in edges


def test_supplement_missing_kachisan_platform():
    from sari.commute.build import group_complexes, supplement_master
    from sari.commute.sources import CoordRow, MasterRow

    master = [
        MasterRow(
            code="2519",
            name="까치산",
            line="5",
            lat=37.531768,
            lng=126.846683,
        ),
    ]

    coords = [
        CoordRow(
            line="2",
            name="까치산",
            lat=37.53181,
            lng=126.846706,
        ),
    ]

    result = supplement_master(master, coords)

    assert len(master) == 1
    assert len(result) == 2

    extra = next(r for r in result if r.code == "0200")

    assert extra.line == "2"
    assert extra.name == "까치산"
    assert extra.lat == coords[0].lat
    assert extra.lng == coords[0].lng

    complexes = group_complexes(result)

    assert complexes["0200"] == complexes["2519"]

    # 보완을 다시 실행해도 역이 중복되지 않는다.
    assert supplement_master(result, coords) == result


def test_default_output_uses_backend_data_directory():
    backend = Path(__file__).resolve().parents[1]
    expected = backend / "data" / "derived" / "commute_graph_v1.json"

    assert build.DEFAULT_OUT == expected


def test_gyeongchun_morning_oneway_segments():
    master = [
        MasterRow("D", "청량리", "경춘", 37.58, 127.04),
        MasterRow("C", "회기", "경춘", 37.59, 127.06),
        MasterRow("B", "중랑", "경춘", 37.59, 127.08),
        MasterRow("A", "상봉", "경춘", 37.60, 127.09),
        MasterRow("E", "망우", "경춘", 37.60, 127.10),
    ]

    stops = _trip(
        "경춘",
        "T1",
        [
            ("D", _hm(7, 30)),
            ("C", _hm(7, 33)),
            ("B", _hm(7, 36)),
            ("A", _hm(7, 39)),
            ("E", _hm(7, 42)),
        ],
    )

    # 분석 시간대 밖의 역방향 운행은 역간 시간 계산에서 제외한다.
    stops += _trip(
        "경춘",
        "T2",
        [
            ("A", _hm(10, 0)),
            ("B", _hm(10, 3)),
            ("C", _hm(10, 6)),
            ("D", _hm(10, 9)),
        ],
        inout="2",
    )

    # 상봉~망우는 출근시간대 양방향으로 운행한다.
    stops += _trip(
        "경춘",
        "T3",
        [
            ("E", _hm(8, 0)),
            ("A", _hm(8, 3)),
        ],
        inout="2",
    )

    line_of = {row.code: row.line for row in master}
    by_code = {row.code: row for row in master}

    directed = timetable_minutes(stops, line_of)

    assert ("경춘", "D", "C") in directed
    assert ("경춘", "C", "D") not in directed

    segments, _ = build._undirected(directed)

    oneway = build._allowlisted_oneway(segments, by_code)

    assert oneway == {
        ("경춘", "C", "D"): ("D", "C"),
        ("경춘", "B", "C"): ("C", "B"),
        ("경춘", "A", "B"): ("B", "A"),
    }

    assert ("경춘", "A", "E") not in oneway


def test_excluded_timetable_segment_removed():
    segment = ("4", "1751", "1754")
    normal = ("4", "1751", "1752")

    timetable = {
        segment: 4.0,
        normal: 2.0,
    }
    one_direction = {
        segment: ("1751", "1754"),
    }
    by_code = {
        "1751": MasterRow("1751", "산본", "4", 37.36, 126.93),
        "1754": MasterRow("1754", "상록수", "4", 37.30, 126.87),
    }

    build._exclude_timetable_segments(timetable, one_direction, by_code)

    assert segment not in timetable
    assert segment not in one_direction
    assert timetable == {normal: 2.0}


def test_missing_excluded_segment_warns():
    by_code = {
        "1751": MasterRow("1751", "산본", "4", 37.36, 126.93),
        "1754": MasterRow("1754", "상록수", "4", 37.30, 126.87),
    }

    with pytest.warns(
        RuntimeWarning,
        match="제외 대상 시간표 간선 없음",
    ):
        build._exclude_timetable_segments({}, {}, by_code)


def test_excluded_segment_outside_graph_does_not_warn(recwarn):
    by_code = {
        "1751": MasterRow("1751", "산본", "4", 37.36, 126.93),
    }

    build._exclude_timetable_segments({}, {}, by_code)

    assert len(recwarn) == 0
