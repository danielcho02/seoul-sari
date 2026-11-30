from datetime import time

import pytest

from sari.commute.build import line_headways
from sari.commute.national_timetable import (
    NationalStop,
    consolidate_duplicate_stations,
    merge_stop_times,
    parse_clock,
    parse_row,
    supplement_service_master,
    to_stop_times,
)
from sari.commute.sources import MasterRow, StopTime


def make_row(
    line,
    station,
    arrival,
    departure,
    kind="일반",
    day="평일",
):
    return (
        "T1001",
        "ROUTE",
        line,
        "출발역",
        "종착역",
        kind,
        day,
        station,
        arrival,
        departure,
        None,
        None,
        None,
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (time(5, 30), 330),
        (time(5, 30, 30), 330.5),
        ("5:30", 330),
        ("05:30:30", 330.5),
        ("24:10", 1450),
        (None, None),
        (":", None),
        ("  :  ", None),
    ],
)
def test_parse_clock(value, expected):
    assert parse_clock(value) == expected


def test_invalid_clock():
    with pytest.raises(ValueError):
        parse_clock("05:70")


def test_single_station_row():
    row = make_row(
        "경춘선",
        "평내호",
        time(5, 7),
        time(5, 8),
    )

    stops = parse_row(row)

    assert len(stops) == 1
    assert stops[0].line == "경춘"
    assert stops[0].station == "평내호평"
    assert stops[0].minute == 308


def test_plus_separated_row():
    row = make_row(
        "수도권 경량도시철도 신림선",
        "001-샛강역+002-대방",
        "001-:+002-5:31",
        "001-5:30+002-:",
    )

    stops = parse_row(row)

    assert [s.station for s in stops] == ["샛강", "대방"]
    assert [s.minute for s in stops] == [330, 331]


def test_comma_separated_row():
    row = make_row(
        "수도권 도시철도 7호선",
        "3752-온수,3753-까치울",
        None,
        "3752-05:30:00,3753-05:33:00",
    )

    stops = parse_row(row)

    assert len(stops) == 2
    assert stops[1].external_code == "3753"
    assert stops[1].minute == 333


def test_airport_row():
    row = make_row(
        "인천국제공항선",
        "001-서울+002-공덕",
        None,
        "001+05:20+002+05:24",
    )

    stops = parse_row(row)

    assert [s.station for s in stops] == ["서울", "공덕"]
    assert [s.minute for s in stops] == [320, 324]


def test_express_excluded():
    row = make_row(
        "인천국제공항선",
        "서울",
        None,
        time(6),
        kind="직통",
    )

    assert parse_row(row) == []


def test_weekend_excluded():
    row = make_row(
        "경춘선",
        "춘천",
        time(6),
        time(6),
        day="토요일",
    )

    assert parse_row(row) == []


def test_unsupported_line_excluded():
    row = make_row(
        "경강선",
        "여주",
        time(6),
        time(6),
    )

    assert parse_row(row) == []


def test_unknown_station_code():
    row = make_row(
        "신분당선",
        "D04-신사+D05-논현",
        None,
        "D04-05:30+D99-05:31",
    )

    with pytest.raises(ValueError):
        parse_row(row)


def test_known_invalid_terminal_clock():
    assert parse_clock(":0:59") is None


@pytest.mark.parametrize("arrival", [":0:59", ":"])
def test_missing_terminal_time(arrival):
    row = (
        "1383",
        "L11SL",
        "수도권 경량도시철도 신림선",
        "샛강",
        "관악산",
        "일반",
        "평일",
        "001-샛강역+002-서울대벤처타운+003-관악산",
        f"001-:+002-0:57+003-{arrival}",
        "001-0:42+002-0:57+003-:",
        None,
        None,
        None,
    )

    stops = parse_row(row)

    assert len(stops) == 2
    assert stops[-1].station == "서울대벤처타운"


def test_missing_middle_station_time():
    row = (
        "1383",
        "L11SL",
        "수도권 경량도시철도 신림선",
        "샛강",
        "관악산",
        "일반",
        "평일",
        "001-샛강역+002-대방+003-관악산",
        "001-:+002-:+003-0:59",
        "001-0:42+002-:+003-:",
        None,
        None,
        None,
    )

    with pytest.raises(ValueError, match="시각 누락"):
        parse_row(row)


def test_master_line_correction():
    master = [
        MasterRow(
            "1008",
            "이촌",
            "1",
            37.52,
            126.97,
        ),
        MasterRow(
            "1016",
            "외대앞",
            "1",
            37.59,
            127.06,
        ),
    ]

    result = supplement_service_master(master)

    assert master[0].line == "1"
    assert result[0].line == "경의중앙"
    assert result[1].line == "1"
    assert result[0].code == "1008"


def test_shared_service_platform():
    master = [
        MasterRow(
            "1755",
            "한대앞",
            "4",
            37.30,
            126.85,
        ),
    ]

    result = supplement_service_master(master)

    assert len(master) == 1
    assert len(result) == 2

    assert result[0].line == "4"
    assert result[1].line == "수인분당"
    assert result[1].code == "1755:수인분당"
    assert result[1].lat == result[0].lat
    assert result[1].lng == result[0].lng

    assert supplement_service_master(result) == result


def test_existing_shared_platform_not_duplicated():
    master = [
        MasterRow(
            "1755",
            "한대앞",
            "4",
            37.30,
            126.85,
        ),
        MasterRow(
            "S1755",
            "한대앞",
            "수인분당",
            37.30,
            126.85,
        ),
    ]

    assert supplement_service_master(master) == master


def test_direction_mapping():
    master = [
        MasterRow("A", "샛강", "신림", 37.51, 126.92),
        MasterRow("B", "대방", "신림", 37.51, 126.93),
        MasterRow("C", "보라매", "신림", 37.50, 126.93),
    ]

    stops = []

    for train, stations in (
        ("1001", ["샛강", "대방", "보라매"]),
        ("1002", ["보라매", "대방", "샛강"]),
        ("1003", ["샛강", "대방"]),
    ):
        for i, station in enumerate(stations):
            stops.append(
                NationalStop(
                    line="신림",
                    route="L11SL",
                    train=train,
                    origin=stations[0],
                    destination=stations[-1],
                    station=station,
                    minute=420 + i * 2,
                )
            )

    result = to_stop_times(stops, master)

    directions = {stop.train.split("|")[1]: stop.inout for stop in result}

    assert len(result) == 8
    assert directions["1001"] == directions["1003"]
    assert directions["1001"] != directions["1002"]


def test_unmapped_station_rejected():
    master = [
        MasterRow("A", "샛강", "신림", 37.51, 126.92),
    ]

    stops = [
        NationalStop(
            line="신림",
            route="L11SL",
            train="1001",
            origin="샛강",
            destination="대방",
            station="대방",
            minute=420,
        ),
    ]

    with pytest.raises(ValueError, match="미매핑 역사"):
        to_stop_times(stops, master)


def test_external_station_code_preferred():
    master = [
        MasterRow("3752", "온수", "7", 37.49, 126.82),
        MasterRow("3753", "까치울", "7", 37.51, 126.81),
        MasterRow("2753", "까치울", "7", 37.51, 126.81),
    ]

    stops = [
        NationalStop(
            "7",
            "S1107",
            "7001",
            "온수",
            "까치울",
            "온수",
            420,
            "3752",
        ),
        NationalStop(
            "7",
            "S1107",
            "7001",
            "온수",
            "까치울",
            "까치울",
            423,
            "3753",
        ),
    ]

    result = to_stop_times(stops, master)

    assert [s.station for s in result] == ["3752", "3753"]


def test_independent_service_directions():
    master = [
        MasterRow("A", "임진강", "경의중앙", 37.89, 126.74),
        MasterRow("B", "운천", "경의중앙", 37.88, 126.76),
        MasterRow("C", "문산", "경의중앙", 37.85, 126.79),
        MasterRow("D", "파주", "경의중앙", 37.81, 126.79),
        MasterRow("E", "월롱", "경의중앙", 37.80, 126.79),
    ]

    stops = []

    for train, stations in (
        ("T1001", ["문산", "파주", "월롱"]),
        ("T1002", ["월롱", "파주", "문산"]),
        ("T2001", ["임진강", "운천", "문산"]),
        ("T2002", ["문산", "운천", "임진강"]),
    ):
        for i, station in enumerate(stations):
            stops.append(
                NationalStop(
                    line="경의중앙",
                    route="I4108",
                    train=train,
                    origin=stations[0],
                    destination=stations[-1],
                    station=station,
                    minute=420 + i * 5,
                )
            )

    result = to_stop_times(stops, master)

    directions = {stop.train.split("|")[1]: stop.inout for stop in result}

    assert len(result) == 12

    assert directions["T1001"] != directions["T1002"]
    assert directions["T2001"] != directions["T2002"]


def test_merge_stop_times():
    master = [
        MasterRow("A", "서울", "1", 37.55, 126.97),
        MasterRow("B", "이촌", "경의중앙", 37.52, 126.97),
        MasterRow("C", "온수", "7", 37.49, 126.82),
    ]

    seoul = [
        StopTime("01호선", "S1", "A", 420, "1", True, False),
        StopTime("01호선", "S2", "B", 420, "1", True, False),
        StopTime("07호선", "S3", "C", 420, "1", True, False),
    ]

    national = [
        StopTime(
            "경의중앙",
            "national:N1",
            "B",
            420,
            "1",
            True,
            False,
        ),
        StopTime(
            "7",
            "national:N2",
            "C",
            420,
            "1",
            True,
            False,
        ),
    ]

    result = merge_stop_times(seoul, national, master)

    assert len(result) == 4
    assert seoul[0] in result
    assert seoul[1] not in result
    assert seoul[2] in result
    assert national[0] in result
    assert national[1] in result


def test_headway_sources_not_mixed():
    stops = [
        StopTime("7", "S1", "A", 420, "1", True, False),
        StopTime("7", "S2", "A", 430, "1", True, False),
        StopTime(
            "7",
            "national:N1",
            "A",
            425,
            "2",
            True,
            False,
        ),
        StopTime(
            "7",
            "national:N2",
            "A",
            435,
            "2",
            True,
            False,
        ),
    ]

    result = line_headways(stops, {"A": "7"})

    assert result["7"] == 10


def test_headway_national_fallback():
    stops = [
        StopTime("7", "S1", "A", 420, "1", True, False),
        StopTime(
            "7",
            "national:N1",
            "A",
            425,
            "1",
            True,
            False,
        ),
        StopTime(
            "7",
            "national:N2",
            "A",
            431,
            "1",
            True,
            False,
        ),
    ]

    result = line_headways(stops, {"A": "7"})

    assert result["7"] == 6


def test_consolidate_duplicate_stations():
    master = [
        MasterRow("2753", "까치울", "7", 37.50, 126.81),
        MasterRow("3753", "까치울", "7", 37.50, 126.81),
        MasterRow("3754", "부천종합운동장", "7", 37.50, 126.79),
    ]

    stops = [
        StopTime("7", "T1", "2753", 420, "1", True, False),
        StopTime("7", "T1", "3753", 420, "1", True, False),
        StopTime("7", "T1", "3754", 423, "1", True, False),
    ]

    result_master, result_stops = consolidate_duplicate_stations(
        master,
        stops,
    )

    assert len(master) == 3
    assert len(stops) == 3

    assert {r.code for r in result_master} == {
        "3753",
        "3754",
    }

    assert len(result_stops) == 2

    assert [s.station for s in result_stops] == [
        "3753",
        "3754",
    ]


def test_duplicate_station_line_mismatch():
    master = [
        MasterRow("2753", "까치울", "7", 37.50, 126.81),
        MasterRow("3753", "까치울", "3", 37.50, 126.81),
    ]

    with pytest.raises(ValueError, match="통합 불일치"):
        consolidate_duplicate_stations(master, [])


def make_national_trip(train, stations, minutes):
    return [
        NationalStop(
            line="신림",
            route="L11SL",
            train=train,
            origin=stations[0],
            destination=stations[-1],
            station=station,
            minute=minute,
        )
        for station, minute in zip(stations, minutes, strict=True)
    ]


def test_direction_conflict_rejected():
    master = [
        MasterRow("A", "샛강", "신림", 37.51, 126.92),
        MasterRow("B", "대방", "신림", 37.51, 126.93),
        MasterRow("C", "보라매", "신림", 37.50, 126.93),
    ]

    stops = make_national_trip(
        "T1001",
        ["샛강", "대방", "보라매"],
        [420, 422, 424],
    )

    stops += make_national_trip(
        "T1002",
        ["샛강", "대방", "샛강"],
        [430, 432, 434],
    )

    with pytest.raises(ValueError, match="운행 방향 충돌"):
        to_stop_times(stops, master)


def test_midnight_rollover():
    master = [
        MasterRow("A", "샛강", "신림", 37.51, 126.92),
        MasterRow("B", "대방", "신림", 37.51, 126.93),
    ]

    stops = make_national_trip(
        "T1001",
        ["샛강", "대방"],
        [1438, 3],
    )

    result = to_stop_times(stops, master)

    assert [stop.minute for stop in result] == [1438, 1443]


def test_reversed_stop_time_rejected():
    master = [
        MasterRow("A", "샛강", "신림", 37.51, 126.92),
        MasterRow("B", "대방", "신림", 37.51, 126.93),
    ]

    stops = make_national_trip(
        "T1001",
        ["샛강", "대방"],
        [430, 429],
    )

    with pytest.raises(ValueError, match="정차 시각 역전"):
        to_stop_times(stops, master)
