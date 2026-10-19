"""S4 요청·응답 스키마(docs/plan.md 부록 A). 계약의 기준은 여기서 생성한 docs/api/openapi.json이다.

금액은 만원, 시간은 분, 비율은 0~1이다. 요청은 엄격하게 받는다(모르는 필드·문자열 숫자·NaN 거부).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sari.commute.build import SEOUL_BBOX

AreaBand = Literal["le33", "33to60", "gt60"]  # rent_contract.area_band와 같은 값
HousingType = Literal["apartment", "officetel", "rowhouse", "detached"]
Fallback = Literal["dong", "gu", "seoul"]
EmptyReason = Literal["NO_AREA_IN_BUDGET", "NO_AREA_IN_COMMUTE", "NO_AREA_IN_BOTH"]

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
    station: float
    amenity: float


class Rent(BaseModel):
    median_rent: float
    median_deposit: float
    median_converted_rent: float | None = Field(
        description="월세 + 보증금 × 전월세전환율 / 12의 중앙값. 전환율이 없으면 null"
    )
    budget_fit_share: float = Field(ge=0, le=1)
    n: int
    fallback: Fallback = Field(description="표본이 적으면 구 → 서울 값으로 대체한다")
    source: Literal["median"] = Field(description="D5: 12개월 중앙값. S7a 모델이 붙으면 늘어난다")


class Commute(BaseModel):
    minutes: int
    transfers: int


class NearestStation(BaseModel):
    id: str
    name: str
    lines: list[str]
    walk_min: int
    far_from_station: bool = Field(
        description="D4: 1km 안에 역이 없다. 버스 이용 시 달라질 수 있음"
    )


class Reason(BaseModel):
    text: str
    source: Literal["template"] = Field(description="D5: 계산된 수치로 만든 템플릿 문장")


class Area(BaseModel):
    rank: int
    adm_cd10: str
    name: str
    score: float
    breakdown: Breakdown
    rent: Rent
    commute: Commute
    nearest_station: NearestStation
    amenity: dict[str, int]
    reason: Reason


class ConversionRateSource(BaseModel):
    as_of: str | None = Field(description="YYYY-MM")
    stale: bool = Field(description="최신 값이 없어 마지막 값을 쓰거나 값이 없다")
    rate_pct: float | None


class Sources(BaseModel):
    rent: str | None = Field(description="월세 통계 계산일")
    conversion_rate: ConversionRateSource
    scores: str | None = Field(description="생활편의·교통 점수 계산일")


class AreaMeta(BaseModel):
    rent_period: str | None = Field(description="YYYY-MM~YYYY-MM")
    sources: Sources
    candidates: int = Field(description="하드 필터를 통과한 행정동 수")
    empty_reason: EmptyReason | None


class AreaData(BaseModel):
    areas: list[Area]


class AreaEnvelope(BaseModel):
    success: Literal[True]
    data: AreaData
    error: None
    meta: AreaMeta


class ErrorBody(BaseModel):
    code: str
    message: str
    fields: list[str] = Field(default_factory=list)


class ErrorEnvelope(BaseModel):
    success: Literal[False]
    data: None
    error: ErrorBody
    meta: None
