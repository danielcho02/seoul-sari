"""헤드라인 기준선 4개(plan S8a의 ①~③ + ④)와 보조 기준선 2개(⑤⑥, #56 6a).

①~④는 사람이 흔히 쓰는 정보만 쓰고 엔진의 통근 모델·점수·예산 비율은 쓰지 않는다.
⑤⑥은 PRD 11장의 "월세가 낮은 순"·"통근시간이 짧은 순"이다. ⑥은 엔진의 통근 모델로 정렬하므로
(직선거리로 정렬하면 ①과 같다) 순환 비교이고, 헤드라인 판정에 넣지 않는다.

"예산 안" = 그 동의 면적 구간 보증금 중앙값 ≤ 최대 보증금이고 월세 중앙값 ≤ 최대 월세다.
시세는 엔진과 같은 값(표본이 적으면 구·서울 대체값)을 쓰고, 시세가 없으면 예산 밖이다.
동률은 월세 중앙값 → 보증금 중앙값 → 행정동 코드 순이다(①은 직선거리, ⑥은 통근 분 다음에).
"""

from collections.abc import Collection, Iterable, Mapping

from sari.commute.calc import haversine_km
from sari.eval.personas import Persona
from sari.eval.protocol import Task
from sari.recommend import AreaFacts, RentFacts

BASELINES = ("B1", "B2", "B3", "B4")  # 헤드라인(계획서 2.3~2.6)
AUX_BASELINES = ("B5", "B6")  # 보조(판정 없음)
# ④의 통근 반경 = 최대 통근(분) × 이 속도 / 60. 문 앞에서 문 앞까지 직선거리 기준 평균 속도의
# 가정값이다(출처 없는 어림값, 계획서 2.3에 근거를 적었다). 엔진 통근 모델의 값이 아니다.
COMMUTE_PROXY_KMH = 15
LABELS = {
    "B1": "① 직선거리 최근접 예산 안 동",
    "B2": "② 목적지·인접 구 최저 월세 동",
    "B3": "③ 같은 노선 예산 안 최저 월세 동",
    "B4": "④ 통근 반경(직선거리) 안 예산 안 최저 월세 동",
    "B5": "⑤ 예산 안 월세 최저 동",
    "B6": "⑥ 예산 안 통근 최단 동",
}


def in_budget(rent: RentFacts | None, p: Persona | Task) -> bool:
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
        (haversine_km(p.lat, p.lng, *points[code]), r.median_rent, r.median_deposit, code)
        for code, f in facts.items()
        if code in points and (r := f.rent) and in_budget(r, p)
    ]
    return min(near)[-1] if near else None


def cheapest_near_gu(facts: Mapping[str, AreaFacts], near_gus: Collection[str]) -> str | None:
    """② 목적지가 있는 구와 인접 구에서 월세 중앙값이 가장 낮은 동. 계획대로 예산은 보지 않는다."""
    return _cheapest([code for code in facts if code[:5] in near_gus], facts)


def cheapest_on_line(
    p: Persona, facts: Mapping[str, AreaFacts], line_dongs: Iterable[str]
) -> str | None:
    """③ 목적지 역과 같은 노선의 역이 폴리곤 안에 있는 동 가운데 예산 안에서 가장 싼 동."""
    ok = [code for code in line_dongs if code in facts and in_budget(facts[code].rent, p)]
    return _cheapest(ok, facts)


def cheapest_within_commute_radius(
    p: Persona, facts: Mapping[str, AreaFacts], points: Mapping[str, tuple[float, float]]
) -> str | None:
    """④ 목적지와의 직선거리가 통근 반경(최대 통근 × COMMUTE_PROXY_KMH) 안인 예산 안 최저 월세 동"""
    radius_km = p.max_commute_min * COMMUTE_PROXY_KMH / 60
    ok = [
        code
        for code, f in facts.items()
        if code in points
        and in_budget(f.rent, p)
        and haversine_km(p.lat, p.lng, *points[code]) <= radius_km
    ]
    return _cheapest(ok, facts)


def _in_budget_with_commute(
    p: Persona, facts: Mapping[str, AreaFacts], minutes: Mapping[str, float]
) -> list[tuple[str, RentFacts]]:
    return [
        (code, r)
        for code, f in facts.items()
        if code in minutes and (r := f.rent) and in_budget(r, p)
    ]


def rent_sorted(
    p: Persona, facts: Mapping[str, AreaFacts], minutes: Mapping[str, float]
) -> list[str]:
    """⑤·월세 순 목록: 예산 안이고 통근 값이 있는 동을 월세 → 보증금 → 코드 순으로. 최대 통근은
    보지 않는다. ⑤ = 1위."""
    ok = _in_budget_with_commute(p, facts, minutes)
    return [code for *_, code in sorted((r.median_rent, r.median_deposit, c) for c, r in ok)]


def commute_sorted(
    p: Persona, facts: Mapping[str, AreaFacts], minutes: Mapping[str, float]
) -> list[str]:
    """⑥·통근 순 목록: 같은 동을 통근 모델 분 → 월세 → 보증금 → 코드 순으로. ⑥ = 1위."""
    ok = _in_budget_with_commute(p, facts, minutes)
    ranked = sorted((minutes[c], r.median_rent, r.median_deposit, c) for c, r in ok)
    return [code for *_, code in ranked]
