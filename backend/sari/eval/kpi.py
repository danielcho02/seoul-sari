"""시뮬레이션 지표(KPI 1·2, 조건 충족률), 지배 비율, 부트스트랩 95% 신뢰구간, 사전 등록 판정
(docs/eval/kpi-protocol.md).

이름: KPI 1 월 추정 주거비, KPI 2 편도 통근시간은 시뮬레이션 지표다(PRD 8장의 K1·K2와 다르다).
옛 "KPI 3 조건 충족률"은 PRD 8장 K 번호와 겹치지 않게 번호 없이 "조건 충족률"(cond_rate)로 부르는
시뮬레이션 보조 지표다(#56 결정). 판정 규칙(계획서 2.6)은 그대로다.

빈 추천은 실패다(D6): 지배 비율과 조건 충족률의 분모에서 빼지 않는다. KPI 1·2의 평균 차이는 값이
있는 쌍에서만 내고, 빈 추천 수는 요약에 항상 함께 싣는다.

조건 충족률 헤드라인(지배 비율·판정에 쓴다)은 통근 조건을 뺀 3개(보증금·월세·면적)다. 통근 조건은
엔진 자신의 하드 필터와 같아 엔진이 늘 맞추기 때문이다. 4개 조건 값은 cond_rate_with_commute다.

헤드라인(rone·legal_cap·baseline_nonempty·decisions)은 기준선 ①~④(BASELINES)만 본다. 보조 기준선
⑤⑥(aux_baselines)과 상위 5 보조표(top5)는 판정 없이 함께 낸다(#56 6a).
"""

import math
import random
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sari.commute.calc import CommuteResult
from sari.eval.baselines import AUX_BASELINES, BASELINES, COMMUTE_PROXY_KMH
from sari.eval.fare import subway_fare
from sari.eval.personas import Persona
from sari.eval.protocol import COMMUTE_DAYS, TOP_N, Settings
from sari.recommend import MIN_BUDGET_SHARE, RentFacts

ARMS = ("engine", *BASELINES, *AUX_BASELINES)
TOP_LISTS = ("engine", "rent", "commute")  # 엔진 순위·월세 순·통근 순 상위 TOP_N
WON_PER_MAN = 10_000


@dataclass(frozen=True)
class Outcome:
    """한 페르소나에게 한 방법(엔진·기준선)이 고른 동의 지표."""

    adm_cd10: str
    cost: float  # KPI 1 월 추정 주거비(만원), R-ONE 고정 전환율
    cost_cap: float  # 같은 값을 법정 상한 전환율로(민감도)
    minutes: float  # KPI 2 편도 통근(분)
    met: tuple[bool, bool, bool, bool]  # 조건 충족률의 조건: 보증금, 월세, 통근, 면적
    fare_km: float
    fare_won: int  # 편도 운임

    @property
    def conditions(self) -> float:
        """4개 조건 충족률(통근 포함, cond_rate_with_commute)."""
        return sum(self.met) / len(self.met)

    @property
    def conditions_ex_commute(self) -> float:
        """조건 충족률 헤드라인(cond_rate): 통근 조건을 뺀 3개 조건 충족률."""
        deposit, rent, _, area = self.met
        return (deposit + rent + area) / 3


@dataclass(frozen=True)
class PersonaResult:
    persona: Persona
    arms: Mapping[str, Outcome | None]  # ARMS → 고른 동의 지표, 비었으면 None
    # TOP_LISTS → 상위 TOP_N 동의 지표(보조표). 짧거나 비어 있을 수 있다.
    top: Mapping[str, tuple[Outcome, ...]] = field(default_factory=dict)


def monthly_cost(rent: RentFacts, rate_pct: float, fare_won: int) -> float:
    """월세 중앙값 + 보증금 중앙값 × 전환율 / 12 + 왕복 운임 × 22일(만원)."""
    commute = fare_won * 2 * COMMUTE_DAYS / WON_PER_MAN
    return rent.median_rent + rent.median_deposit * rate_pct / 1200 + commute


def conditions_met(
    rent: RentFacts, commute: CommuteResult, p: Persona
) -> tuple[bool, bool, bool, bool]:
    """사용자가 넣은 조건만 센다. 면적은 그 구간 계약이 동 단위 표본(30건) 이상이면 충족이다."""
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
        cost=monthly_cost(rent, s.rate_pct[p.area_band], fare),
        cost_cap=monthly_cost(rent, s.legal_cap_pct, fare),
        minutes=commute.minutes,
        met=conditions_met(rent, commute, p),
        fare_km=km,
        fare_won=fare,
    )


def dominates(engine: Outcome | None, baseline: Outcome | None, *, cap: bool = False) -> bool:
    """엔진이 KPI 1·2·조건 충족률 어느 것도 나쁘지 않다. 엔진이 비면 실패, 기준선만 비면 엔진이
    지지 않는다."""
    if engine is None:
        return False
    if baseline is None:
        return True
    e_cost, b_cost = (engine.cost_cap, baseline.cost_cap) if cap else (engine.cost, baseline.cost)
    return (
        e_cost <= b_cost
        and engine.minutes <= baseline.minutes
        and engine.conditions_ex_commute >= baseline.conditions_ex_commute
    )


def _fmean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def bootstrap_ci(
    values: Sequence[float],
    n_boot: int,
    seed: int,
    statistic: Callable[[Sequence[float]], float] = _fmean,
) -> tuple[float, float] | None:
    """통계량(기본 평균)의 퍼센타일 부트스트랩 95% 신뢰구간(단위 재표본). 값이 없으면 None."""
    if n_boot < 2:
        raise ValueError(f"n_boot는 2 이상이어야 한다: {n_boot}")
    if not values:
        return None
    rng = random.Random(seed)  # noqa: S311 - 재현 가능한 재표본(암호 용도 아님)
    n = len(values)
    stats = [statistic(rng.choices(values, k=n)) for _ in range(n_boot)]
    cuts = statistics.quantiles(stats, n=40, method="inclusive")  # 2.5%, 5%, …, 97.5%
    return cuts[0], cuts[-1]


def _stat(values: list[float], s: Settings) -> dict[str, Any]:
    ci = bootstrap_ci(values, s.n_boot, s.boot_seed)
    return {
        "n": len(values),
        "mean": math.fsum(values) / len(values) if values else None,
        "ci": None if ci is None else list(ci),
    }


def _conditions(o: Outcome | None, *, commute: bool = False) -> float:
    if o is None:  # 빈 추천은 충족한 조건이 없다
        return 0.0
    return o.conditions if commute else o.conditions_ex_commute


def _versus(results: Sequence[PersonaResult], b: str, s: Settings, *, cap: bool) -> dict[str, Any]:
    """엔진 1위 − 기준선 b의 짝지은 차이와 지배 비율."""

    def cost(o: Outcome) -> float:
        return o.cost_cap if cap else o.cost

    pairs = [(r.arms["engine"], r.arms[b]) for r in results]
    both = [(e, o) for e, o in pairs if e is not None and o is not None]
    return {
        "dominance": _stat([float(dominates(e, o, cap=cap)) for e, o in pairs], s),
        "kpi1": _stat([cost(e) - cost(o) for e, o in both], s),
        "kpi2": _stat([e.minutes - o.minutes for e, o in both], s),
        "cond_rate": _stat([_conditions(e) - _conditions(o) for e, o in pairs], s),
        "cond_rate_with_commute": _stat(
            [_conditions(e, commute=True) - _conditions(o, commute=True) for e, o in pairs], s
        ),
    }


def _scenario(results: Sequence[PersonaResult], s: Settings, *, cap: bool) -> dict[str, Any]:
    def cost(o: Outcome) -> float:
        return o.cost_cap if cap else o.cost

    out: dict[str, Any] = {b: _versus(results, b, s, cap=cap) for b in BASELINES}
    every = [
        all(dominates(r.arms["engine"], r.arms[b], cap=cap) for b in BASELINES) for r in results
    ]
    out["all"] = {"dominance": _stat([float(v) for v in every], s)}
    cheapest = []
    for r in results:
        engine = r.arms["engine"]
        costs = [cost(o) for b in BASELINES if (o := r.arms[b]) is not None]
        if engine is not None and costs:
            cheapest.append(cost(engine) - min(costs))
    out["cheapest"] = {"kpi1": _stat(cheapest, s)}
    return out


def _baseline_nonempty(results: Sequence[PersonaResult], s: Settings) -> dict[str, Any]:
    """민감도: 기준선이 빈 페르소나를 뺀 지배 비율·조건 충족률(빈 기준선을 엔진 승으로 세지
    않는다)."""
    out: dict[str, Any] = {}
    for b in BASELINES:
        pairs = [(r.arms["engine"], o) for r in results if (o := r.arms[b]) is not None]
        out[b] = {
            "dominance": _stat([float(dominates(e, o)) for e, o in pairs], s),
            "cond_rate": _stat([_conditions(e) - _conditions(o) for e, o in pairs], s),
        }
    return out


def _aux_baselines(results: Sequence[PersonaResult], s: Settings) -> dict[str, Any]:
    """보조 기준선 ⑤⑥: 헤드라인과 같은 틀(R-ONE 고정 전환율)이지만 판정하지 않는다."""
    return {
        b: _versus(results, b, s, cap=False) | {"empty": sum(r.arms[b] is None for r in results)}
        for b in AUX_BASELINES
    }


def _top5(results: Sequence[PersonaResult], s: Settings) -> dict[str, Any]:
    """상위 5 보조표: 목록마다 페르소나별 KPI 1·2 평균을 낸 뒤 페르소나에 걸친 평균(판정 없음).

    빈 목록은 값에서 빼고 수(empty)를 싣는다. 5개보다 짧은 목록은 있는 만큼 평균하고 수(short)를
    싣는다.
    """
    out: dict[str, Any] = {}
    for key in TOP_LISTS:
        lists = [r.top.get(key, ()) for r in results]
        filled = [picks for picks in lists if picks]
        out[key] = {
            "kpi1": _stat([_fmean([o.cost for o in picks]) for picks in filled], s),
            "kpi2": _stat([_fmean([o.minutes for o in picks]) for picks in filled], s),
            "short": sum(0 < len(picks) < TOP_N for picks in lists),
            "empty": len(lists) - len(filled),
        }
    return out


def _judge(stat: Mapping[str, Any], rule: Callable[[list[float]], bool]) -> bool | None:
    return None if stat["ci"] is None else rule(stat["ci"])


def _decisions(
    rone: Mapping[str, Any], s: Settings, empty_share: float, baseline_empty: Mapping[str, int]
) -> dict[str, Any]:
    """트레이드오프형 성공 기준(D6): KPI 1은 가장 싼 기준선 대비 +X1 이내, KPI 2·조건 충족률은
    개선. 기준선 ①~④만 본다.

    KPI 1·2 판정은 추천이 나온 페르소나만 보므로 빈 추천 비율을 판정 옆에 항상 싣는다. 기준선이 비면
    엔진이 지지 않은 것으로 세므로 기준선별 빈 결과 수도 싣는다(민감도는 baseline_nonempty).
    """
    return {
        "engine_empty_share": empty_share,
        "baseline_empty": dict(baseline_empty),
        "kpi1_within_margin": _judge(
            rone["cheapest"]["kpi1"], lambda ci: ci[1] <= s.kpi1_margin_man
        ),
        "kpi2_improved": {b: _judge(rone[b]["kpi2"], lambda ci: ci[1] < 0) for b in BASELINES},
        "cond_rate_improved": {
            b: _judge(rone[b]["cond_rate"], lambda ci: ci[0] > 0) for b in BASELINES
        },
    }


def _settings_echo(s: Settings) -> dict[str, Any]:
    return {
        "weights": dict(s.weights),
        "rate_pct": dict(s.rate_pct),
        "rate_month": s.rate_month,
        "legal_cap_pct": s.legal_cap_pct,
        "max_commute_choices": list(s.max_commute_choices),
        "kpi1_margin_man": s.kpi1_margin_man,
        "min_budget_share": MIN_BUDGET_SHARE,  # 엔진 하드 필터의 예산 안 계약 비율 하한(조정 대상)
        "commute_proxy_kmh": COMMUTE_PROXY_KMH,  # 기준선 ④의 직선거리 속도 가정값
        "top_n": TOP_N,  # 상위 5 보조표
        "fare": {
            "base_won": s.fare.base_won,
            "base_km": s.fare.base_km,
            "steps": [list(step) for step in s.fare.steps],
        },
        "commute_days": COMMUTE_DAYS,
        "n_boot": s.n_boot,
        "boot_seed": s.boot_seed,
    }


def summarize(results: Sequence[PersonaResult], s: Settings) -> dict[str, Any]:
    """JSON으로 그대로 쓸 수 있는 요약. rone = 기준 시나리오, legal_cap = 전환율 민감도,
    baseline_nonempty = 빈 기준선을 뺀 민감도(여기까지와 decisions가 헤드라인, 기준선 ①~④),
    aux_baselines = 보조 기준선 ⑤⑥, top5 = 상위 5 보조표(둘 다 판정 없음)."""
    if not results:
        raise ValueError("요약할 페르소나 결과가 없다")
    rone = _scenario(results, s, cap=False)
    empty = sum(r.arms["engine"] is None for r in results)
    baseline_empty = {b: sum(r.arms[b] is None for r in results) for b in BASELINES}
    return {
        "n_personas": len(results),
        "engine_empty": empty,
        "rone": rone,
        "legal_cap": _scenario(results, s, cap=True),
        "baseline_nonempty": _baseline_nonempty(results, s),
        "aux_baselines": _aux_baselines(results, s),
        "top5": _top5(results, s),
        "decisions": _decisions(rone, s, empty / len(results), baseline_empty),
        "settings": _settings_echo(s),
    }
