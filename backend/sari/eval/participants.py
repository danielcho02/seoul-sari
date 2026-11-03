"""S8b 참가자 테스트 원자료: 익명 CSV 형식과 검증기(docs/eval/kpi-protocol.md 3.2·3.4).

한 줄 = 참가자 한 명. 정해 둔 열만 받는다(모르는 열은 거부). 이름·연락처·주소처럼 보이는 열 이름은
"개인정보 열"로 따로 알린다. 참가자는 번호(P01…)로만, 목적지·학교·직장은 역 이름으로만, 집은
구·행정동 이름으로만 적는다. 오류 메시지에는 자유 입력 칸의 값을 되풀이하지 않는다(연락처가 섞여
들어왔을 때 로그·터미널에 다시 남지 않게).

도구 A = 기존 방식(부동산 앱 + 지도 앱), 도구 B = 우리 서비스. 어느 과제를 어느 도구로 했는지는
순서(order) 번호가 정한다(ORDERS, 계획서 3.1).
"""

import csv
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ORDERS = {
    1: (("T1", "A"), ("T2", "B")),
    2: (("T1", "B"), ("T2", "A")),
    3: (("T2", "A"), ("T1", "B")),
    4: (("T2", "B"), ("T1", "A")),
}
SUS_COLUMNS = tuple(f"sus_{i:02d}" for i in range(1, 11))
JUDGE_COLUMNS = ("judge_deposit", "judge_rent", "judge_commute", "judge_area")
HOME_COLUMNS = ("home_gu", "home_dong", "commute_station", "commute_minutes", "commute_bus")
COLUMNS = (
    "participant_id",
    "order",
    "a_minutes",  # KPI 4: 기존 방식 과제 시간(분)
    "b_minutes",  # KPI 4: 우리 서비스 과제 시간(분)
    "a_choice_dong",  # 고른 동 이름
    "b_choice_dong",
    "a_satisfaction",  # 1~5
    "b_satisfaction",
    *SUS_COLUMNS,  # 우리 서비스 과제 뒤 SUS 10문항(1~5)
    *JUDGE_COLUMNS,  # 서비스 1위가 과제 조건에 맞는가(1 = 예, 0 = 아니오)
    *HOME_COLUMNS,  # 지금 사는 집(모두 비우거나 모두 채운다)
)
TEXT_COLUMNS = (
    "participant_id", "a_choice_dong", "b_choice_dong", "home_gu", "home_dong", "commute_station",
)  # fmt: skip
MAX_MINUTES = 240.0
MAX_TEXT = 30

_ID = re.compile(r"P(?!00)\d{2}")  # P01~P99. 자릿수를 고정해 P01과 P001이 따로 세지지 않게
# 열 이름에 들어 있으면 개인정보 열로 본다. 짧은 영어 낱말은 낱말 단위로만 본다(participant의 "ip").
_FORBIDDEN_PARTS = (
    "name", "phone", "mobile", "email", "mail", "address", "contact", "birth", "kakao",
    "이름", "성명", "전화", "휴대", "연락", "메일", "주소", "생년", "학번", "사번",
    "카톡", "카카오",
)  # fmt: skip
_FORBIDDEN_WORDS = {"tel", "ip", "dob", "addr", "id_card", "ssn"}
_PHONE = re.compile(r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}|\d{2,3}-\d{3,4}-\d{4}")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
_MAX_DIGITS = 7  # 한 칸의 숫자가 이보다 많으면 전화번호로 본다(동·역 이름의 숫자는 1~4개)
_GU = re.compile(r"[가-힣]{1,10}구")
_DONG = re.compile(r"[가-힣0-9·.]{1,20}동")
_CHOICE = re.compile(r"[가-힣0-9·.]{1,20}[동가]")  # 고른 동: 행정동·법정동(…동, 종로1가 같은 …가)
# 역·동 이름 칸에 주소가 들어온 흔적: 띄어 쓴 번호(…로 12, 역삼동 823), 번지·호, 지번(123-4).
# 붙여 쓴 숫자는 이름의 일부다(종로3가, 신길3동, 종로1·2·3·4가동).
_ADDRESS = re.compile(r"\s\d|\d+\s*(번지|호)|\d+\s*-\s*\d+")
_HEADER_ECHO = re.compile(r"[0-9A-Za-z_가-힣 ]{1,30}")
_NAME_TEXT = re.compile(r"[가-힣A-Za-z0-9·().\- ]+")


class ParticipantDataError(ValueError):
    """원자료 형식 오류. problems에 모든 문제를 담는다(한 번에 고치게)."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("참가자 원자료 오류:\n- " + "\n- ".join(problems))


@dataclass(frozen=True)
class Participant:
    id: str
    order: int
    a_minutes: float
    b_minutes: float
    a_choice_dong: str
    b_choice_dong: str
    a_satisfaction: int
    b_satisfaction: int
    sus: tuple[int, ...]
    judged: tuple[bool, bool, bool, bool]  # 보증금, 월세, 통근, 면적
    home_gu: str | None
    home_dong: str | None
    commute_station: str | None
    commute_minutes: float | None  # 평소 편도 통근(자기 보고)
    commute_bus: bool


def expected_order(participant_id: str) -> int:
    """계획서 3.1: 순서는 참가자 번호대로 돈다(P01 → 1, P05 → 1)."""
    return (int(participant_id[1:]) - 1) % 4 + 1


def _forbidden(column: str) -> bool:
    lowered = column.strip().lower()
    words = set(re.split(r"[^0-9a-z가-힣]+", lowered))
    return bool(words & _FORBIDDEN_WORDS) or any(part in lowered for part in _FORBIDDEN_PARTS)


def _contact(value: str) -> bool:
    digits = sum(ch.isdigit() for ch in value)
    return bool(_PHONE.search(value) or _EMAIL.search(value)) or digits > _MAX_DIGITS


def _header_name(column: str, position: int) -> str:
    """열 이름을 알린다. 개인정보로 보이면(연락처, 낯선 문자) 이름 대신 위치만 알린다."""
    if _HEADER_ECHO.fullmatch(column) and not _contact(column):
        return column
    return f"{position}번째 열(이름은 옮겨 적지 않는다)"


def _check_header(header: Sequence[str] | None) -> None:
    if not header:
        raise ParticipantDataError(["머리글(열 이름) 줄이 없다"])
    problems = [
        f"개인정보 열은 둘 수 없다(계획서 3.4): {_header_name(c, i)}"
        for i, c in enumerate(header, start=1)
        if _forbidden(c)
    ]
    known = set(COLUMNS)
    unknown = [
        _header_name(c, i)
        for i, c in enumerate(header, start=1)
        if c not in known and not _forbidden(c)
    ]
    if unknown:
        problems.append(f"모르는 열: {', '.join(unknown)}")
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        problems.append(f"없는 열: {', '.join(missing)}")
    if len(set(header)) != len(header):
        problems.append("같은 이름의 열이 둘 이상이다")
    if problems:
        raise ParticipantDataError(problems)


class _Row:
    """한 줄을 읽으며 문제를 모은다. 자유 입력 칸의 값은 메시지에 넣지 않는다."""

    def __init__(self, line: int, raw: Mapping[str, str | None], problems: list[str]) -> None:
        self.line, self.raw, self.problems = line, raw, problems

    def _bad(self, column: str, why: str) -> None:
        self.problems.append(f"{self.line}행 {column}: {why}")

    def text(self, column: str) -> str:
        # 한글 가운뎃점(U+318D)은 행정동 이름의 가운뎃점(U+00B7)으로 맞춘다
        return (self.raw.get(column) or "").strip().replace("\u318d", "\u00b7")

    def integer(self, column: str, low: int, high: int) -> int:
        value = self.text(column)
        if not re.fullmatch(r"\d+", value) or not low <= int(value) <= high:
            self._bad(column, f"{low}~{high} 정수여야 한다")
            return low
        return int(value)

    def flag(self, column: str) -> bool:
        return self.integer(column, 0, 1) == 1

    def minutes(self, column: str) -> float:
        value = self.text(column)
        try:
            number = float(value)
        except ValueError:
            number = float("nan")
        if not 0 < number <= MAX_MINUTES:  # nan도 여기서 걸린다
            self._bad(column, f"0보다 크고 {MAX_MINUTES:.0f} 이하인 분이어야 한다")
            return 1.0
        return number

    def name(self, column: str, pattern: re.Pattern[str] | None, what: str) -> str:
        value = self.text(column)
        if (
            not value
            or len(value) > MAX_TEXT
            or _ADDRESS.search(value)
            or not _NAME_TEXT.fullmatch(value)
            or (pattern is not None and not pattern.fullmatch(value))
        ):
            self._bad(column, f"{what}만 적는다(주소·번지·호수는 적지 않는다)")
        return value


def _parse_row(row: _Row) -> Participant | None:
    before = len(row.problems)
    # 글 칸에 연락처가 보이면 값을 되풀이하지 않고 알린다. 숫자 칸은 형식·범위 검사가 거른다
    # (긴 소수 7.333333333을 전화번호로 오인하지 않게).
    for column in TEXT_COLUMNS:
        value = row.text(column)
        if _contact(value):
            row._bad(column, "연락처(전화번호·이메일)로 보이는 값은 적지 않는다")
    if len(row.problems) > before:
        return None
    pid = row.text("participant_id")
    if not _ID.fullmatch(pid):
        row._bad("participant_id", "참가자 번호(P01 형식)만 적는다")
    order = row.integer("order", 1, 4)
    home_filled = [bool(row.text(c)) for c in HOME_COLUMNS]
    has_home = all(home_filled)
    if any(home_filled) and not has_home:
        row._bad("home_*", f"{', '.join(HOME_COLUMNS)}는 함께 채우거나 함께 비운다")
    deposit, rent, commute, area = (row.flag(c) for c in JUDGE_COLUMNS)
    p = Participant(
        id=pid,
        order=order,
        a_minutes=row.minutes("a_minutes"),
        b_minutes=row.minutes("b_minutes"),
        a_choice_dong=row.name("a_choice_dong", _CHOICE, "고른 동 이름(…동·…가)"),
        b_choice_dong=row.name("b_choice_dong", _CHOICE, "고른 동 이름(…동·…가)"),
        a_satisfaction=row.integer("a_satisfaction", 1, 5),
        b_satisfaction=row.integer("b_satisfaction", 1, 5),
        sus=tuple(row.integer(c, 1, 5) for c in SUS_COLUMNS),
        judged=(deposit, rent, commute, area),
        home_gu=row.name("home_gu", _GU, "구 이름(…구)") if has_home else None,
        home_dong=row.name("home_dong", _DONG, "행정동 이름(…동)") if has_home else None,
        commute_station=row.name("commute_station", None, "역 이름") if has_home else None,
        commute_minutes=row.minutes("commute_minutes") if has_home else None,
        commute_bus=row.flag("commute_bus") if has_home else False,
    )
    return None if len(row.problems) > before else p


def parse_participants(text: str) -> tuple[Participant, ...]:
    """CSV 글(머리글 포함)을 검증해 읽는다. 문제가 있으면 모두 모아 ParticipantDataError."""
    reader = csv.DictReader(io.StringIO(text.removeprefix("﻿")))
    _check_header(reader.fieldnames and list(reader.fieldnames))
    problems: list[str] = []
    people: list[Participant] = []
    for line, raw in enumerate(reader, start=2):
        if None in raw:  # 머리글보다 칸이 많은 줄
            problems.append(f"{line}행: 칸 수가 머리글과 다르다")
            continue
        p = _parse_row(_Row(line, raw, problems))
        if p is not None:
            people.append(p)
    ids = [p.id for p in people]
    duplicated = sorted({i for i in ids if ids.count(i) > 1})
    if duplicated:
        problems.append(f"중복 참가자 번호: {', '.join(duplicated)}")
    if not problems and not people:
        problems.append("참가자가 없다")
    if problems:
        raise ParticipantDataError(problems)
    return tuple(people)


def load_participants(path: Path) -> tuple[Participant, ...]:
    """BOM이 있어도 읽는다(한국어 Windows Excel에서 저장한 CSV)."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ParticipantDataError(
            ["UTF-8로 읽지 못했다. Excel에서는 'CSV UTF-8(쉼표로 분리)'로 저장한다"]
        ) from None
    return parse_participants(text)


def participant_rows(people: Sequence[Participant]) -> list[list[str]]:
    """COLUMNS 순서의 CSV 줄(합성 원자료·검증 테스트용). parse_participants로 되읽으면 같다."""

    def num(v: float) -> str:
        return repr(v)  # 반올림하지 않는다(되읽으면 같은 값)

    rows = []
    for p in people:
        home = (
            [p.home_gu or "", p.home_dong or "", p.commute_station or "",
             num(p.commute_minutes), str(int(p.commute_bus))]
            if p.commute_minutes is not None
            else [""] * len(HOME_COLUMNS)
        )  # fmt: skip
        rows.append(
            [
                p.id,
                str(p.order),
                num(p.a_minutes),
                num(p.b_minutes),
                p.a_choice_dong,
                p.b_choice_dong,
                str(p.a_satisfaction),
                str(p.b_satisfaction),
                *(str(r) for r in p.sus),
                *(str(int(j)) for j in p.judged),
                *home,
            ]  # fmt: skip
        )
    return rows
