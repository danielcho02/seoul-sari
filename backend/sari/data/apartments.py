"""서울시 공동주택 아파트 정보(OA-15818, 서비스 OpenAptInfo) 해석·적재 (S6a, D1-E).

공공누리 1유형이라 좌표를 저장해도 된다(D1 결정). 아파트 건물 후보에 좌표를 붙이는 데만 쓴다.
세대수(TNOHSH)는 D3 결정(MVP에서 생략)에 따라 저장하지 않는다.

필드 이름은 2026-10-19 샘플 API(/sample/json/OpenAptInfo/1/5/, list_total_count 2894)로
확인했다. 샘플 5행 모두 APT_STDG_ADDR(법정동 주소)가 비었고, 지번은 DADDR에 857·20-2·
"서울시 노원구 월계2동 940번지" 꼴로 있거나 단지 이름만 있었다(→ no_jibun).
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

from sari.data.jibun import Jibun, find_jibun

API_KEY = "OpenAptInfo"
SOURCE = "seoul-apt"
F_CODE, F_NAME = "APT_CD", "APT_NM"
F_STDG_ADDR = "APT_STDG_ADDR"  # 법정동 주소(샘플에서는 비어 있었다)
F_SGG, F_EMD = "SGG_ADDR", "EMD_ADDR"  # 자치구 이름, 법정동 이름
F_DETAIL = "DADDR"  # 상세주소: 지번 또는 단지 이름
F_LON, F_LAT = "XCRD", "YCRD"  # WGS84 경도·위도(문자열)
F_IN_USE = "USE_YN"
# 읽는 필드는 모두 키로 있어야 한다. 키가 없으면 빈 값이 아니라 필드 이름이 바뀐 것이다.
REQUIRED_FIELDS = (F_CODE, F_NAME, F_STDG_ADDR, F_SGG, F_EMD, F_DETAIL, F_LON, F_LAT, F_IN_USE)


@dataclass(frozen=True)
class Complex:
    apt_cd: str
    name: str
    sgg: str
    emd: str
    address: str  # 지번을 찾은 원문(APT_STDG_ADDR, 거기 없으면 DADDR)
    jibun: Jibun | None
    lon: float | None
    lat: float | None
    # ok | inactive | bad_coord | no_jibun. 법정동 이름(unknown_dong)과 서울 경계는 적재 때 본다.
    status: str


def _text(raw: Mapping[str, object], key: str) -> str:
    value = raw.get(key)
    return "" if value is None else str(value).strip()


def _coord(raw: Mapping[str, object], key: str) -> float | None:
    try:
        value = float(_text(raw, key))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse_complex(raw: Mapping[str, object]) -> Complex:
    """원본 한 행 → Complex. 읽는 필드의 키가 없으면 ValueError."""
    missing = [k for k in REQUIRED_FIELDS if k not in raw]
    if missing:
        raise ValueError(f"응답에 필드가 없다: {missing}")
    address = _text(raw, F_STDG_ADDR)
    jibun = find_jibun(address)
    if jibun is None:
        address = _text(raw, F_DETAIL)
        jibun = find_jibun(address)
    lon, lat = _coord(raw, F_LON), _coord(raw, F_LAT)
    if lon is None or lat is None:
        lon = lat = None
    if _text(raw, F_IN_USE) != "Y":
        status = "inactive"
    elif lon is None:
        status = "bad_coord"
    elif jibun is None:
        status = "no_jibun"
    else:
        status = "ok"
    return Complex(
        apt_cd=_text(raw, F_CODE),
        name=_text(raw, F_NAME),
        sgg=_text(raw, F_SGG),
        emd=_text(raw, F_EMD),
        address=address,
        jibun=jibun,
        lon=lon,
        lat=lat,
        status=status,
    )
