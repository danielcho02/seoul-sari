"""서울시 공동주택 아파트 정보(OA-15818, OpenAptInfo) 행 해석·적재 (S6a, D1-E)."""

import pytest
from s6a_fixtures import apt_row

from sari.data.apartments import parse_complex
from sari.data.jibun import Jibun

# ── 행 해석(순수) ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("daddr", "jibun"),
    [
        ("857", Jibun(False, 857, 0)),
        ("20-2", Jibun(False, 20, 2)),
        ("서울시 노원구 월계2동 940번지", Jibun(False, 940, 0)),
    ],
)
def test_jibun_comes_from_detail_address_in_its_real_shapes(daddr, jibun):
    c = parse_complex(apt_row(DADDR=daddr))

    assert (c.jibun, c.status) == (jibun, "ok")
    assert (c.apt_cd, c.name, c.sgg, c.emd) == (
        "A13876112",
        "송파파인타운13단지",
        "송파구",
        "장지동",
    )
    assert (c.lon, c.lat) == (127.1291789, 37.4768967)


def test_legal_dong_address_is_used_when_filled():
    c = parse_complex(apt_row(APT_STDG_ADDR="서울특별시 송파구 장지동 860", DADDR="857"))

    assert c.jibun == Jibun(False, 860, 0)
    assert c.address == "서울특별시 송파구 장지동 860"


def test_name_only_detail_address_has_no_jibun():
    # 샘플 1번 행처럼 DADDR에 단지 이름만 있으면 지번으로 맞출 수 없다(도로명 → 지번은 지오코더 몫).
    c = parse_complex(apt_row(DADDR="우리유앤미아파트"))

    assert (c.jibun, c.status) == (None, "no_jibun")


@pytest.mark.parametrize(
    ("x", "y"), [("", "37.5"), ("abc", "37.5"), ("127.0", "NaN"), ("inf", "37.5")]
)
def test_unreadable_coordinates_are_bad(x, y):
    c = parse_complex(apt_row(XCRD=x, YCRD=y))

    assert (c.lon, c.lat, c.status) == (None, None, "bad_coord")


def test_complex_not_in_use_is_inactive_before_anything_else():
    c = parse_complex(apt_row(USE_YN="N", XCRD="", DADDR="우리유앤미아파트"))

    assert c.status == "inactive"


def test_renamed_field_is_an_error_not_a_blank():
    raw = apt_row()
    del raw["DADDR"]

    with pytest.raises(ValueError, match="DADDR"):
        parse_complex(raw)
