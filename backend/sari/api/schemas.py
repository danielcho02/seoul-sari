"""S4 요청·응답 스키마(docs/plan.md 부록 A). 계약의 기준은 여기서 생성한 docs/api/openapi.json이다.

금액은 만원, 시간은 분, 비율은 0~1이다. 요청은 엄격하게 받는다(모르는 필드·문자열 숫자·NaN 거부).
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sari.commute.build import SEOUL_BBOX
from sari.commute.params import MAX_WALK_KM
from sari.recommend import EmptyReason, Fallback

AreaBand = Literal["le33", "33to60", "gt60"]  # rent_contract.area_band와 같은 값
HousingType = Literal["apartment", "officetel", "rowhouse", "detached"]
# 프런트 노선 id(노선 색·범례 키). sari.commute.sources.FRONTEND_LINE_IDS와 같아야 한다(테스트).
LineId = Literal[
    "1", "2", "3", "4", "5", "6", "7", "8", "9",
    "신분당", "경의중앙", "공항철도", "수인분당", "경춘", "우이신설", "신림",
]  # fmt: skip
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
    """항목별 중요도 0~100. 합이 100이 아니면 비율로 정규화한다(합 0은 거부)."""

    cost: int = Field(ge=0, le=100)
    commute: int = Field(ge=0, le=100)
    station: int = Field(ge=0, le=100)
    amenity: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def _not_all_zero(self) -> "Weights":
        if not (self.cost or self.commute or self.station or self.amenity):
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
        description="Σ 중요도 × breakdown / Σ 중요도(0~100). null인 breakdown 항목은 50으로 넣는다"
    )
    breakdown: Breakdown
    rent: Rent
    commute: Commute
    nearest_station: NearestStation
    amenity: dict[str, int | None] = Field(
        description="카테고리별 시설 수. null = 그 카테고리 자료가 없어 모른다"
    )
    reason: Reason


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


class AreaMeta(BaseModel):
    rent_period: str = Field(description="월세 통계 기간 YYYY-MM~YYYY-MM")
    sources: Sources
    commute: CommuteMeta
    candidates: int = Field(description="하드 필터를 통과한 행정동 수")
    scores_missing: int = Field(
        description="돌려준 동 중 교통·생활편의 점수를 하나라도 모르는(breakdown null) 동의 수"
    )
    empty_reason: EmptyReason | None = Field(description="areas가 비었을 때만 값이 있다")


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
