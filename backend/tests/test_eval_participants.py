"""S8b 참가자 원자료(익명 CSV) 형식과 검증기(계획서 3.2·3.4)."""

import csv
import io

import pytest

from sari.eval.participants import (
    COLUMNS,
    ORDERS,
    ParticipantDataError,
    expected_order,
    load_participants,
    parse_participants,
)


def _row(pid="P01", order=1, **over):
    row = {
        "participant_id": pid,
        "order": str(order),
        "a_minutes": "20.5",
        "b_minutes": "8",
        "a_choice_dong": "청룡동",
        "b_choice_dong": "낙성대동",
        "a_satisfaction": "3",
        "b_satisfaction": "4",
        **{f"sus_{i:02d}": "4" if i % 2 else "2" for i in range(1, 11)},
        "judge_deposit": "1",
        "judge_rent": "1",
        "judge_commute": "0",
        "judge_area": "1",
        "home_gu": "관악구",
        "home_dong": "청룡동",
        "commute_station": "서울대입구",
        "commute_minutes": "35",
        "commute_bus": "0",
    }
    row.update(over)
    return row


def _csv(rows, columns=COLUMNS):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(columns))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def test_a_valid_file_parses_into_participants():
    (p,) = parse_participants(_csv([_row()]))

    assert p.id == "P01"
    assert p.order == 1
    assert (p.a_minutes, p.b_minutes) == (20.5, 8.0)
    assert (p.a_satisfaction, p.b_satisfaction) == (3, 4)
    assert p.sus == (4, 2, 4, 2, 4, 2, 4, 2, 4, 2)
    assert p.judged == (True, True, False, True)
    assert (p.home_gu, p.home_dong, p.commute_station) == ("관악구", "청룡동", "서울대입구")
    assert (p.commute_minutes, p.commute_bus) == (35.0, False)


def test_the_schema_has_no_name_contact_or_address_column():
    lowered = " ".join(COLUMNS).lower()
    for word in ("name", "phone", "email", "address", "contact", "이름", "연락처", "주소"):
        assert word not in lowered


@pytest.mark.parametrize(
    "column",
    ["name", "이름", "성명", "phone", "전화번호", "연락처", "email", "이메일", "주소",
     "home_address", "birth", "생년월일", "kakao_id", "ip", "학번"],
)  # fmt: skip
def test_a_personal_data_column_is_refused_by_name(column):
    text = _csv([_row() | {column: "x"}], (*COLUMNS, column))

    with pytest.raises(ParticipantDataError, match="개인정보 열") as err:
        parse_participants(text)
    assert column in str(err.value)


def test_an_unknown_column_is_refused():
    with pytest.raises(ParticipantDataError, match="모르는 열.*memo"):
        parse_participants(_csv([_row() | {"memo": "x"}], (*COLUMNS, "memo")))


def test_a_missing_column_is_refused():
    columns = [c for c in COLUMNS if c != "sus_10"]
    rows = [{k: v for k, v in _row().items() if k != "sus_10"}]

    with pytest.raises(ParticipantDataError, match="없는 열.*sus_10"):
        parse_participants(_csv(rows, columns))


def test_participant_ids_are_numbers_not_names_and_unique():
    for bad in ("김철수", "P00", "P001", "p01"):
        with pytest.raises(ParticipantDataError, match="참가자 번호"):
            parse_participants(_csv([_row(pid=bad)]))
    with pytest.raises(ParticipantDataError, match="중복"):
        parse_participants(_csv([_row(), _row()]))


@pytest.mark.parametrize(
    ("column", "value", "message"),
    [
        ("order", "5", "order"),
        ("a_minutes", "0", "a_minutes"),
        ("b_minutes", "abc", "b_minutes"),
        ("a_satisfaction", "6", "a_satisfaction"),
        ("sus_03", "0", "sus_03"),
        ("judge_area", "예", "judge_area"),
        ("commute_bus", "2", "commute_bus"),
        ("commute_minutes", "-3", "commute_minutes"),
    ],
)
def test_out_of_range_values_are_refused_with_row_and_column(column, value, message):
    with pytest.raises(ParticipantDataError, match=f"2행.*{message}"):
        parse_participants(_csv([_row(**{column: value})]))


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("home_dong", "관악구 청룡동 123-4"),  # 주소 → 행정동 이름만
        ("home_dong", "봉천로 12"),
        ("home_gu", "관악"),
        ("commute_station", "관악로 1"),
        ("commute_station", "서울대학교 301동 201호"),
        ("a_choice_dong", "청룡동 101번지"),
    ],
)
def test_addresses_are_refused_where_only_a_dong_or_station_name_is_allowed(column, value):
    with pytest.raises(ParticipantDataError, match=column) as err:
        parse_participants(_csv([_row(**{column: value})]))
    assert value not in str(err.value)  # 오류 메시지가 받은 값을 되풀이하지 않는다


@pytest.mark.parametrize("value", ["010-1234-5678", "01012345678", "a.b@example.com"])
def test_a_phone_number_or_email_in_any_cell_is_refused_without_echoing_it(value):
    with pytest.raises(ParticipantDataError, match="연락처") as err:
        parse_participants(_csv([_row(b_choice_dong=value)]))
    assert value not in str(err.value)


def test_long_decimals_in_number_columns_are_not_mistaken_for_phone_numbers():
    (p,) = parse_participants(_csv([_row(a_minutes="7.333333333", commute_minutes="35.25")]))

    assert p.a_minutes == pytest.approx(7.333333333)


def test_a_phone_number_in_a_number_column_is_refused_without_echoing_it():
    with pytest.raises(ParticipantDataError, match="a_minutes") as err:
        parse_participants(_csv([_row(a_minutes="010-1234-5678")]))
    assert "1234" not in str(err.value)


def test_the_home_block_is_all_or_nothing():
    empty = {k: "" for k in ("home_gu", "home_dong", "commute_station", "commute_minutes")}
    (p,) = parse_participants(_csv([_row(**empty, commute_bus="")]))
    assert p.commute_minutes is None and p.home_dong is None

    with pytest.raises(ParticipantDataError, match="함께"):
        parse_participants(_csv([_row(commute_minutes="")]))


def test_an_empty_file_is_refused():
    with pytest.raises(ParticipantDataError, match="참가자가 없다"):
        parse_participants(_csv([]))
    with pytest.raises(ParticipantDataError, match="머리글"):
        parse_participants("")


def test_all_problems_are_reported_at_once():
    text = _csv([_row(order="9"), _row(pid="P02", order=2, a_satisfaction="0")])

    with pytest.raises(ParticipantDataError) as err:
        parse_participants(text)
    assert len(err.value.problems) == 2


def test_load_reads_utf8_with_bom(tmp_path):
    path = tmp_path / "participants.csv"
    path.write_text(_csv([_row()]), encoding="utf-8-sig")

    assert load_participants(path)[0].id == "P01"


def test_orders_follow_the_protocol_rotation_by_participant_number():
    assert ORDERS == {
        1: (("T1", "A"), ("T2", "B")),
        2: (("T1", "B"), ("T2", "A")),
        3: (("T2", "A"), ("T1", "B")),
        4: (("T2", "B"), ("T1", "A")),
    }
    assert [expected_order(f"P{n:02d}") for n in range(1, 10)] == [1, 2, 3, 4, 1, 2, 3, 4, 1]


def test_duplicate_columns_and_rows_with_extra_cells_are_refused():
    header = ",".join(COLUMNS)
    with pytest.raises(ParticipantDataError, match="같은 이름의 열"):
        parse_participants(f"{header},order\n")
    line = ",".join(_row().values())
    with pytest.raises(ParticipantDataError, match="2행: 칸 수"):
        parse_participants(f"{header}\n{line},남는칸\n")


# ── 보안 리뷰 반영 ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("home_dong", "종로1·2·3·4가동"),
        ("home_dong", "신길3동"),
        ("home_dong", "상계3·4동"),
        ("commute_station", "종로3가"),
        ("commute_station", "을지로3가"),
        ("commute_station", "4·19민주묘지"),
        ("commute_station", "청량리(서울시립대입구)"),
        ("a_choice_dong", "종로5·6가동"),
    ],
)
def test_real_dong_and_station_names_with_digits_are_accepted(column, value):
    (p,) = parse_participants(_csv([_row(**{column: value})]))

    assert getattr(p, column) == value


def test_the_hangul_middle_dot_is_normalized():
    (p,) = parse_participants(_csv([_row(home_dong="종로1ㆍ2ㆍ3ㆍ4가동")]))

    assert p.home_dong == "종로1·2·3·4가동"


@pytest.mark.parametrize(
    "value", ["010 - 1234 - 5678", "(010)1234 5678", "82 1012345678", "1012345678"]
)
def test_phone_numbers_in_other_formats_are_refused(value):
    with pytest.raises(ParticipantDataError, match="연락처") as err:
        parse_participants(_csv([_row(commute_station=value)]))
    assert value not in str(err.value)


@pytest.mark.parametrize("value", ["역삼동 823", "역삼동 래미안 101동", "Kim Minsu"])
def test_chosen_dongs_are_dong_names_only(value):
    with pytest.raises(ParticipantDataError, match="a_choice_dong"):
        parse_participants(_csv([_row(a_choice_dong=value)]))


def test_unknown_headers_that_look_personal_are_not_echoed():
    with pytest.raises(ParticipantDataError, match="모르는 열") as err:
        parse_participants("participant_id,홍길동 010-1234-5678\n")
    assert "010" not in str(err.value) and "홍길동" not in str(err.value)
    assert "2번째 열" in str(err.value)


def test_a_cp949_file_gives_a_clear_error(tmp_path):
    path = tmp_path / "p.csv"
    path.write_bytes(_csv([_row()]).encode("cp949"))

    with pytest.raises(ParticipantDataError, match="UTF-8"):
        load_participants(path)
