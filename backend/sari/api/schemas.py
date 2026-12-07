"""S4 요청·응답 스키마(docs/plan.md 부록 A). 계약의 기준은 여기서 생성한 docs/api/openapi.json이다.

금액은 만원, 시간은 분, 비율은 0~1이다. 요청은 엄격하게 받는다(모르는 필드·문자열 숫자·NaN 거부).
"""

from typing import Annotated, Literal, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    WithJsonSchema,
    field_validator,
    model_serializer,
    model_validator,
)

from sari.commute.build import SEOUL_BBOX
from sari.commute.params import MAX_WALK_KM
from sari.recommend import EmptyReason, Fallback
from sari.recommend_buildings import Basis, BuildingType, ExpectedSource, ShortageReason

AreaBand = Literal["le33", "33to60", "gt60"]  # rent_contract.area_band와 같은 값
HousingType = Literal["apartment", "officetel", "rowhouse", "detached"]
# 프런트 노선 id(노선 색·범례 키). sari.commute.sources.FRONTEND_LINE_IDS와 같아야 한다(테스트).
LineId = Literal[
    "1", "2", "3", "4", "5", "6", "7", "8", "9",
    "신분당", "경의중앙", "공항철도", "수인분당", "경춘", "우이신설", "신림",
]  # fmt: skip
# S10b: 표시용 안심 구간(S10a 점수 경계로 정한다). null = 점수를 모른다
SafetyBand = Literal["high", "medium", "low"]
# S10b meta.safety_ranking: 안심 중요도(>0) 반영 상태(plan S10b "공통 순위 규칙")
SafetyRanking = Literal[
    "applied", "partial", "unavailable", "fallback_partial", "fallback_unavailable"
]
ErrorCode = Literal[
    "VALIDATION_ERROR",  # 422 입력 검증 실패·깨진 JSON
    "NOT_FOUND",  # 404
    "METHOD_NOT_ALLOWED",  # 405
    "HTTP_ERROR",  # 그 밖의 4xx
    "DB_UNAVAILABLE",  # 503 DB 접속·쿼리 실패(시간 초과 포함)
    "COMMUTE_DATA_UNAVAILABLE",  # 503 통근 그래프 파일이 없거나 지금 DB와 짝이 맞지 않음
    "RENT_DATA_UNAVAILABLE",  # 503 월세 통계가 아직 적재되지 않음
    "INTERNAL_ERROR",  # 500
]

MAX_DEPOSIT_MAN = 100_000  # 10억원
MAX_RENT_MAN = 1_000
ALL_HOUSING_TYPES: list[HousingType] = ["apartment", "officetel", "rowhouse", "detached"]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Destination(_Request):
    lat: float = Field(ge=SEOUL_BBOX[0], le=SEOUL_BBOX[1], description="위도(서울 경계 상자 안)")
    lng: float = Field(ge=SEOUL_BBOX[2], le=SEOUL_BBOX[3], description="경도(서울 경계 상자 안)")


class Budget(_Request):
    max_deposit: int = Field(ge=0, le=MAX_DEPOSIT_MAN, description="최대 보증금(만원)")
    max_rent: int = Field(ge=1, le=MAX_RENT_MAN, description="최대 월세(만원)")


class Weights(_Request):
    """항목별 중요도 0~100. 합이 100이 아니면 비율로 정규화한다(다섯 항목 합 0은 거부)."""

    cost: int = Field(ge=0, le=100)
    commute: int = Field(ge=0, le=100)
    station: int = Field(ge=0, le=100)
    amenity: int = Field(ge=0, le=100)
    # default_factory: 스키마에 default가 들어가면 생성 타입에서 필수가 되어 프런트 요청 값이 모두
    # 바뀐다(housing_types와 같은 방식). 기본값 0은 description에 적는다.
    safety: int = Field(
        default_factory=int,
        ge=0,
        le=100,
        description="S10b 안심 중요도(기본 0). 생략·0이면 기존 순위·점수 그대로. 0보다 크면 "
        "meta.safety_ranking에 반영 상태가 나온다. 안심 값이 없는 후보는 안심을 뺀 나머지 중요도로 "
        "정렬한다(S10a 자료가 없는 동안은 모든 후보가 그렇다)",
    )

    @model_validator(mode="after")
    def _not_all_zero(self) -> "Weights":
        if not (self.cost or self.commute or self.station or self.amenity or self.safety):
            raise ValueError("중요도가 모두 0이다")
        return self


class AreaRequest(_Request):
    destination: Destination
    budget: Budget
    max_commute_min: int = Field(ge=10, le=120, description="최대 통근시간(분)")
    mode: Literal["subway"] = Field("subway", description="D4: 지하철+도보만(버스는 2단계)")
    weights: Weights
    area_band: AreaBand = Field(description="전용면적 구간: ≤33㎡, 33~60㎡, >60㎡")
    housing_types: list[HousingType] = Field(
        default_factory=lambda: list(ALL_HOUSING_TYPES), min_length=1, max_length=4
    )
    limit: int = Field(10, ge=1, le=20)

    @field_validator("housing_types")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("주거유형이 겹친다")
        return value


# ── 응답 ──────────────────────────────────────────────────


class Breakdown(BaseModel):
    """후보 안 백분위(0~100). 후보끼리의 상대값이다."""

    cost: float
    commute: float
    station: float | None = Field(
        description="null = 이 동의 교통 점수를 모른다. 아는 동끼리의 백분위에서 빠지고 "
        "총점에는 중간값 50으로 들어간다"
    )
    amenity: float | None = Field(
        description="null = 이 동의 생활편의 점수를 모른다. 아는 동끼리의 백분위에서 빠지고 "
        "총점에는 중간값 50으로 들어간다"
    )
    safety: float | None = Field(
        description="S10b 순위용 안심 백분위(후보 안). null = 안심 점수를 모른다(총점에 50으로 "
        "넣지 않는다). 안심 중요도 생략·0에도 항상 있다. 화면에 숫자로 보이지 않는다"
    )


class Safety(BaseModel):
    """S10b 표시용 방범시설 현황(CCTV·안전비상벨 개소 수로 만든 대리지표. 범죄 통계가 아니다)."""

    band: SafetyBand | None = Field(description="안심 구간. null = 모름(점수 NULL)")
    cctv_count: int | None = Field(description="반경 안 방범 CCTV 개소 수. null = 모름, 0 = 없음")
    bell_count: int | None = Field(
        description="반경 안 안전비상벨 개소 수(일체형 포함). null = 모름"
    )


class BuildingSafety(Safety):
    basis: Basis = Field(description="building = 건물 좌표 기준, dong = 동 값을 쓴다")


class Rent(BaseModel):
    median_rent: float
    median_deposit: float
    median_converted_rent: float | None = Field(
        description="월세 중앙값 + 보증금 중앙값 × 전월세전환율 / 12(중앙값끼리 환산한 값이고 "
        "계약별 환산 월세의 중앙값이 아니다). 전환율이 없으면 null"
    )
    budget_fit_share: float = Field(ge=0, le=1)
    n: int
    fallback: Fallback = Field(description="표본이 적으면 구 → 서울 값으로 대체한다")
    source: Literal["median"] = Field(description="D5: 12개월 중앙값. S7a 모델이 붙으면 늘어난다")


class WalkLeg(BaseModel):
    mode: Literal["walk"]
    minutes: int
    to_station: str | None = Field(None, description="첫 도보면 승차역, 아니면 null")
    from_station: str | None = Field(None, description="마지막 도보면 하차역, 아니면 null")


class RideLeg(BaseModel):
    mode: Literal["ride"]
    line: LineId
    from_station: str
    to_station: str
    stops: int = Field(description="역 사이 이동 수")
    minutes: int = Field(description="그 노선 평균 대기(배차 절반) + 차내 시간")


class TransferLeg(BaseModel):
    mode: Literal["transfer"]
    station: str
    minutes: int = Field(description="환승 통로 도보 + 체감 페널티(새 노선 대기는 다음 ride)")


Leg = Annotated[WalkLeg | RideLeg | TransferLeg, Field(discriminator="mode")]


class Commute(BaseModel):
    minutes: int
    transfers: int = Field(description="walk_only면 0")
    # 응답 계약: unreachable(통근 inf)은 hard_filter가 빼므로 응답에 나오지 않는다
    mode: Literal["subway", "walk_only"] = Field(
        description="subway = 지하철 경로, walk_only = 걷는 편이 가장 빨랐다"
    )
    legs: list[Leg] = Field(
        description="경로. 정수 분의 합 = minutes(최대 나머지 반올림). walk_only면 walk 하나"
    )


class NearestStation(BaseModel):
    id: str
    name: str
    lines: list[str]
    walk_min: int
    far_from_station: bool = Field(
        description=f"D4: {MAX_WALK_KM:g}km 안에 역이 없다. 버스 이용 시 달라질 수 있음"
    )


class Reason(BaseModel):
    text: str
    source: Literal["template"] = Field(description="D5: 계산된 수치로 만든 템플릿 문장")


class Area(BaseModel):
    rank: int
    adm_cd10: str
    name: str
    score: float = Field(
        description="Σ 중요도 × breakdown / Σ 중요도(0~100). null인 교통·생활편의 항목은 50으로 "
        "넣는다. null인 안심 값은 50이 아니라 그 후보의 가중합에서 뺀다(S10b)"
    )
    breakdown: Breakdown
    rent: Rent
    commute: Commute
    nearest_station: NearestStation
    amenity: dict[str, int | None] = Field(
        description="카테고리별 시설 수. null = 그 카테고리 자료가 없어 모른다"
    )
    reason: Reason
    safety: Safety


class ConversionRateSource(BaseModel):
    as_of: str | None = Field(description="YYYY-MM. 전환율이 없으면 null")
    stale: bool = Field(description="월세 기간 끝보다 3개월 넘게 오래됐거나 값이 없다")
    rate_pct: float | None = Field(description="전환율이 없으면 null(환산월세도 null)")


class Sources(BaseModel):
    rent: str = Field(description="월세 통계 계산일(YYYY-MM-DD)")
    conversion_rate: ConversionRateSource
    scores: str | None = Field(description="생활편의·교통 점수 계산일. 점수가 없으면 null")


class CommuteMeta(BaseModel):
    mode: Literal["subway"] = Field(description="요청 수단. D4: 지하철+도보만")
    dest_far_from_station: bool = Field(
        description=f"목적지 {MAX_WALK_KM:g}km 안에 역이 없어 모든 동을 도보만으로 계산했다"
    )
    walk_only: int = Field(description="돌려준 동 중 걷는 편이 가장 빠른 동의 수")
    unreachable: int = Field(
        description="지하철로 닿지 않고 도보도 상한을 넘어 통근을 못 재서 뺀 행정동 수(전체 기준)"
    )


# null이 아니라 키를 생략하므로 스키마는 null 없는 문자열 열거값이다(프런트 계약 검사가
# "null을 한 번은 보낸다"를 요구하지 않게).
RankingField = Annotated[
    SafetyRanking | None,
    WithJsonSchema({"type": "string", "enum": list(get_args(SafetyRanking))}),
]
_RANKING_DOC = (
    "안심 중요도(>0) 반영 상태. 전원 반영 applied, 일부 partial, 전원 NULL이면 요청의 기존 "
    "중요도로 unavailable, 기본 중요도로 fallback_partial·fallback_unavailable. "
    "안심 중요도 생략·0이거나 후보가 없으면 키가 없다"
)


class _OmitNullSafetyRanking(BaseModel):
    """meta.safety_ranking은 값이 없을 때 null이 아니라 키를 생략한다(plan S10b)."""

    # 반환 타입을 적지 않는다: 적으면 OpenAPI 스키마가 속성 없는 object로 나온다.
    @model_serializer(mode="wrap")
    def _drop_null_ranking(self, handler: SerializerFunctionWrapHandler):
        out = handler(self)
        if out.get("safety_ranking") is None:
            out.pop("safety_ranking", None)
        return out


class AreaMeta(_OmitNullSafetyRanking):
    rent_period: str = Field(description="월세 통계 기간 YYYY-MM~YYYY-MM")
    sources: Sources
    commute: CommuteMeta
    candidates: int = Field(description="하드 필터를 통과한 행정동 수")
    scores_missing: int = Field(
        description="돌려준 동 중 교통·생활편의 점수를 하나라도 모르는(breakdown null) 동의 수"
    )
    empty_reason: EmptyReason | None = Field(description="areas가 비었을 때만 값이 있다")
    safety_ranking: RankingField = Field(None, description=_RANKING_DOC)


class AreaData(BaseModel):
    areas: list[Area]


class AreaEnvelope(BaseModel):
    success: Literal[True]
    data: AreaData
    error: None
    meta: AreaMeta


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str = Field(description="고정 문구. 입력값·내부 정보는 넣지 않는다")
    fields: list[str] = Field(description="문제가 된 입력 경로(예: budget.max_rent). 최대 20개")


class ErrorEnvelope(BaseModel):
    success: Literal[False]
    data: None
    error: ErrorBody
    meta: None


# ── S6b 건물·단지 추천 ──────────────────────────────────────

MAX_TARGET_DONGS = 10  # plan S6b: 대상 행정동 최대 10개
MIN_BUILD_YEAR = 1900
MAX_BUILD_YEAR = 2100
AdmCd10 = Annotated[
    str, Field(pattern=r"^11[0-9]{8}$", description="서울 행정동 코드 10자리(2026-07-01 기준)")
]


class BuildingRequest(AreaRequest):
    """지역 추천(S4)과 같은 조건 + 대상 행정동 + 건축연도 하한. 검증은 AreaRequest를 그대로 쓴다.

    선호 면적은 area_band(건물 × 면적 구간 통계로 거른다), limit은 동마다 돌려줄 건물 수다.
    """

    adm_cd10s: list[AdmCd10] = Field(
        min_length=1,
        max_length=MAX_TARGET_DONGS,
        description=f"대상 행정동(1~{MAX_TARGET_DONGS}개, 겹치면 거부). 모르는 코드는 422",
    )
    min_build_year: int | None = Field(
        None,
        ge=MIN_BUILD_YEAR,
        le=MAX_BUILD_YEAR,
        description="건축연도 하한. 값이 있으면 건축연도를 모르는 건물도 뺀다",
    )

    @field_validator("adm_cd10s")
    @classmethod
    def _unique_dongs(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("행정동이 겹친다")
        return value


class Point(BaseModel):
    lat: float
    lng: float


class Recent(BaseModel):
    """건물 × 선호 면적 구간의 최근 12개월 월세 신규 계약(S6a building_stats)."""

    median_rent: float
    median_deposit: float
    rent_p25: float
    rent_p75: float
    n: int = Field(description="표본 수. 인기 지표가 아니다(2025-09-30 이후 공개 건수 감소)")
    latest_contract: str = Field(description="가장 최근 계약일(YYYY-MM-DD)")
    small_sample: bool = Field(
        description="표본이 적어 중앙값이 흔들릴 수 있다. 동 시세(dongs[].rent)와 나란히 본다"
    )


class ExpectedStep(BaseModel):
    deposit: float = Field(description="보증금(만원)")
    rent: float = Field(description="그 보증금일 때 예상 월세(만원)")


class Expected(BaseModel):
    source: ExpectedSource = Field(
        description="model·baseline = S7a 내보내기(보증금 단계별), recent_median = S7a 결과가 "
        "없어 최근 중앙값(단계 하나)"
    )
    steps: list[ExpectedStep] = Field(description="보증금 오름차순")
    shown: ExpectedStep | None = Field(
        description="화면에 표시할 예상 월세 단계 하나(PRD 5.5). model·baseline은 이유 문장에도 "
        "이 단계를 사용한다. min(보증금 상한, 건물 보증금 p75(표본 5건 미만이면 p50)) 이하 "
        "가장 높은 단계, 없으면 상한 이하 가장 낮은 단계. 상한이 모든 단계보다 낮으면 null. "
        "recent_median은 단계 하나라 상한 이하면 화면에 표시하고, 넘으면 null"
    )


class BuildingStation(BaseModel):
    id: str
    name: str
    lines: list[str]
    walk_min: int = Field(description="직선거리 × 우회계수 ÷ 보행속도로 낸 추정 도보 분")
    distance_m: int = Field(description="가장 가까운 역까지 직선거리(m)")
    far_from_station: bool = Field(description=f"D4: {MAX_WALK_KM:g}km 안에 역이 없다")
    basis: Basis = Field(description="building = 건물 좌표 기준, dong = 동 대표점 기준")


class BuildingCommute(BaseModel):
    minutes: int
    transfers: int = Field(description="walk_only면 0")
    mode: Literal["subway", "walk_only"]
    basis: Basis = Field(
        description="building = 건물 좌표(D1: OA-15818 아파트) 기준으로 새로 계산, "
        "dong = 좌표가 없어 동 대표점 값(화면에 '동 기준'으로 밝힌다)"
    )


class BuildingAmenity(BaseModel):
    counts: dict[str, int | None] = Field(
        description="카테고리별 시설 수. null = 그 카테고리 자료가 없어 모른다"
    )
    basis: Basis


class BuildingBreakdown(BaseModel):
    """같은 요청의 모든 후보 건물 안 백분위(0~100). 후보끼리의 상대값이다."""

    cost: float
    commute: float
    station: float | None = Field(description="null = 교통 점수를 모른다. 총점에는 50")
    amenity: float | None = Field(description="null = 생활편의 점수를 모른다. 총점에는 50")
    safety: float | None = Field(
        description="S10b 순위용 안심 백분위(모든 대상 동의 후보 안). null = 모른다(총점에 50으로 "
        "넣지 않는다). 안심 중요도 생략·0에도 항상 있다. 화면에 숫자로 보이지 않는다"
    )


class Building(BaseModel):
    rank: int = Field(description="그 동 안의 순위")
    building_id: str = Field(description="S6a 건물 키(PNU 19자리 + '-' + 유형)")
    name: str
    type: BuildingType
    address: str = Field(
        description="지번 주소(구 법정동 [산]본번-부번). 좌표가 없으면 프런트가 이 주소로 "
        "브라우저에서 지오코딩해 표시만 한다(데이터 규칙 1)"
    )
    location: Point | None = Field(description="저장된 좌표(D1: OA-15818 아파트만). 없으면 null")
    area_band: AreaBand
    area_m2: float | None = Field(description="전용면적 중앙값(㎡). 적재 전 행이면 null")
    build_year: int | None = Field(description="가장 많이 적힌 건축연도. 모르면 null")
    recent: Recent
    expected: Expected
    station: BuildingStation
    commute: BuildingCommute
    amenity: BuildingAmenity
    score: float = Field(
        description="Σ 중요도 × breakdown / Σ 중요도(0~100). null인 안심 값은 가중합에서 뺀다(S10b)"
    )
    breakdown: BuildingBreakdown
    reason: Reason
    safety: BuildingSafety = Field(
        description="S10b 방범시설 현황. basis = 좌표가 저장된 아파트면 building, 아니면 dong"
    )


class Funnel(BaseModel):
    """하드 필터 단계별로 남은 건물 수(앞 단계를 통과한 것 중)."""

    buildings: int = Field(description="요청 유형의 후보 건물(S6a 후보 기준 통과)")
    area_band: int
    budget: int = Field(description="최근 중앙값이 보증금·월세 상한 안")
    build_year: int
    commute: int = Field(description="= candidates")


class DongRent(BaseModel):
    """같은 유형(단독다가구 제외)·면적 구간의 동 시세(S1b rent_stats). 건물 값과 나란히 본다."""

    median_rent: float
    median_deposit: float
    n: int
    fallback: Fallback


class DongCommute(BaseModel):
    minutes: int
    transfers: int
    mode: Literal["subway", "walk_only"]


class BuildingDong(BaseModel):
    adm_cd10: str
    name: str
    rent: DongRent | None = Field(description="동 시세. 같은 조건 계약이 서울 전체에도 없으면 null")
    commute: DongCommute | None = Field(description="동 대표점 통근. 닿지 않으면 null")
    candidates: int = Field(description="하드 필터를 모두 통과한 건물 수(limit 전)")
    funnel: Funnel
    shortage_reason: ShortageReason | None = Field(
        description="candidates가 5개 미만일 때만 값이 있다. 처음으로 5개 밑이 된 단계"
    )
    buildings: list[Building]


class RentModelSource(BaseModel):
    as_of: str = Field(description="S7a 원본 수집일(YYYY-MM-DD)")
    base_date: str = Field(description="S7a 학습 마지막 날(YYYY-MM-DD)")


RentModelStatus = Literal["ok", "not_configured", "unavailable"]


class BuildingSources(Sources):
    rent_model: RentModelSource | None = Field(
        description="예상 월세에 쓴 S7a 내보내기. 없으면 null(모든 expected가 recent_median)"
    )
    rent_model_status: RentModelStatus = Field(
        description="ok = 내보내기를 읽었다, not_configured = 설정이 없다, unavailable = 설정은 "
        "있지만 읽지 못했다(파일 없음·깨짐, 모든 expected가 recent_median)"
    )


class BuildingCommuteMeta(BaseModel):
    mode: Literal["subway"]
    dest_far_from_station: bool
    building_basis: int = Field(description="돌려준 건물 중 건물 좌표 기준 통근 수")
    dong_basis: int = Field(description="돌려준 건물 중 동 대표점 기준 통근 수")


class BuildingMeta(_OmitNullSafetyRanking):
    rent_period: str = Field(description="월세 통계 기간 YYYY-MM~YYYY-MM")
    sources: BuildingSources
    commute: BuildingCommuteMeta
    candidates: int = Field(description="모든 대상 동의 하드 필터 통과 건물 수 합")
    min_candidates: int = Field(description="이보다 적은 동에 shortage_reason을 붙인다")
    detached_dong_only: bool = Field(
        description="요청에 단독다가구가 있다. 지번이 없어 건물 후보가 없고 동 시세에만 쓴다(D2)"
    )
    safety_ranking: RankingField = Field(None, description=_RANKING_DOC)


class BuildingData(BaseModel):
    dongs: list[BuildingDong] = Field(description="요청한 adm_cd10s 순서")


class BuildingEnvelope(BaseModel):
    success: Literal[True]
    data: BuildingData
    error: None
    meta: BuildingMeta


class SafetyFacilitiesData(BaseModel):
    adm_cd10: AdmCd10
    cctv: list[Point] | None = Field(description="승인 CCTV 점. 빈 목록은 0개, null은 모름")
    bell: list[Point] | None = Field(
        description="승인 안전비상벨 점. 일체형 설비 포함, null은 모름"
    )


class SafetyFacilitiesEnvelope(BaseModel):
    success: Literal[True]
    data: SafetyFacilitiesData
    error: None
    meta: None
