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

CANDIDATES = {
    "a": (("관악구", "청룡동", "1"), ("관악구", "낙성대동", "1"), ("동작구", "사당1동", "0")),
    "b": (("관악구", "서원동", "1"), ("관악구", "청룡동", "1"), ("서초구", "서초2동", "1")),
}


def _row(pid="P01", order=1, **over):
    row = {"participant_id": pid, "order": str(order)}
    for tool, minutes, satisfaction in (("a", "14.5", "3"), ("b", "8", "4")):
        row |= {f"{tool}_minutes": minutes, f"{tool}_completed": "1"}
        for i, (gu, dong, judged) in enumerate(CANDIDATES[tool], start=1):
            row |= {
                f"{tool}_cand{i}_gu": gu,
                f"{tool}_cand{i}_dong": dong,
                f"{tool}_cand{i}_self": judged,
            }
        row[f"{tool}_satisfaction"] = satisfaction
    # K3 사용한 앱 수(도구마다), K9 빈 결과 회복(서비스 과제만): 빈 결과가 없던 기본 줄
    row |= {"a_apps": "3", "b_apps": "1", "b_empty": "0", "b_relax_path": "", "b_recovered": ""}
    row |= {f"sus_{i:02d}": "4" if i % 2 else "2" for i in range(1, 11)}
    row |= {
        "home_gu": "관악구",
        "home_dong": "청룡동",
        "commute_station": "서울대입구",
        "commute_minutes": "35",
        "commute_bus": "0",
    }
    row.update(over)
    return row


def _blank(tool, i):
    """후보 칸 하나를 비운다(못 고른 칸)."""
    return {f"{tool}_cand{i}_{part}": "" for part in ("gu", "dong", "self")}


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
    assert (p.a_minutes, p.b_minutes) == (14.5, 8.0)
    assert (p.a_completed, p.b_completed) == (True, True)
    assert p.a_candidates == (("관악구", "청룡동"), ("관악구", "낙성대동"), ("동작구", "사당1동"))
    assert p.a_self == (True, True, False) and p.b_self == (True, True, True)
    assert (p.a_satisfaction, p.b_satisfaction) == (3, 4)
    assert (p.a_apps, p.b_apps) == (3, 1)
    assert (p.b_empty, p.b_relax_path, p.b_recovered) == (False, None, None)
    assert p.sus == (4, 2, 4, 2, 4, 2, 4, 2, 4, 2)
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
        ("b_minutes", "15.5", "b_minutes"),  # 과제 시간 제한 15분(#56)
        ("a_completed", "2", "a_completed"),
        ("a_satisfaction", "6", "a_satisfaction"),
        ("a_apps", "0", "a_apps"),  # K3: 1~10개
        ("b_apps", "11", "b_apps"),
        ("b_apps", "", "b_apps"),  # 두 도구 모두 해 본 과제라 비울 수 없다
        ("sus_03", "0", "sus_03"),
        ("a_cand1_self", "예", "a_cand1_self"),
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
        ("a_cand1_dong", "청룡동 101번지"),
        ("b_cand2_gu", "관악"),
    ],
)
def test_addresses_are_refused_where_only_a_dong_or_station_name_is_allowed(column, value):
    with pytest.raises(ParticipantDataError, match=column) as err:
        parse_participants(_csv([_row(**{column: value})]))
    assert value not in str(err.value)  # 오류 메시지가 받은 값을 되풀이하지 않는다


@pytest.mark.parametrize("value", ["010-1234-5678", "01012345678", "a.b@example.com"])
def test_a_phone_number_or_email_in_any_cell_is_refused_without_echoing_it(value):
    with pytest.raises(ParticipantDataError, match="연락처") as err:
        parse_participants(_csv([_row(b_cand1_dong=value)]))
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
        ("a_cand1_dong", "종로5·6가동"),
    ],
)
def test_real_dong_and_station_names_with_digits_are_accepted(column, value):
    (p,) = parse_participants(_csv([_row(**{column: value})]))

    got = p.a_candidates[0][1] if column == "a_cand1_dong" else getattr(p, column)
    assert got == value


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


@pytest.mark.parametrize("value", ["역삼동 823", "역삼동 래미안 101동", "Kim Minsu", "종로1가"])
def test_candidates_are_administrative_dong_names_only(value):
    # 판정 스크립트가 (구, 행정동)으로 동을 찾는다. 법정동(…가)·주소·이름은 받지 않는다.
    with pytest.raises(ParticipantDataError, match="a_cand2_dong"):
        parse_participants(_csv([_row(a_cand2_dong=value)]))


# ── 후보 동네 3곳·15분 제한(#56) ─────────────────────────────


def test_an_unfinished_task_is_recorded_at_the_time_limit_with_blank_slots():
    # 15분 안에 3곳을 다 못 고르면 미완료(0), 시간은 15분, 못 고른 칸은 비운다(실패로 센다).
    (p,) = parse_participants(
        _csv([_row(a_completed="0", a_minutes="15", **_blank("a", 2), **_blank("a", 3))])
    )

    assert (p.a_completed, p.a_minutes) == (False, 15.0)
    assert p.a_candidates == (("관악구", "청룡동"), None, None)
    assert p.a_self == (True, None, None)


def test_an_unfinished_task_must_be_recorded_at_the_limit():
    with pytest.raises(ParticipantDataError, match="2행 a_minutes.*15"):
        parse_participants(_csv([_row(a_completed="0", a_minutes="12")]))


def test_a_finished_task_needs_three_candidates():
    with pytest.raises(ParticipantDataError, match="2행 b_completed.*3곳"):
        parse_participants(_csv([_row(**_blank("b", 3))]))


@pytest.mark.parametrize(
    "over",
    [{"a_cand2_self": ""}, {"a_cand2_gu": ""}, {"a_cand2_dong": "", "a_cand2_self": ""}],
)
def test_a_candidate_slot_is_all_or_nothing(over):
    with pytest.raises(ParticipantDataError, match="2행 a_cand2"):
        parse_participants(_csv([_row(a_completed="0", a_minutes="15", **over)]))


def test_the_same_dong_cannot_be_chosen_twice_in_one_task():
    with pytest.raises(ParticipantDataError, match="2행 b_cand.*같은 동"):
        parse_participants(_csv([_row(b_cand3_gu="관악구", b_cand3_dong="서원동")]))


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


def test_a_task_marked_incomplete_cannot_have_all_three_candidates():
    with pytest.raises(ParticipantDataError, match="a_completed"):
        parse_participants(_csv([_row(a_completed="0", a_minutes="15")]))


def test_a_completed_task_may_take_exactly_the_time_limit():
    assert parse_participants(_csv([_row(a_minutes="15")]))[0].a_minutes == 15.0


# ── K3 사용한 앱 수·K9 빈 결과 회복(계획서 1장, 3.2) ─────────


def test_an_empty_result_with_a_chip_or_manual_recovery_parses():
    rows = [
        _row("P01", b_empty="1", b_relax_path="chip", b_recovered="1"),
        _row("P02", 2, b_empty="1", b_relax_path="manual", b_recovered="0"),
    ]

    chip, manual = parse_participants(_csv(rows))

    assert (chip.b_empty, chip.b_relax_path, chip.b_recovered) == (True, "chip", True)
    assert (manual.b_empty, manual.b_relax_path, manual.b_recovered) == (True, "manual", False)


def test_an_empty_result_with_no_relaxation_attempt_parses_as_not_recovered():
    row = _row(b_empty="1", b_relax_path="none", b_recovered="0")  # 시간 초과·포기

    (person,) = parse_participants(_csv([row]))

    assert (person.b_empty, person.b_relax_path, person.b_recovered) == (True, "none", False)


@pytest.mark.parametrize(
    ("over", "column"),
    [
        ({"b_empty": "2"}, "b_empty"),
        ({"b_empty": ""}, "b_empty"),  # 빈 결과가 없었으면 0이라고 적는다
        ({"b_relax_path": "chip"}, "b_relax_path"),  # b_empty=0이면 비운다
        ({"b_recovered": "1"}, "b_recovered"),
        ({"b_recovered": "0"}, "b_recovered"),  # 0도 비워야 한다(회복 안 함과 구분)
        ({"b_empty": "1", "b_recovered": "1"}, "b_relax_path"),  # 경로가 없다
        ({"b_empty": "1", "b_relax_path": "chip"}, "b_recovered"),  # 회복 여부가 없다
        ({"b_empty": "1", "b_relax_path": "칩", "b_recovered": "1"}, "b_relax_path"),
        ({"b_empty": "1", "b_relax_path": "manual", "b_recovered": "2"}, "b_recovered"),
        ({"b_empty": "1", "b_relax_path": "none", "b_recovered": "1"}, "b_recovered"),  # 안 넓혔다
        ({"b_empty": "1", "b_relax_path": "", "b_recovered": "0"}, "b_relax_path"),  # 빈칸≠none
    ],
)
def test_k9_columns_must_agree_with_b_empty(over, column):
    with pytest.raises(ParticipantDataError, match=f"2행 {column}"):
        parse_participants(_csv([_row(**over)]))


def test_a_malformed_b_empty_gives_one_error_not_two_misleading_ones():
    row = _row(b_empty="2", b_relax_path="chip", b_recovered="1")

    with pytest.raises(ParticipantDataError) as err:
        parse_participants(_csv([row]))

    assert len(err.value.problems) == 1 and "b_empty" in err.value.problems[0]


def test_a_bad_relax_path_is_not_echoed_in_the_error():
    row = _row(b_empty="1", b_relax_path="010-1234-5678", b_recovered="1")

    with pytest.raises(ParticipantDataError) as err:
        parse_participants(_csv([row]))

    assert "010" not in str(err.value)
