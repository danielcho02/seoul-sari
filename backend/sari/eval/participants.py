"""S8b 참가자 테스트 원자료: 익명 CSV 형식과 검증기(docs/eval/kpi-protocol.md 3.2·3.4).

한 줄 = 참가자 한 명. 정해 둔 열만 받는다(모르는 열은 거부). 이름·연락처·주소처럼 보이는 열 이름은
"개인정보 열"로 따로 알린다. 참가자는 번호(P01…)로만, 목적지·학교·직장은 역 이름으로만, 집과
고른 후보는 구·행정동 이름으로만 적는다. 오류 메시지에는 자유 입력 칸의 값을 되풀이하지 않는다
(연락처가 섞여 들어왔을 때 로그·터미널에 다시 남지 않게).

도구 A(a_ 열) = 기존 방식(부동산 앱 + 지도 앱), 도구 B(b_ 열) = 우리 서비스. 어느 과제를 어느
도구로 했는지는 순서(order) 번호가 정한다(ORDERS, 계획서 3.1).

과제의 끝은 후보 동네 3곳이고 시간 제한은 15분이다(#56). 도구마다 시간, 완료 여부(15분 안에 3곳을
다 골랐나), 후보 3칸(구·행정동, 참가자 판정)을 적는다. 못 고른 칸은 비운다. 후보가 유효한지
(예산·통근)는 판정 스크립트가 보고서를 만들 때 정하고 원자료에는 적지 않는다(#56 2행).

K3(사용한 앱 수)는 도구마다 `{a,b}_apps`(1~10), K9(빈 결과 회복)는 우리 서비스 과제에만
`b_empty`·`b_relax_path`·`b_recovered`를 적는다(계획서 3.2, #57 council 결정).
"""

import csv
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sari.eval.protocol import N_CANDIDATES, TASK_LIMIT_MIN

ORDERS = {
    1: (("T1", "A"), ("T2", "B")),
    2: (("T1", "B"), ("T2", "A")),
    3: (("T2", "A"), ("T1", "B")),
    4: (("T2", "B"), ("T1", "A")),
}
TOOLS = ("a", "b")  # 열 접두어: a = 도구 A(기존 방식), b = 도구 B(우리 서비스)
SLOTS = tuple(range(1, N_CANDIDATES + 1))
K9_PATHS = ("chip", "manual", "none")  # 칩 누름 / 직접 조정 / 시도 안 함(참가자 행동 기준)
MAX_APPS = 10
K9_COLUMNS = ("b_empty", "b_relax_path", "b_recovered")  # 우리 서비스(B) 과제만
SUS_COLUMNS = tuple(f"sus_{i:02d}" for i in range(1, 11))
HOME_COLUMNS = ("home_gu", "home_dong", "commute_station", "commute_minutes", "commute_bus")


def _tool_columns(t: str) -> tuple[str, ...]:
    return (
        f"{t}_minutes",  # K1: 과제 시간(분, 15분 제한. 미완료면 15)
        f"{t}_completed",  # 15분 안에 후보 3곳을 다 골랐나(1/0)
        # 후보 칸마다 구·행정동 이름과 참가자 판정(예산·통근 조건을 모두 맞는다고 보나, 1/0)
        *(f"{t}_cand{i}_{part}" for i in SLOTS for part in ("gu", "dong", "self")),
        f"{t}_satisfaction",  # 1~5
        f"{t}_apps",  # K3: 과제 중 쓴 앱·사이트 수(1~10, 진행자가 관찰해 센다)
    )


COLUMNS = (
    "participant_id",
    "order",
    *_tool_columns("a"),
    *_tool_columns("b"),
    *K9_COLUMNS,
    *SUS_COLUMNS,  # 우리 서비스 과제 뒤 SUS 10문항(1~5)
    *HOME_COLUMNS,  # 지금 사는 집(모두 비우거나 모두 채운다)
)
TEXT_COLUMNS = (
    "participant_id",
    *(f"{t}_cand{i}_{part}" for t in TOOLS for i in SLOTS for part in ("gu", "dong")),
    "home_gu",
    "home_dong",
    "commute_station",
)
MAX_MINUTES = 240.0  # 평소 통근(자기 보고) 상한. 과제 시간은 TASK_LIMIT_MIN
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


Candidate = tuple[str, str]  # (구 이름, 행정동 이름)


@dataclass(frozen=True)
class Participant:
    id: str
    order: int
    a_minutes: float  # 미완료면 TASK_LIMIT_MIN
    b_minutes: float
    a_completed: bool
    b_completed: bool
    a_candidates: tuple[Candidate | None, ...]  # N_CANDIDATES칸, 못 고른 칸은 None
    b_candidates: tuple[Candidate | None, ...]
    a_self: tuple[bool | None, ...]  # 칸마다 참가자 판정, 못 고른 칸은 None
    b_self: tuple[bool | None, ...]
    a_satisfaction: int
    b_satisfaction: int
    sus: tuple[int, ...]
    home_gu: str | None
    home_dong: str | None
    commute_station: str | None
    commute_minutes: float | None  # 평소 편도 통근(자기 보고)
    commute_bus: bool
    a_apps: int  # K3: 과제 중 쓴 앱·사이트 수(1~MAX_APPS)
    b_apps: int
    b_empty: bool  # K9: 우리 서비스 과제에서 빈 결과 화면이 한 번이라도 떴나
    b_relax_path: str | None  # "chip" | "manual" | "none", 빈 결과가 없었으면 None
    b_recovered: bool | None  # 조건을 넓힌 뒤 후보를 1곳 이상 얻었나, 빈 결과가 없었으면 None


def expected_order(participant_id: str) -> int:
    """계획서 3.1: 순서는 참가자 번호대로 돈다(P01 → 1, P05 → 1)."""
    return (int(participant_id[1:]) - 1) % 4 + 1


def task_of(order: int, tool: str) -> str:
    """순서 번호에서 그 도구(a·b)로 푼 과제(T1·T2)."""
    return next(task for task, t in ORDERS[order] if t == tool.upper())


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

    def minutes(self, column: str, high: float = MAX_MINUTES) -> float:
        value = self.text(column)
        try:
            number = float(value)
        except ValueError:
            number = float("nan")
        if not 0 < number <= high:  # nan도 여기서 걸린다
            self._bad(column, f"0보다 크고 {high:g} 이하인 분이어야 한다")
            return high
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


Tool = tuple[float, bool, tuple[Candidate | None, ...], tuple[bool | None, ...], int, int]


def _parse_tool(row: _Row, t: str) -> Tool:
    """도구 하나의 과제 기록: 시간, 완료 여부, 후보 칸, 참가자 판정, 만족도, 사용한 앱 수."""
    minutes = row.minutes(f"{t}_minutes", TASK_LIMIT_MIN)
    completed = row.flag(f"{t}_completed")
    candidates: list[Candidate | None] = []
    judged: list[bool | None] = []
    for i in SLOTS:
        col = f"{t}_cand{i}"
        filled = [bool(row.text(f"{col}_{part}")) for part in ("gu", "dong", "self")]
        if all(filled):
            gu = row.name(f"{col}_gu", _GU, "구 이름(…구)")
            dong = row.name(f"{col}_dong", _DONG, "행정동 이름(…동)")
            candidates.append((gu, dong))
            judged.append(row.flag(f"{col}_self"))
            continue
        if any(filled):
            row._bad(col, "구·행정동·참가자 판정(_gu·_dong·_self)은 함께 채우거나 함께 비운다")
        candidates.append(None)
        judged.append(None)
    picked = [c for c in candidates if c is not None]
    if len(set(picked)) != len(picked):
        row._bad(f"{t}_cand1~{N_CANDIDATES}", "같은 동을 두 번 고를 수 없다")
    if completed and len(picked) < N_CANDIDATES:
        row._bad(f"{t}_completed", f"완료(1)면 후보 {N_CANDIDATES}곳을 모두 적는다(못 고르면 0)")
    if not completed and len(picked) == N_CANDIDATES:
        row._bad(f"{t}_completed", f"후보 {N_CANDIDATES}곳을 다 골랐으면 완료(1)다")
    if not completed and minutes != TASK_LIMIT_MIN:
        row._bad(f"{t}_minutes", f"미완료(0)면 시간 제한 {TASK_LIMIT_MIN:g}분으로 적는다")
    satisfaction = row.integer(f"{t}_satisfaction", 1, 5)
    apps = row.integer(f"{t}_apps", 1, MAX_APPS)
    return minutes, completed, tuple(candidates), tuple(judged), satisfaction, apps


def _parse_k9(row: _Row) -> tuple[bool, str | None, bool | None]:
    """K9 세 칸: 빈 결과가 없었으면(0) 경로·회복 여부는 비우고, 있었으면(1) 둘 다 적는다."""
    before = len(row.problems)
    empty = row.flag("b_empty")
    if len(row.problems) > before:  # b_empty가 틀렸으면 뒤 칸 검사는 하지 않는다(오류 하나만)
        return False, None, None
    path, recovered = row.text("b_relax_path"), row.text("b_recovered")
    if not empty:
        for column, value in (("b_relax_path", path), ("b_recovered", recovered)):
            if value:
                row._bad(column, "빈 결과가 없었으면(b_empty=0) 비운다")
        return False, None, None
    if path not in K9_PATHS:  # 잘못 적은 값은 되풀이하지 않는다
        row._bad("b_relax_path", f"빈 결과가 있었으면(b_empty=1) {' 또는 '.join(K9_PATHS)}")
    if not recovered:
        row._bad("b_recovered", "빈 결과가 있었으면(b_empty=1) 0 또는 1로 적는다")
        return True, None, None
    is_recovered = row.flag("b_recovered")
    if path == "none" and is_recovered:  # 조건을 안 바꿨는데 후보를 얻을 수 없다
        row._bad("b_recovered", "시도 안 함(none)이면 회복(1)일 수 없다. 0으로 적는다")
    return True, path if path in K9_PATHS else None, is_recovered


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
    a_minutes, a_completed, a_candidates, a_self, a_satisfaction, a_apps = _parse_tool(row, "a")
    b_minutes, b_completed, b_candidates, b_self, b_satisfaction, b_apps = _parse_tool(row, "b")
    b_empty, b_relax_path, b_recovered = _parse_k9(row)
    p = Participant(
        id=pid,
        order=order,
        a_minutes=a_minutes,
        b_minutes=b_minutes,
        a_completed=a_completed,
        b_completed=b_completed,
        a_candidates=a_candidates,
        b_candidates=b_candidates,
        a_self=a_self,
        b_self=b_self,
        a_satisfaction=a_satisfaction,
        b_satisfaction=b_satisfaction,
        sus=tuple(row.integer(c, 1, 5) for c in SUS_COLUMNS),
        home_gu=row.name("home_gu", _GU, "구 이름(…구)") if has_home else None,
        home_dong=row.name("home_dong", _DONG, "행정동 이름(…동)") if has_home else None,
        commute_station=row.name("commute_station", None, "역 이름") if has_home else None,
        commute_minutes=row.minutes("commute_minutes") if has_home else None,
        commute_bus=row.flag("commute_bus") if has_home else False,
        a_apps=a_apps,
        b_apps=b_apps,
        b_empty=b_empty,
        b_relax_path=b_relax_path,
        b_recovered=b_recovered,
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

    def tool(p: Participant, t: str) -> list[str]:
        cells = [num(getattr(p, f"{t}_minutes")), str(int(getattr(p, f"{t}_completed")))]
        for c, j in zip(getattr(p, f"{t}_candidates"), getattr(p, f"{t}_self"), strict=True):
            cells += ["", "", ""] if c is None or j is None else [*c, str(int(j))]
        return [*cells, str(getattr(p, f"{t}_satisfaction")), str(getattr(p, f"{t}_apps"))]

    def k9(p: Participant) -> list[str]:
        recovered = "" if p.b_recovered is None else str(int(p.b_recovered))
        return [str(int(p.b_empty)), p.b_relax_path or "", recovered]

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
                *tool(p, "a"),
                *tool(p, "b"),
                *k9(p),
                *(str(r) for r in p.sus),
                *home,
            ]
        )
    return rows
