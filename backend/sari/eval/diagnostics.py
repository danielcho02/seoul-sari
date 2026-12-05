"""엔진과 기준선이 선택한 행정동의 회귀 점검용 관측값."""

from collections.abc import Mapping
from dataclasses import dataclass

from sari.commute.calc import CommuteResult
from sari.eval.baselines import AUX_BASELINES, BASELINES
from sari.eval.fare import subway_fare
from sari.eval.personas import Persona
from sari.eval.protocol import Settings
from sari.recommend import EmptyReason, RentFacts

ARMS = ("engine", *BASELINES, *AUX_BASELINES)


@dataclass(frozen=True)
class Outcome:
    adm_cd10: str
    median_rent: float
    median_deposit: float
    budget_fit_share: float
    minutes: float
    met: tuple[bool, bool, bool, bool]
    fare_km: float
    fare_won: int


@dataclass(frozen=True)
class PersonaResult:
    persona: Persona
    arms: Mapping[str, Outcome | None]
    top: Mapping[str, tuple[Outcome, ...]]
    eligible: frozenset[str]
    empty_reason: EmptyReason | None


def conditions_met(
    rent: RentFacts, commute: CommuteResult, p: Persona
) -> tuple[bool, bool, bool, bool]:
    """입력의 각 조건을 기록한다. 면적은 그 구간 계약이 동 단위 표본(30건) 이상이면 충족이다."""
    return (
        rent.median_deposit <= p.max_deposit,
        rent.median_rent <= p.max_rent,
        commute.minutes <= p.max_commute_min,
        rent.fallback == "dong",
    )


def outcome(
    code: str,
    p: Persona,
    rent: RentFacts,
    commute: CommuteResult,
    km_to_dest: Mapping[str, float],
    s: Settings,
) -> Outcome:
    """운임 거리 = 동의 가장 가까운 역 → 목적지 역 최단거리. 걷는 편이 빠른 동은 운임이 없다."""
    if commute.mode == "walk_only":
        km, fare = 0.0, 0
    elif commute.nearest_station in km_to_dest:
        km = km_to_dest[commute.nearest_station]
        fare = subway_fare(km, s.fare)
    else:
        raise ValueError(f"운임 거리: 역 {commute.nearest_station}에서 목적지 역에 닿지 않는다")
    return Outcome(
        adm_cd10=code,
        median_rent=rent.median_rent,
        median_deposit=rent.median_deposit,
        budget_fit_share=rent.budget_fit_share,
        minutes=commute.minutes,
        met=conditions_met(rent, commute, p),
        fare_km=km,
        fare_won=fare,
    )
