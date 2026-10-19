"""지번 정규화·건물 키(S6a, D2 결정: 같은 건물이 둘로 갈리거나 다른 건물이 합쳐지지 않게)."""

import pytest

from sari.data.jibun import (
    Jibun,
    JibunError,
    building_key,
    display_name,
    find_jibun,
    normalize_jibun,
    normalize_name,
    parse_lot_kind,
)

BEOP = "1111010100"

# ── 갈림: 표기만 다른 같은 건물 ─────────────────────────────


@pytest.mark.parametrize(
    ("main", "sub"),
    [
        ("0123", "0004"),
        ("123", "4"),
        (" 123 ", " 04 "),
        ("123-4", None),
        ("123-4", ""),
        ("123 - 4", ""),
        ("123-4", "0000"),
    ],
)
def test_one_building_written_differently_gets_one_jibun(main, sub):
    assert normalize_jibun(main, sub) == Jibun(False, 123, 4)


@pytest.mark.parametrize("sub", [None, "", "0", "0000", " 0 "])
def test_blank_and_zero_sub_numbers_are_the_same_lot(sub):
    assert normalize_jibun("0045", sub) == Jibun(False, 45, 0)


@pytest.mark.parametrize(("main", "san"), [("산12", False), ("산 12", False), ("12", True)])
def test_san_lot_comes_from_lot_kind_or_main_prefix(main, san):
    assert normalize_jibun(main, "3", san=san) == Jibun(True, 12, 3)


@pytest.mark.parametrize(
    ("value", "san"), [("1", False), ("대지", False), (" 1 ", False), ("2", True), ("산", True)]
)
def test_lot_kind_code_or_name(value, san):
    assert parse_lot_kind(value) is san


@pytest.mark.parametrize("value", ["3", "블럭", "", None])
def test_block_or_blank_lot_kind_is_rejected(value):
    with pytest.raises(JibunError) as exc:
        parse_lot_kind(value)
    assert exc.value.reason == "lot_kind"


@pytest.mark.parametrize(
    ("main", "sub", "reason"),
    [
        (None, None, "no_jibun"),
        ("", "", "no_jibun"),
        ("0", "0", "no_jibun"),
        ("0000", "", "no_jibun"),
        ("12a", "", "bad_jibun"),
        ("12", "x", "bad_jibun"),
        ("12345", "", "bad_jibun"),
        ("12", "10000", "bad_jibun"),
        ("1-2-3", "", "bad_jibun"),
        ("4-5", "6", "bad_jibun"),  # 본번에 부번이 붙었는데 부번 칸도 다르다
    ],
)
def test_unusable_jibun_is_rejected_with_a_reason(main, sub, reason):
    with pytest.raises(JibunError) as exc:
        normalize_jibun(main, sub)
    assert exc.value.reason == reason


# ── 합침: 비슷해 보이는 다른 건물 ───────────────────────────


def test_building_key_is_pnu_plus_type_code():
    assert building_key(BEOP, Jibun(False, 123, 4), "연립다세대") == "1111010100101230004-row"
    assert building_key(BEOP, Jibun(True, 7, 0), "아파트") == "1111010100200070000-apt"
    assert building_key(BEOP, Jibun(False, 1, 0), "오피스텔") == "1111010100100010000-off"


def test_lookalike_lots_stay_apart_in_the_key():
    # 자릿수를 채우지 않고 이으면 123-4·1234·12-34가 모두 "1234"가 된다. 산 123-4도 다른 땅이다.
    lots = [Jibun(False, 123, 4), Jibun(False, 1234, 0), Jibun(False, 12, 34), Jibun(True, 123, 4)]
    assert len({building_key(BEOP, j, "연립다세대") for j in lots}) == 4


def test_same_lot_in_another_dong_or_type_is_another_building():
    lot = Jibun(False, 123, 4)
    base = building_key(BEOP, lot, "아파트")
    assert base != building_key(BEOP, lot, "오피스텔")
    assert base != building_key("1111010200", lot, "아파트")


def test_detached_houses_have_no_building_key():
    with pytest.raises(ValueError, match="단독다가구"):
        building_key(BEOP, Jibun(False, 1, 0), "단독다가구")


# ── 자유 텍스트 속 지번(OA-15818 DADDR·APT_STDG_ADDR) ────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("857", Jibun(False, 857, 0)),
        ("20-2", Jibun(False, 20, 2)),
        ("서울시 노원구 월계2동 940번지", Jibun(False, 940, 0)),  # 2026-10-19 샘플 행 그대로
        ("서울특별시 성북구 정릉동 산87-12", Jibun(True, 87, 12)),
        ("산 5번지", Jibun(True, 5, 0)),
        ("123-4번지 외 2필지", Jibun(False, 123, 4)),
        ("１２３－４", Jibun(False, 123, 4)),
    ],
)
def test_find_jibun_in_free_text(text, expected):
    assert find_jibun(text) == expected


@pytest.mark.parametrize(
    "text", ["우리유앤미아파트", "송파파인타운13단지", "101동", "06234", "", "0"]
)
def test_text_without_a_lot_number_has_no_jibun(text):
    assert find_jibun(text) is None


# ── 표시 이름 ──────────────────────────────────────────────


def test_display_name_is_the_most_common_normalized_name():
    names = ["샘플빌라", " 샘플빌라 ", "샘플　빌라", "다른빌라", None]
    assert display_name(names, "신교동", Jibun(False, 45, 0), "연립다세대") == "샘플빌라"


def test_display_name_tie_takes_the_first_in_sort_order():
    assert (
        display_name(["나빌라", "가빌라"], "신교동", Jibun(False, 1, 0), "연립다세대") == "가빌라"
    )


@pytest.mark.parametrize("names", [["45", "(45)", "45번지", "0045", None, ""], []])
def test_jibun_or_missing_names_show_dong_jibun_and_type(names):
    assert (
        display_name(names, "신교동", Jibun(False, 45, 0), "연립다세대") == "신교동 45 연립다세대"
    )


def test_fallback_name_shows_san_and_sub_number():
    assert display_name([], "정릉동", Jibun(True, 87, 12), "아파트") == "정릉동 산87-12 아파트"


def test_normalize_name_folds_width_and_spaces():
    assert normalize_name("  ＡＢＣ　 빌라 ") == "ABC 빌라"
    assert normalize_name("   ") is None
    assert normalize_name(None) is None
