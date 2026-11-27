"""S2b 원천 파서. 서울 열린데이터 응답은 샘플키로 받은 실제 형식을 그대로 줄여 쓴다.

data.go.kr 파일(15099316·15057802)은 열 이름을 확인하지 못해 sources의 상수로 만든다.
"""

import csv
import io
import json

import pytest

from sari.commute import sources
from sari.commute.sources import (
    normalize_line,
    normalize_name,
    parse_intervals,
    parse_metro_coords,
    parse_station_master,
    parse_timetable,
)

# 2026-10-19 http://openapi.seoul.go.kr:8088/sample/json/subwayStationMaster/1/5/ 응답 일부
MASTER_SAMPLE = {
    "subwayStationMaster": {
        "list_total_count": 784,
        "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다"},
        "row": [
            {
                "BLDN_ID": "0150",
                "BLDN_NM": "서울역",
                "ROUTE": "1호선",
                "LAT": "37.556228",
                "LOT": "126.972135",
            },
            {
                "BLDN_ID": "0151",
                "BLDN_NM": "시청",
                "ROUTE": "1호선",
                "LAT": "37.565715",
                "LOT": "126.977088",
            },
        ],
    }
}


def _tt_row(**kw) -> dict:
    """SearchSTNTimeTableByIDService/1/5/0150/1/1/ 응답 행의 형식(값은 바꿔 쓴다)."""
    row = {
        "LINE_NUM": "01호선",
        "FR_CODE": "133",
        "STATION_CD": "0150",
        "STATION_NM": "서울역",
        "TRAIN_NO": "S902",
        "ARRIVETIME": "00:00:00",
        "LEFTTIME": "05:24:00",
        "ORIGINSTATION": "0150",
        "DESTSTATION": "1906",
        "SUBWAYSNAME": "서울역",
        "SUBWAYENAME": "의정부",
        "WEEK_TAG": "1",
        "INOUT_TAG": "1",
        "FL_FLAG": "",
        "DESTSTATION2": "",
        "EXPRESS_YN": "G",
        "BRANCH_LINE": "",
    }
    row.update(kw)
    return row


def _tt_payload(rows: list[dict]) -> bytes:
    body = {"list_total_count": len(rows), "RESULT": {"CODE": "INFO-000"}, "row": rows}
    return json.dumps({"SearchSTNTimeTableByIDService": body}, ensure_ascii=False).encode()


def _csv(header: list[str], rows: list[list], encoding: str = "cp949") -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode(encoding)


def test_station_master_rows_are_parsed_from_the_api_payload():
    rows = parse_station_master(json.dumps(MASTER_SAMPLE, ensure_ascii=False).encode())
    assert [r.code for r in rows] == ["0150", "0151"]
    first = rows[0]
    assert (first.name, first.line) == ("서울역", "1")
    assert (first.lat, first.lng) == (37.556228, 126.972135)


@pytest.mark.parametrize(
    "bad",
    [
        {"BLDN_ID": "0150", "BLDN_NM": "서울역", "ROUTE": "1호선", "LAT": "", "LOT": "126.9"},
        {"BLDN_ID": "0150", "BLDN_NM": "서울역", "ROUTE": "1호선", "LAT": "137.5", "LOT": "126.9"},
        {"BLDN_ID": "0150", "BLDN_NM": "서울역", "LAT": "37.5", "LOT": "126.9"},
    ],
    ids=["empty-lat", "out-of-range", "missing-route"],
)
def test_station_master_rejects_bad_rows(bad):
    payload = {"subwayStationMaster": {"RESULT": {"CODE": "INFO-000"}, "row": [bad]}}
    with pytest.raises(ValueError):
        parse_station_master(json.dumps(payload, ensure_ascii=False).encode())


def test_api_error_result_is_rejected_and_no_data_is_empty():
    error = {"RESULT": {"CODE": "ERROR-300", "MESSAGE": "필수 값이 누락되어 있습니다."}}
    with pytest.raises(ValueError, match="ERROR-300"):
        parse_timetable(json.dumps(error, ensure_ascii=False).encode())
    empty = {"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}}
    assert parse_timetable(json.dumps(empty, ensure_ascii=False).encode()) == []


def test_timetable_uses_departure_and_falls_back_to_arrival_at_terminal():
    raw = _tt_payload(
        [
            _tt_row(ARRIVETIME="05:20:00", LEFTTIME="05:20:30", TRAIN_NO="K802"),
            _tt_row(ARRIVETIME="07:18:00", LEFTTIME="00:00:00", TRAIN_NO="K1902"),
            _tt_row(ARRIVETIME="00:00:00", LEFTTIME="05:24:00", TRAIN_NO="S902"),
            _tt_row(TRAIN_NO="E9502", EXPRESS_YN="D", INOUT_TAG="2", WEEK_TAG="2"),
        ]
    )
    stops = parse_timetable(raw)
    assert [s.minute for s in stops[:3]] == [5 * 60 + 20.5, 7 * 60 + 18, 5 * 60 + 24]
    assert [s.express for s in stops] == [False, False, False, True]
    last = stops[-1]
    assert (last.station, last.train, last.inout, last.weekday) == ("0150", "E9502", "2", False)
    assert stops[0].weekday is True


def test_timetable_rejects_a_row_without_any_time():
    raw = _tt_payload([_tt_row(ARRIVETIME="00:00:00", LEFTTIME="00:00:00")])
    with pytest.raises(ValueError):
        parse_timetable(raw)


def test_metro_coords_csv_in_cp949_is_parsed_with_normalized_line():
    header = [sources.COORD_LINE, sources.COORD_NAME, sources.COORD_LAT, sources.COORD_LNG]
    rows = parse_metro_coords(_csv(header, [["1", "서울역", "37.5546", "126.9706"]]))
    assert len(rows) == 1
    assert (rows[0].line, rows[0].name, rows[0].lat, rows[0].lng) == (
        "1",
        "서울역",
        37.5546,
        126.9706,
    )


def test_intervals_csv_parses_minutes_seconds_and_km():
    header = ["연번", sources.INTERVAL_LINE, sources.INTERVAL_NAME, sources.INTERVAL_TIME]
    header.append(sources.INTERVAL_KM)
    raw = _csv(
        header,
        [[1, "1", "서울역", "", ""], [2, "1", "시청", "1:30", "1.1"], [3, "2", "a", "2", "1"]],
        encoding="utf-8-sig",
    )
    rows = parse_intervals(raw)
    assert [(r.line, r.name, r.minutes, r.km) for r in rows] == [
        ("1", "서울역", None, None),  # 빈 칸 = 값 없음(노선 첫 역), 0분이 아니다
        ("1", "시청", 1.5, 1.1),
        ("2", "a", 2.0, 1.0),
    ]


@pytest.mark.parametrize(("time", "km"), [("", "1.1"), ("1:30", "")], ids=["no-time", "no-km"])
def test_intervals_reject_a_row_with_only_one_of_time_and_km(time, km):
    header = [sources.INTERVAL_LINE, sources.INTERVAL_NAME, sources.INTERVAL_TIME]
    raw = _csv([*header, sources.INTERVAL_KM], [["1", "시청", time, km]])
    with pytest.raises(ValueError, match="하나만"):
        parse_intervals(raw)


@pytest.mark.parametrize("bad_time", ["-1:00", "x", "1:75"])
def test_intervals_reject_bad_time(bad_time):
    header = [sources.INTERVAL_LINE, sources.INTERVAL_NAME, sources.INTERVAL_TIME]
    raw = _csv([*header, sources.INTERVAL_KM], [["1", "시청", bad_time, "1"]])
    with pytest.raises(ValueError):
        parse_intervals(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("서울역", "서울"), ("총신대입구(이수)", "총신대입구"), (" 시청 ", "시청"), ("역삼", "역삼")],
)
def test_normalize_name(raw, expected):
    assert normalize_name(raw) == expected


# 프런트 노선 id(노선 색·범례 키). 이 집합이 계약이다.
FRONTEND_IDS = {
    *map(str, range(1, 10)),
    *("신분당", "경의중앙", "공항철도", "수인분당", "경춘", "우이신설", "신림"),
}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("01호선", "1"),  # 시간표 LINE_NUM(확인함)
        ("1호선", "1"),  # 역사마스터 ROUTE(확인함)
        ("1", "1"),
        ("09호선", "9"),
        (" 9호선 ", "9"),
        ("신분당선", "신분당"),
        ("경의중앙선", "경의중앙"),
        ("경의선", "경의중앙"),
        ("중앙선", "경의중앙"),
        ("공항철도", "공항철도"),
        ("공항철도1호선", "공항철도"),
        ("수인분당선", "수인분당"),
        ("분당선", "수인분당"),
        ("수인선", "수인분당"),
        ("경춘선", "경춘"),
        ("우이신설선", "우이신설"),
        ("우이신설경전철", "우이신설"),
        ("신림선", "신림"),
        ("신림경전철", "신림"),
        ("서해선", "서해선"),  # 프런트에 없는 노선은 그대로 두고 빌드 보고에 남긴다
    ],
)
def test_normalize_line_returns_frontend_line_ids(raw, expected):
    assert normalize_line(raw) == expected


def test_frontend_line_ids_are_the_agreed_set_and_normalizing_is_idempotent():
    assert sources.FRONTEND_LINE_IDS == FRONTEND_IDS
    assert set(sources.LINE_ALIASES.values()) <= FRONTEND_IDS
    assert all(normalize_line(lid) == lid for lid in FRONTEND_IDS)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("경부선", "1"),
        ("경원선", "1"),
        ("경인선", "1"),
        ("장항선", "1"),
        ("일산선", "3"),
        ("과천선", "4"),
        ("안산선", "4"),
        ("진접선", "4"),
        ("7호선(인천)", "7"),
        ("별내선", "8"),
        ("9호선(연장)", "9"),
        ("신분당선(연장)", "신분당"),
        ("신분당선(연장2)", "신분당"),
    ],
)
def test_real_station_master_line_aliases(raw, expected):
    assert normalize_line(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("당고개", "불암산"),
        ("당고개역", "불암산"),
        ("불암산", "불암산"),
        ("뚝섬유원지", "자양"),
        ("뚝섬유원지역", "자양"),
        ("자양", "자양"),
    ],
)
def test_renamed_station_names(raw, expected):
    assert normalize_name(raw) == expected
