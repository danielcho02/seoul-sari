"""지번 정규화와 건물 키 (S6a, docs/plan.md D2 결정).

건물 키 = PNU 19자리(법정동코드 10 + 필지구분 1(1 일반, 2 산) + 본번 4 + 부번 4) + '-' + 유형 코드.
표기만 다른 같은 건물(0123·123, 부번 ''·0·0000, 본번 칸의 123-4)은 한 키가 되고, 이으면 같아
보이는 다른 건물(123-4·1234·12-34, 산 123-4)은 자릿수를 채워 갈라 둔다.
순수 함수만 둔다. 적재는 sari.data.buildings가 맡는다.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

# 건물 후보 유형(D2-B). 단독다가구는 지번이 없어 동 단위로만 쓴다(데이터 규칙 4).
TYPE_CODES = {"아파트": "apt", "오피스텔": "off", "연립다세대": "row"}
MAX_LOT_NO = 9999  # PNU의 본번·부번은 4자리

# 지번구분(OA-21276 LOTNO_SE): 1 대지, 2 산. 3 블럭 등은 번호 체계가 달라 쓰지 않는다.
_LOT_KINDS = {"1": False, "대지": False, "2": True, "산": True}
_DIGITS = re.compile(r"^\d+$")
# 자유 텍스트 속 지번 덩어리("산 12-3", "940번지"). 앞뒤에 글자·숫자·'-'가 붙으면(월계2동, 13단지,
# 우편번호 06234) 지번이 아니다.
_IN_TEXT = re.compile(r"(?<![\w-])(산\s*)?(\d{1,4})(?:\s*-\s*(\d{1,4}))?(?:\s*번지)?(?![\w-])")
# 건물 이름이 지번뿐인 경우(연립다세대 약 49%, 사전 조사): "45", "(45)", "산12-3번지"
_JIBUN_NAME = re.compile(r"^\(?(산\s*)?\d+(\s*-\s*\d+)?(\s*번지)?\)?$")


class JibunError(ValueError):
    """지번을 건물 키로 쓸 수 없다. reason: no_jibun | bad_jibun | lot_kind"""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(f"[{reason}] {message}")
        self.reason = reason


@dataclass(frozen=True)
class Jibun:
    san: bool
    main: int
    sub: int

    @property
    def text(self) -> str:
        """표시용: 857, 20-2, 산87-12"""
        return f"{'산' if self.san else ''}{self.main}{f'-{self.sub}' if self.sub else ''}"


def parse_lot_kind(value: str | None) -> bool:
    """지번구분 코드·이름 → 산 여부. 모르는 값이면 JibunError(lot_kind)."""
    kind = (value or "").strip()
    if kind not in _LOT_KINDS:
        raise JibunError("lot_kind", f"지번구분을 모른다: {value!r}")
    return _LOT_KINDS[kind]


def _number(text: str, what: str) -> int:
    if not _DIGITS.match(text):
        raise JibunError("bad_jibun", f"{what}이 숫자가 아니다: {text!r}")
    value = int(text)
    if value > MAX_LOT_NO:
        raise JibunError("bad_jibun", f"{what}이 4자리를 넘는다: {text!r}")
    return value


def normalize_jibun(main: str | None, sub: str | None, *, san: bool = False) -> Jibun:
    """본번·부번 칸 → Jibun. 본번 칸의 '산12'·'123-4'도 받는다. 쓸 수 없으면 JibunError."""
    main_text, sub_text = (main or "").strip(), (sub or "").strip()
    if main_text.startswith("산"):
        san, main_text = True, main_text[1:].strip()
    if "-" in main_text:
        if sub_text.strip("0"):  # 부번이 두 칸에 다르게 있으면 어느 쪽이 맞는지 모른다
            raise JibunError("bad_jibun", f"부번이 두 번 있다: {main!r}, {sub!r}")
        head, _, tail = main_text.partition("-")
        main_text, sub_text = head.strip(), tail.strip()
    if not main_text.strip("0"):
        raise JibunError("no_jibun", f"본번이 없다: {main!r}")
    return Jibun(san, _number(main_text, "본번"), _number(sub_text, "부번") if sub_text else 0)


def find_jibun(text: str | None) -> Jibun | None:
    """주소·상세주소 같은 자유 텍스트의 첫 지번(대표 지번이 앞에 온다). 없으면 None."""
    for m in _IN_TEXT.finditer(unicodedata.normalize("NFKC", text or "")):
        if int(m.group(2)):
            return Jibun(bool(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
    return None


def building_key(beop_cd10: str, jibun: Jibun, housing_type: str) -> str:
    if housing_type not in TYPE_CODES:
        raise ValueError(f"건물 후보 유형이 아니다: {housing_type!r}")
    lot = f"{2 if jibun.san else 1}{jibun.main:04d}{jibun.sub:04d}"
    return f"{beop_cd10}{lot}-{TYPE_CODES[housing_type]}"


def normalize_name(name: str | None) -> str | None:
    """NFKC(전각 → 반각) 뒤 공백을 하나로 줄인다. 비면 None."""
    return " ".join(unicodedata.normalize("NFKC", name or "").split()) or None


def display_name(
    names: Iterable[str | None], beop_name: str, jibun: Jibun, housing_type: str
) -> str:
    """가장 많이 쓴 정규화 이름(같으면 정렬 순서가 앞선 것, 재적재해도 같다).

    이름이 없거나 모두 지번뿐이면 "<법정동> <지번> <유형>"이다.
    """
    counts = Counter(n for n in map(normalize_name, names) if n and not _JIBUN_NAME.match(n))
    if counts:
        return min(counts, key=lambda n: (-counts[n], n))
    return f"{beop_name} {jibun.text} {housing_type}"
