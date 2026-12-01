"""S8a 사전 등록 값(docs/eval/kpi-protocol.md). 결과를 보기 전에 main에 병합한다.

여기 값을 바꾸면 계획서 변경으로 보고한다(S8b "계획서와 달라진 점"). None은 팀이 첫 실행 전에
정해야 하는 값이고, settings()가 비어 있는 이름을 모두 알리며 실행을 막는다.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from sari.eval.fare import SEOUL_METRO_ADULT_CARD, FareConfig
from sari.recommend import SIZE_BAND

AREA_BANDS = tuple(SIZE_BAND)  # le33, 33to60, gt60 (rent_contract.area_band와 같다)

# ── 고정값(D6·계획서) ─────────────────────────────────────
COMMUTE_DAYS = 22  # D6: 월 교통비 = 왕복 운임 × 22일
N_PERSONAS = 100  # plan S8a
N_BOOT = 10_000  # 부트스트랩 재표본 수
BOOT_SEED = 20261019  # 부트스트랩 시드(페르소나 시드와 따로 둔다)
FARE = SEOUL_METRO_ADULT_CARD
# 페르소나에는 선호 가중치를 주지 않는다(D6). 엔진은 모든 페르소나에 화면 기본 중요도 하나만 쓴다
# (S5a INITIAL_FORM과 같은 값). 화면 기본값이 바뀌어도 이 실험은 이 값으로 고정한다.
ENGINE_WEIGHTS = {"cost": 40, "commute": 35, "station": 15, "amenity": 10}
# 목적지: 서울 주요 대학 15곳·업무지구 15곳에서 가장 가까운 역. 역사마스터(OA-21232)로 만든
# 통근 그래프의 역 이름으로 푼다(카카오 좌표를 쓰지 않는다). 신촌(연세대)은 2호선·경의중앙선의
# 다른 두 역이 이름이 같아 뺐다.
DESTINATIONS = (
    # 서울대·고려대·경희대·성균관대·건국대·한양대·이화여대·서강대·홍익대·중앙대·숙명여대·동국대·
    # 한국외대·숭실대·서울과학기술대
    "서울대입구",
    "고려대",
    "회기",
    "혜화",
    "건대입구",
    "한양대",
    "이대",
    "서강대",
    "홍대입구",
    "흑석",
    "숙대입구",
    "동대입구",
    "외대앞",
    "숭실대입구",
    "공릉",
    # 도심(광화문·시청·종각·을지로·서울역), 강남(강남·역삼·선릉·삼성), 여의도, G밸리(구로·가산),
    # 마곡, 상암, 성수
    "광화문",
    "시청",
    "종각",
    "을지로입구",
    "서울역",
    "강남",
    "역삼",
    "선릉",
    "삼성",
    "여의도",
    "구로디지털단지",
    "가산디지털단지",
    "마곡나루",
    "디지털미디어시티",
    "성수",
)
# 동일 이름의 역이 여러 노드로 나뉜 경우 평가용 대표 역을 고정한다.
# 서울역은 도심 업무지구 목적지로 1호선·경의중앙선 노드를 사용한다.
DESTINATION_STATION_OVERRIDES = {
    "서울역": (frozenset({"0150", "0426"}), "0150"),
}
# fmt: skip
# 검증용 분할: 목적지를 이름 붙인 공간 묶음으로 나누고 묶음째 검증용으로 뗀다(약 1/3, 10곳).
# 검증용 역은 모든 조정용 역에서 HELDOUT_MIN_GAP_KM 이상 떨어져야 한다. 거리는 기억한 좌표가 아니라
# 실행할 때 통근 그래프(역사마스터) 좌표로 personas.generate가 검사하고, 어기면 멈춘다.
DESTINATION_CLUSTERS = {
    "도심": ("광화문", "시청", "종각", "을지로입구", "서울역", "숙대입구", "동대입구", "혜화"),
    "신촌·홍대": ("이대", "서강대", "홍대입구"),
    "성동·광진": ("한양대", "건대입구", "성수"),
    "서남권 대학": ("서울대입구", "흑석", "숭실대입구"),
    "여의도": ("여의도",),
    "상암": ("디지털미디어시티",),
    "노원": ("공릉",),
    "강남": ("강남", "역삼", "선릉", "삼성"),
    "G밸리": ("구로디지털단지", "가산디지털단지"),
    "동북권 대학": ("고려대", "회기", "외대앞"),
    "마곡": ("마곡나루",),
}
HELDOUT_CLUSTERS = ("강남", "G밸리", "동북권 대학", "마곡")
HELDOUT_MIN_GAP_KM = 2.0
# 민감도: 주택임대차보호법 제7조의2·시행령 제9조의 월차임 전환 상한 = 기준금리 + 연 2%p
LEGAL_CAP_ADD_PCT = 2.0
# 최대 통근 후보는 API 입력 범위(AreaRequest.max_commute_min) 안이어야 한다
COMMUTE_RANGE = (10, 120)
# 보조표: 엔진·월세 순·통근 순 상위 몇 개를 견주나(PRD 11장 "상위 5개", #56 6a)
TOP_N = 5

# ── 참가자 테스트(#56 결정 2026-11-24·25, 계획서 3장) ──────────────
TASK_LIMIT_MIN = 15.0  # 과제 하나의 시간 제한(분). 넘으면 K1은 15분 + 미완료(#56 1행)
N_CANDIDATES = 3  # 과제의 끝: 후보 동네 3곳(PRD 8장). K2 분모(#56 3행)
MIN_VALID_DONGS = 5  # 판정 규칙으로 유효 동이 이보다 적은 과제는 K2에서 뺀다(#56 3행)
K1_TARGET = 0.5  # K1: 참가자별 단축률 중앙값 ≥ 50%(#56 5행)
K2_TARGET = 0.9  # K2: 서비스 과제 성공률 ≥ 90%이고 기존 방식보다 높다(PRD 8장)
MIN_PARTICIPANTS = 8  # PRD 11장 8~12명(#56 7행). 미만이면 인원과 함께 그대로 보고한다
SUS_MIN = 68.0  # X_sus: PRD 8장 K4(SUS 평균 68점 이상)
K3_TARGET = 1  # K3: 서비스(B) 과제의 사용한 앱 수 중앙값 ≤ 1(PRD 8장, #57 council 결정)
K9_TARGET = 0.8  # K9: 빈 결과를 겪은 서비스 과제 중 조건을 넓혀 후보를 얻은 비율 ≥ 80%
MIN_K9_N = 5  # K9 분모가 이보다 작으면 k/n만 보고하고 판정은 보류한다


@dataclass(frozen=True)
class Task:
    """참가자 과제 조건(계획서 3.1). 유효 후보 판정 스크립트(#56 2행)가 이 값으로 판정한다."""

    station: str | None  # 목적지 역(통근 그래프 역 이름). None = 아직 정하지 않음(7장 TODO)
    max_deposit: int
    max_rent: int
    max_commute_min: int
    area_band: str


# 목적지 역이 비어 있으면 보고서가 K2 스크립트 판정을 "보류"로 적고 "계획서와 달라진 점"에 올린다.
TASKS = {
    "T1": Task(None, 1000, 60, 40, "le33"),  # TODO(팀): 대학 역 1곳
    "T2": Task(None, 3000, 80, 45, "33to60"),  # TODO(팀): 업무지구 역 1곳
}

# ── 팀이 첫 실행 전에 정할 값(TODO, 계획서 "실행 전 확인" 목록) ─────────────
RONE_RATE_PCT: dict[str, float] | None = None  # TODO(팀): R-ONE 서울 전월세전환율(%), 면적 구간별
RONE_RATE_MONTH: str | None = None  # TODO(팀): 위 전환율의 기준월 YYYY-MM
BOK_BASE_RATE_PCT: float | None = None  # TODO(팀): 실행 기준일의 한국은행 기준금리(%)
MAX_COMMUTE_CHOICES: tuple[int, ...] | None = None  # TODO(팀): 페르소나 최대 통근(분) 후보
HELDOUT_SEED_SHA256: str | None = None  # TODO(팀 밖 보관자): 검증용 시드의 sha256(시드는 비공개)
KPI1_MARGIN_MAN: float | None = None  # TODO(팀): X1, KPI 1 허용 폭(만원/월)
# 참가자 판정 기준(계획서 4장 X_s, X_sus는 위 SUS_MIN). 시뮬레이션 실행은 막지 않고, 비어
# 있으면 보고서가 그 판정을 "보류(기준값 미정)"로 적고 "계획서와 달라진 점"에 올린다.
# 첫 참가자 전에 채운다.
SATISFACTION_MIN: float | None = None  # TODO(팀): X_s, 서비스 과제 만족도 평균 기준(5점 척도)


@dataclass(frozen=True)
class Settings:
    rate_pct: Mapping[str, float]  # 면적 구간 → KPI 1 전환율(%)
    rate_month: str
    legal_cap_pct: float  # 민감도 전환율(%)
    max_commute_choices: tuple[int, ...]
    kpi1_margin_man: float
    fare: FareConfig = FARE
    weights: Mapping[str, int] = field(default_factory=lambda: dict(ENGINE_WEIGHTS))
    n_personas: int = N_PERSONAS
    n_boot: int = N_BOOT
    boot_seed: int = BOOT_SEED


def settings() -> Settings:
    """사전 등록 값으로 실행 설정을 만든다. 빈 값이 있으면 모두 알리고 멈춘다(조정용 실행도)."""
    placeholders = {
        "RONE_RATE_PCT": RONE_RATE_PCT,
        "RONE_RATE_MONTH": RONE_RATE_MONTH,
        "BOK_BASE_RATE_PCT": BOK_BASE_RATE_PCT,
        "MAX_COMMUTE_CHOICES": MAX_COMMUTE_CHOICES,
        "HELDOUT_SEED_SHA256": HELDOUT_SEED_SHA256,
        "KPI1_MARGIN_MAN": KPI1_MARGIN_MAN,
    }
    missing = [name for name, value in placeholders.items() if value is None]
    rates, month, bok = RONE_RATE_PCT, RONE_RATE_MONTH, BOK_BASE_RATE_PCT
    choices, margin = MAX_COMMUTE_CHOICES, KPI1_MARGIN_MAN
    if (
        missing
        or rates is None
        or month is None
        or bok is None
        or choices is None
        or margin is None
    ):
        raise ValueError(f"계획서에서 아직 정하지 않은 값: {', '.join(missing)}")
    if set(rates) != set(AREA_BANDS):
        raise ValueError(f"전환율은 면적 구간 {AREA_BANDS} 모두에 있어야 한다: {sorted(rates)}")
    # 대문자·공백이 섞이면 조정용 경로의 해시 비교가 조용히 꺼진다
    if not re.fullmatch("[0-9a-f]{64}", HELDOUT_SEED_SHA256 or ""):
        raise ValueError("HELDOUT_SEED_SHA256은 소문자 16진수 sha256(64자)이어야 한다")
    low, high = COMMUTE_RANGE
    if not choices or any(not low <= c <= high for c in choices):
        raise ValueError(f"최대 통근 후보는 {low}~{high}분이어야 한다: {choices}")
    return Settings(
        rate_pct=dict(rates),
        rate_month=month,
        legal_cap_pct=bok + LEGAL_CAP_ADD_PCT,
        max_commute_choices=tuple(choices),
        kpi1_margin_man=margin,
        fare=FARE,
        weights=dict(ENGINE_WEIGHTS),
        n_personas=N_PERSONAS,
        n_boot=N_BOOT,
        boot_seed=BOOT_SEED,
    )
