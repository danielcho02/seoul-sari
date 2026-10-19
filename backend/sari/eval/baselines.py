"""사람이 흔히 쓰는 정보만 쓰는 기준선 3개(plan S8a). 엔진의 통근 모델·점수·예산 비율은 쓰지 않는다.

"예산 안" = 그 동의 면적 구간 보증금 중앙값 ≤ 최대 보증금이고 월세 중앙값 ≤ 최대 월세다.
시세는 엔진과 같은 값(표본이 적으면 구·서울 대체값)을 쓰고, 시세가 없으면 예산 밖이다.
동률은 행정동 코드 순.
"""

from collections.abc import Collection, Iterable, Mapping

from sari.commute.calc import haversine_km
from sari.eval.personas import Persona
from sari.recommend import AreaFacts, RentFacts

BASELINES = ("B1", "B2", "B3")
LABELS = {
    "B1": "① 직선거리 최근접 예산 안 동",
    "B2": "② 목적지·인접 구 최저 월세 동",
    "B3": "③ 같은 노선 예산 안 최저 월세 동",
}


def in_budget(rent: RentFacts | None, p: Persona) -> bool:
    return (
        rent is not None and rent.median_deposit <= p.max_deposit and rent.median_rent <= p.max_rent
    )


def _cheapest(codes: Iterable[str], facts: Mapping[str, AreaFacts]) -> str | None:
    """월세 중앙값이 가장 낮은 동(같으면 보증금 중앙값, 그다음 코드 순)."""
    priced = [(r.median_rent, r.median_deposit, code) for code in codes if (r := facts[code].rent)]
    return min(priced)[2] if priced else None


def nearest_in_budget(
    p: Persona, facts: Mapping[str, AreaFacts], points: Mapping[str, tuple[float, float]]
) -> str | None:
    """① 목적지와 행정동 대표점의 직선거리가 가장 가까운 예산 안 동."""
    near = [
        (haversine_km(p.lat, p.lng, *points[code]), code)
        for code, f in facts.items()
        if code in points and in_budget(f.rent, p)
    ]
    return min(near)[1] if near else None


def cheapest_near_gu(facts: Mapping[str, AreaFacts], near_gus: Collection[str]) -> str | None:
    """② 목적지가 있는 구와 인접 구에서 월세 중앙값이 가장 낮은 동. 계획대로 예산은 보지 않는다."""
    return _cheapest([code for code in facts if code[:5] in near_gus], facts)


def cheapest_on_line(
    p: Persona, facts: Mapping[str, AreaFacts], line_dongs: Iterable[str]
) -> str | None:
    """③ 목적지 역과 같은 노선의 역이 폴리곤 안에 있는 동 가운데 예산 안에서 가장 싼 동."""
    ok = [code for code in line_dongs if code in facts and in_budget(facts[code].rent, p)]
    return _cheapest(ok, facts)
