"""S8b 참가자 분석(docs/eval/kpi-protocol.md 3.3·4장).

- KPI 4: 참가자마다 기존 방식(A) 시간 − 서비스(B) 시간. 평균과 부트스트랩 95% 신뢰구간(시뮬레이션과
  같은 kpi.bootstrap_ci, 같은 시드). 판정은 구간 하한 > 0분.
- 만족도(5점)·SUS: 평균과 신뢰구간. SUS는 표준 채점. 판정은 평균 ≥ X_s, 평균 ≥ X_sus(점 추정).
- KPI 3 참가자 판정: 조건별 "맞다" 비율(판정 없음, 시뮬레이션 KPI 3 옆에 보고).
- 순서 상쇄: 같은 참가자가 두 도구를 모두 쓰므로 차이는 참가자 안에서 짝짓는다.
  과제·도구 짝과 순서는 순서 4가지를 번호대로 돌려 상쇄한다. 순서별 수·균형 여부·번호와
  다른 순서를 쓴 참가자·순서별 KPI 4(설명용)를 함께 낸다. 추정량은 바꾸지 않는다.
- 통근 외부 정답: 모델 − 자기 보고의 치우침·평균절대오차만 낸다(버스 이용자 따로). 개별 값은 결과에
  남기지 않는다.
"""

import math
from collections.abc import Mapping, Sequence
from typing import Any

from sari.eval.kpi import CONDITIONS, bootstrap_ci
from sari.eval.participants import ORDERS, Participant, expected_order

MIN_PARTICIPANTS = 5  # D6: 팀 밖 5명 이상
# 통근 오차 묶음이 이보다 작으면 통계를 비운다(한두 명의 평균은 그 사람의 값이 된다)
MIN_GROUP = 3


def sus_score(responses: Sequence[int]) -> float:
    """표준 SUS: (홀수 문항 − 1) + (5 − 짝수 문항)의 합 × 2.5. 0~100."""
    if len(responses) != 10:
        raise ValueError(f"SUS는 10문항이다: {len(responses)}")
    if any(not 1 <= r <= 5 for r in responses):
        raise ValueError("SUS 응답은 1~5다")
    odd = sum(r - 1 for r in responses[0::2])
    even = sum(5 - r for r in responses[1::2])
    return (odd + even) * 2.5


def _mean(values: Sequence[float]) -> float | None:
    return math.fsum(values) / len(values) if values else None


def stat(values: Sequence[float], n_boot: int, seed: int) -> dict[str, Any]:
    """{"n", "mean", "ci"}: kpi.summarize의 통계와 같은 모양."""
    ci = bootstrap_ci(values, n_boot, seed)
    return {"n": len(values), "mean": _mean(values), "ci": None if ci is None else list(ci)}


def _errors(
    people: Sequence[Participant], model: Mapping[str, float | None], min_group: int
) -> dict[str, Any]:
    errors = [
        (p.commute_bus, m - p.commute_minutes)
        for p in people
        if p.commute_minutes is not None and (m := model.get(p.id)) is not None
    ]
    if len(errors) < min_group:
        return {"n": len(errors), "bias": None, "mae": None}
    return {
        "n": len(errors),
        "bias": _mean([e for _, e in errors]),
        "mae": _mean([abs(e) for _, e in errors]),
    }


def commute_check(
    people: Sequence[Participant],
    model_minutes: Mapping[str, float | None],
    min_group: int = MIN_GROUP,
) -> dict[str, Any]:
    """오차 = 통근 모델(집 행정동 대표점 → 역) − 자기 보고(분). 집계값만 돌려준다.

    묶음(전체·버스 안 씀·버스 씀)의 짝이 min_group보다 적으면 수만 싣고 통계는 None이다.
    하위 묶음(버스 안 씀·버스 씀) 하나라도 1~(min_group − 1)명이면 두 하위 묶음을 모두 숨긴다.
    전체와 큰 묶음이 공개되면 n·평균의 뺄셈으로 작은 묶음의 값이 복원되기 때문이다
    (subgroups_suppressed = True). 한쪽이 0명이면 다른 쪽이 전체와 같아 숨기지 않는다.

    model_minutes에 없거나 None인 참가자(모델로 닿지 않음)는 n_no_model로 센다.
    """
    reported = [p for p in people if p.commute_minutes is not None]
    no_model = sum(model_minutes.get(p.id) is None for p in reported)
    subway = _errors([p for p in reported if not p.commute_bus], model_minutes, min_group)
    bus = _errors([p for p in reported if p.commute_bus], model_minutes, min_group)
    suppressed = any(0 < g["n"] < min_group for g in (subway, bus))
    if suppressed:
        subway, bus = ({"n": g["n"], "bias": None, "mae": None} for g in (subway, bus))
    return {
        "n_reported": len(reported),
        "n_no_model": no_model,
        "all": _errors(reported, model_minutes, min_group),
        "subway_only": subway,
        "bus": bus,
        "subgroups_suppressed": suppressed,
    }


def _service_first(order: int) -> bool:
    return ORDERS[order][0][1] == "B"


def _orders(people: Sequence[Participant]) -> dict[str, Any]:
    diff = {p.id: p.a_minutes - p.b_minutes for p in people}
    by_order = {o: [diff[p.id] for p in people if p.order == o] for o in ORDERS}
    counts = {str(o): len(v) for o, v in by_order.items()}
    # 번호대로 돌렸을 때의 순서별 수(5명이면 2/1/1/1). 이와 같으면 불균형이어도 계획서대로다.
    rotation = {str(o): sum(expected_order(p.id) == o for p in people) for o in ORDERS}
    return {
        "counts": counts,
        "rotation_counts": rotation,
        "balanced": len(set(counts.values())) == 1,
        "deviations": sorted(p.id for p in people if p.order != expected_order(p.id)),
        "kpi4_by_order": {str(o): _mean(v) for o, v in by_order.items()},
        "kpi4_service_first": _mean([diff[p.id] for p in people if _service_first(p.order)]),
        "kpi4_service_second": _mean([diff[p.id] for p in people if not _service_first(p.order)]),
    }


def _at_least(value: float | None, threshold: float | None) -> bool | None:
    return None if value is None or threshold is None else value >= threshold


def analyze(
    people: Sequence[Participant],
    model_minutes: Mapping[str, float | None],
    *,
    n_boot: int,
    seed: int,
    satisfaction_min: float | None,
    sus_min: float | None,
) -> dict[str, Any]:
    """JSON으로 그대로 쓸 수 있는 참가자 분석. 기준값이 None(계획서 TODO)이면 그 판정은 None."""
    if not people:
        raise ValueError("분석할 참가자가 없다")

    def s(values: Sequence[float]) -> dict[str, Any]:
        return stat(values, n_boot, seed)

    kpi4 = s([p.a_minutes - p.b_minutes for p in people])
    service = s([float(p.b_satisfaction) for p in people])
    sus = s([sus_score(p.sus) for p in people])
    return {
        "n": len(people),
        "orders": _orders(people),
        "kpi4": kpi4,
        "satisfaction": {
            "service": service,
            "existing": s([float(p.a_satisfaction) for p in people]),
            "diff": s([float(p.b_satisfaction - p.a_satisfaction) for p in people]),
        },
        "sus": sus,
        "kpi3_judged": {
            c: s([float(p.judged[i]) for p in people]) for i, c in enumerate(CONDITIONS)
        },
        "commute_check": commute_check(people, model_minutes),
        "decisions": {
            "min_participants_met": len(people) >= MIN_PARTICIPANTS,
            "kpi4_improved": None if kpi4["ci"] is None else kpi4["ci"][0] > 0,
            "satisfaction_met": _at_least(service["mean"], satisfaction_min),
            "sus_met": _at_least(sus["mean"], sus_min),
        },
        "settings": {
            "n_boot": n_boot,
            "boot_seed": seed,
            "satisfaction_min": satisfaction_min,
            "sus_min": sus_min,
            "min_participants": MIN_PARTICIPANTS,
        },
    }
