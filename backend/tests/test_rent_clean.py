from datetime import date
from decimal import Decimal

from sari.data.rent_clean import clean_rows, natural_key


def raw_row(**overrides: str) -> dict:
    """OA-21276 tbLnOpendataRentV 한 행 모양의 합성 데이터."""
    row = {
        "RCPT_YR": "2026",
        "CGG_CD": "11620",
        "CGG_NM": "관악구",
        "STDG_CD": "10200",
        "STDG_NM": "신림동",
        "LOTNO_SE": "1",
        "LOTNO_SE_NM": "대지",
        "MNO": "0123",
        "SNO": "0004",
        "FLR": "3",
        "CTRT_DAY": "20260512",
        "RENT_SE": "월세",
        "RENT_AREA": "23.14",
        "GRFE": "1000",
        "RTFE": "55",
        "BLDG_NM": "샘플빌라",
        "ARCH_YR": "2015",
        "BLDG_USG": "연립다세대",
        "CTRT_PRD": "26.05~28.05",
        "NEW_UPDT_YN": "신규",
        "CTRT_UPDT_USE_YN": "",
        "BFR_GRFE": "",
        "BFR_RTFE": "",
    }
    return row | overrides


START, END = date(2026, 5, 1), date(2026, 5, 31)


def test_renewal_contracts_are_excluded():
    rows, report = clean_rows([raw_row(), raw_row(NEW_UPDT_YN="갱신", RTFE="50")], START, END)

    assert [r.rent_man for r in rows] == [55]
    assert report.renewal == 1


def test_blank_new_flag_is_excluded_by_default_and_share_reported():
    raws = [raw_row(), raw_row(NEW_UPDT_YN="", RTFE="40"), raw_row(NEW_UPDT_YN=" ", RTFE="41")]

    rows, report = clean_rows(raws, START, END)

    assert len(rows) == 1
    assert report.blank_flag == 2
    assert report.blank_share == 2 / 3


def test_blank_new_flag_can_be_included():
    rows, _ = clean_rows([raw_row(NEW_UPDT_YN="")], START, END, include_blank_flag=True)

    assert len(rows) == 1
    assert rows[0].new_renewal is None


def test_exact_duplicates_are_dropped():
    rows, report = clean_rows([raw_row(), raw_row(), raw_row(FLR="4")], START, END)

    assert len(rows) == 2
    assert report.duplicate == 1
    assert len({r.natural_key for r in rows}) == 2


def test_period_filter_uses_contract_date_not_receipt_year():
    raws = [
        raw_row(CTRT_DAY="20260430", RCPT_YR="2026"),
        raw_row(CTRT_DAY="20260501"),
        raw_row(CTRT_DAY="20260531", RCPT_YR="2025"),
        raw_row(CTRT_DAY="20260601"),
    ]

    rows, report = clean_rows(raws, START, END)

    assert [r.contract_date for r in rows] == [date(2026, 5, 1), date(2026, 5, 31)]
    assert report.out_of_period == 2


def test_commas_in_amounts_are_stripped():
    rows, _ = clean_rows([raw_row(GRFE="12,000", RTFE=" 1,050 ")], START, END)

    assert (rows[0].deposit_man, rows[0].rent_man) == (12000, 1050)


def test_jeonse_and_wolse_are_split_by_zero_rent():
    rows, _ = clean_rows([raw_row(), raw_row(RENT_SE="전세", GRFE="25,000", RTFE="0")], START, END)

    assert [r.rent_kind for r in rows] == ["wolse", "jeonse"]


def test_detached_houses_ignore_jibun():
    raws = [raw_row(BLDG_USG="단독다가구", MNO="0123", SNO="0004"), raw_row()]

    rows, _ = clean_rows(raws, START, END)

    assert (rows[0].jibun_main, rows[0].jibun_sub) == (None, None)
    assert (rows[1].jibun_main, rows[1].jibun_sub) == ("0123", "0004")


def test_beop_code_and_area_band():
    raws = [
        raw_row(RENT_AREA=a, FLR=str(i)) for i, a in enumerate(["33.00", "33.01", "60", "60.5"])
    ]

    rows, _ = clean_rows(raws, START, END)

    assert {r.beop_cd10 for r in rows} == {"1162010200"}
    assert [r.area_band for r in rows] == ["le33", "33to60", "33to60", "gt60"]


def test_malformed_rows_are_counted_not_loaded():
    raws = [
        raw_row(GRFE="abc"),
        raw_row(BLDG_USG="상가"),
        raw_row(CGG_CD="41135"),
        raw_row(RENT_AREA="0"),
        raw_row(CTRT_DAY=""),
        raw_row(),
    ]

    rows, report = clean_rows(raws, START, END)

    assert len(rows) == 1
    assert report.invalid == 5
    assert report.total == 6


def test_non_finite_or_overflowing_numbers_are_invalid_rows():
    raws = [
        raw_row(RENT_AREA="NaN"),
        raw_row(RENT_AREA="abc"),
        raw_row(RENT_AREA="Infinity"),
        raw_row(RENT_AREA="1e7"),
        raw_row(RENT_AREA="10000"),
        raw_row(RTFE="99999999999"),
        raw_row(GRFE="2147483648"),
        raw_row(RENT_AREA="9999.99", RTFE="2147483647"),
    ]

    rows, report = clean_rows(raws, START, END)

    assert [(r.area_m2, r.rent_man) for r in rows] == [(Decimal("9999.99"), 2147483647)]
    assert report.invalid == 7


def test_floor_and_build_year_parse_leniently():
    raws = [
        raw_row(FLR="2.0", ARCH_YR="2015.0"),
        raw_row(FLR="B1", ARCH_YR="미상"),
        raw_row(FLR="nan", ARCH_YR="1e20"),
    ]

    rows, report = clean_rows(raws, START, END)

    assert [(r.floor, r.build_year) for r in rows] == [(2, 2015), (None, None), (None, None)]
    assert report.invalid == 0


def test_unknown_new_flag_is_counted_separately_from_renewal():
    rows, report = clean_rows([raw_row(NEW_UPDT_YN="기타"), raw_row(FLR="9")], START, END)

    assert len(rows) == 1
    assert (report.renewal, report.unknown_flag) == (0, 1)


def test_missing_field_is_invalid_not_blank():
    # 응답 필드 이름이 바뀌어 키가 없으면 빈 값이 아니라 형식 오류로 센다.
    raw = raw_row()
    del raw["NEW_UPDT_YN"]

    rows, report = clean_rows([raw], START, END)

    assert rows == []
    assert (report.invalid, report.blank_flag) == (1, 0)


def test_dedupe_ignores_non_business_fields_like_receipt_year():
    raws = [raw_row(RCPT_YR="2026"), raw_row(RCPT_YR="2025", CTRT_PRD="")]

    rows, report = clean_rows(raws, START, END)

    assert len(rows) == 1
    assert report.duplicate == 1


def test_dedupe_key_uses_parsed_values_not_raw_text():
    # 같은 계약이 표기만 달리 재신고되면(콤마·소수점 0·날짜 구분자·층 "3.0") 한 번만 남긴다.
    same = raw_row(GRFE="1,000", RENT_AREA="23.140", CTRT_DAY="2026-05-12", FLR="3.0")
    raws = [raw_row(), same, raw_row(GRFE="1001"), raw_row(FLR="B1"), raw_row(FLR="B2")]

    rows, report = clean_rows(raws, START, END)

    assert len(rows) == 4  # 원본, 보증금 다른 계약, 못 읽는 층 2개(원문으로 구분)
    assert report.duplicate == 1
    # S6a는 원본 행에서 natural_key를 다시 만들어 DB 키와 맞춘다. 형식 오류 행에서도 터지지 않는다.
    assert natural_key(same) == natural_key(raw_row()) == rows[0].natural_key
    assert len(natural_key(raw_row(BLDG_USG="상가"))) == 64
