"""S8b 참가자 분석(docs/eval/kpi-protocol.md 3.3·4장). 번호는 PRD 8장 K1~K10이다.

- K1 탐색 시간(#56 5행): 참가자별 단축률 1 − 서비스(B) 시간 ÷ 기존 방식(A) 시간의 중앙값. 판정은
  중앙값 ≥ K1_TARGET(50%). 15분 안에 못 끝낸 과제는 15분으로 센다(#56 1행). 부트스트랩 95% 구간
  (중앙값 재표본, 부록)과 도구별 시간 중앙값·완료율을 함께 낸다.
- K2 과제 성공률(#56 2·3행): 과제마다 분모 3(후보 칸 수), 판정 스크립트가 유효하다고 한 후보 수 ÷ 3.
  못 고른 칸은 실패다. 유효 동이 MIN_VALID_DONGS곳 미만인 과제는 뺀다. 판정은 서비스 평균 ≥
  K2_TARGET이고 기존 방식 평균보다 높다(점 추정). 참가자 판정으로 같은 값을 따로 내고, 두 판정이
  다른 비율(고른 칸 기준)을 공개한다. 스크립트 판정이 없으면(과제 목적지 역 미정) K2 판정은 보류다.
- K3 사용한 앱 수(#57 council 결정): 도구마다 진행자가 센 앱·사이트 수. 판정은 서비스(B) 중앙값
  ≤ K3_TARGET(1). 기존 방식(A) 중앙값과 서비스 과제 중 값이 1인 비율을 함께 낸다. A는 부동산
  앱과 지도 앱 두 가지를 안내받으므로 A와의 차이는 일부가 과제 안내에서 나온다.
- K9 빈 결과 회복률(#57): 분모 = 서비스 과제 중 빈 결과 화면이 뜬 과제(칩·직접 조정·시도 안 함
  모두), 분자 = 조건을 넓혀 후보를 1곳 이상 얻은 과제. 조건을 바꿔 보지 않고 끝난 과제(none,
  시간 초과·포기)는 분모에 들고 회복하지 못한 것으로 센다. 분모가 MIN_K9_N 미만이면 k/n만 내고
  판정은 보류(None)다. 경로(칩·직접·시도 안 함)별 k/n을 따로 낸다. 서비스에만 있어 비교가 없고,
  K9 회복은 K2 성공이 아니다.
- 만족도(5점)·K4 SUS: 평균과 신뢰구간. SUS는 표준 채점. 판정은 평균 ≥ X_s, 평균 ≥ X_sus(점 추정).
- 순서 상쇄: 과제·도구 짝과 순서는 순서 4가지를 번호대로 돌려 상쇄한다. 순서별 수·균형 여부·번호와
  다른 순서를 쓴 참가자·순서별 K1(설명용)을 함께 낸다. 추정량은 바꾸지 않는다.
- K5 통근 외부 정답: 모델 − 자기 보고의 치우침·평균절대오차·±5분 이내 비율만 낸다(버스 이용자
  따로). 개별 값은 결과에 남기지 않는다.
"""

import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from sari.eval.kpi import bootstrap_ci
from sari.eval.participants import (
    K9_PATHS,
    ORDERS,
    TOOLS,
    Participant,
    expected_order,
    task_of,
)
from sari.eval.protocol import (
    K1_TARGET,
    K2_TARGET,
    K3_TARGET,
    K9_TARGET,
    MIN_K9_N,
    MIN_PARTICIPANTS,
    MIN_VALID_DONGS,
    N_CANDIDATES,
    TASK_LIMIT_MIN,
)

# 통근 오차 묶음이 이보다 작으면 통계를 비운다(한두 명의 평균은 그 사람의 값이 된다)
MIN_GROUP = 3
WITHIN_MIN = 5.0  # PRD 8장 K5: 오차 ±5분 이내 비율

# 참가자 → 도구(a·b) → 후보 칸마다 판정 스크립트의 유효 여부(못 고른 칸은 None)
Validity = Mapping[str, Mapping[str, tuple[bool | None, ...]]]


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


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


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
        return {"n": len(errors), "bias": None, "mae": None, "within": None}
    return {
        "n": len(errors),
        "bias": _mean([e for _, e in errors]),
        "mae": _mean([abs(e) for _, e in errors]),
        "within": _mean([float(abs(e) <= WITHIN_MIN) for _, e in errors]),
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
        subway, bus = (
            {"n": g["n"], "bias": None, "mae": None, "within": None} for g in (subway, bus)
        )
    return {
        "n_reported": len(reported),
        "n_no_model": no_model,
        "all": _errors(reported, model_minutes, min_group),
        "subway_only": subway,
        "bus": bus,
        "subgroups_suppressed": suppressed,
    }


def _reduction(p: Participant) -> float:
    """K1 단축률: 1 − 서비스 시간 ÷ 기존 방식 시간(시간은 0보다 크다, 검증기가 지킨다)."""
    return 1 - p.b_minutes / p.a_minutes


def _service_first(order: int) -> bool:
    return ORDERS[order][0][1] == "B"


def _orders(people: Sequence[Participant]) -> dict[str, Any]:
    by_order = {o: [_reduction(p) for p in people if p.order == o] for o in ORDERS}
    counts = {str(o): len(v) for o, v in by_order.items()}
    # 번호대로 돌렸을 때의 순서별 수(9명이면 3/2/2/2). 이와 같으면 불균형이어도 계획서대로다.
    rotation = {str(o): sum(expected_order(p.id) == o for p in people) for o in ORDERS}
    return {
        "counts": counts,
        "rotation_counts": rotation,
        "balanced": len(set(counts.values())) == 1,
        "deviations": sorted(p.id for p in people if p.order != expected_order(p.id)),
        "k1_by_order": {str(o): _median(v) for o, v in by_order.items()},
        "k1_service_first": _median([_reduction(p) for p in people if _service_first(p.order)]),
        "k1_service_second": _median(
            [_reduction(p) for p in people if not _service_first(p.order)]
        ),
    }


def _k1(people: Sequence[Participant], n_boot: int, seed: int) -> dict[str, Any]:
    reductions = [_reduction(p) for p in people]
    ci = bootstrap_ci(reductions, n_boot, seed, statistic=statistics.median)
    return {
        "reduction": {
            "n": len(reductions),
            "median": _median(reductions),
            "ci": None if ci is None else list(ci),
        },
        "minutes": {
            "a": _median([p.a_minutes for p in people]),
            "b": _median([p.b_minutes for p in people]),
        },
        "completed": {
            t: stat([float(getattr(p, f"{t}_completed")) for p in people], n_boot, seed)
            for t in TOOLS
        },
    }


def _rate(slots: Sequence[bool | None]) -> float:
    """후보 칸 N_CANDIDATES개 가운데 맞은 칸의 비율. 못 고른 칸(None)은 실패다."""
    return sum(slot is True for slot in slots) / N_CANDIDATES


def _k2(
    people: Sequence[Participant],
    validity: Validity | None,
    valid_dongs: Mapping[str, int] | None,
    n_boot: int,
    seed: int,
) -> dict[str, Any]:
    excluded = sorted(t for t, n in (valid_dongs or {}).items() if n < MIN_VALID_DONGS)
    # 남는 (참가자, 도구) 과제
    runs = [(p, t) for p in people for t in TOOLS if task_of(p.order, t) not in excluded]

    def per_tool(judged: Callable[[Participant, str], Sequence[bool | None]]) -> dict[str, Any]:
        return {
            tool: stat([_rate(judged(p, t)) for p, t in runs if t == tool], n_boot, seed)
            for tool in TOOLS
        }

    def mine(p: Participant, t: str) -> tuple[bool | None, ...]:
        return getattr(p, f"{t}_self")

    script: dict[str, Any] = dict.fromkeys(TOOLS)
    pairs: list[tuple[bool, bool]] = []
    if validity is not None:
        missing = sorted(p.id for p in people if p.id not in validity)
        if missing:  # 빠뜨린 참가자를 조용히 실패로 세지 않는다
            raise ValueError(f"판정 스크립트 결과가 없는 참가자: {missing}")
        script = per_tool(lambda p, t: validity[p.id][t])
        pairs = [
            (m, v)
            for p, t in runs
            for m, v in zip(mine(p, t), validity[p.id][t], strict=True)
            if m is not None and v is not None
        ]
    return {
        "script": script,
        "self": per_tool(mine),
        "disagree": {"n": len(pairs), "share": _mean([float(m != s) for m, s in pairs])},
        "valid_dongs": None if valid_dongs is None else dict(valid_dongs),
        "excluded_tasks": excluded,
    }


def _k3(people: Sequence[Participant]) -> dict[str, Any]:
    b_apps = [float(p.b_apps) for p in people]
    return {
        "n": len(people),
        "a_median": _median([float(p.a_apps) for p in people]),
        "b_median": _median(b_apps),
        "b_one_share": _mean([float(v == 1) for v in b_apps]),
    }


def _k9(people: Sequence[Participant]) -> dict[str, Any]:
    empty = [p for p in people if p.b_empty]
    recovered = sum(p.b_recovered is True for p in empty)
    by_path = {
        path: {
            "n": sum(p.b_relax_path == path for p in empty),
            "recovered": sum(p.b_relax_path == path and p.b_recovered is True for p in empty),
        }
        for path in K9_PATHS
    }
    return {
        "n_empty": len(empty),
        "n_recovered": recovered,
        "rate": recovered / len(empty) if empty else None,
        "by_path": by_path,
    }


def _k9_met(k9: Mapping[str, Any]) -> bool | None:
    """분모가 MIN_K9_N 미만이면 판정하지 않는다(k/n만 보고)."""
    return None if k9["n_empty"] < MIN_K9_N else _at_least(k9["rate"], K9_TARGET)


def _k2_met(k2: Mapping[str, Any]) -> bool | None:
    service, existing = k2["script"]["b"], k2["script"]["a"]
    if service is None or existing is None or None in (service["mean"], existing["mean"]):
        return None
    s, e = _exact(service["mean"]), _exact(existing["mean"])
    return s >= K2_TARGET and s > e


def _exact(value: float) -> float:
    # k/3 비율 평균의 부동소수 오차(0.8999…)가 경계 판정을 뒤집지 않게 한다
    return round(value, 9)


def _at_least(value: float | None, threshold: float | None) -> bool | None:
    return None if value is None or threshold is None else _exact(value) >= threshold


def analyze(
    people: Sequence[Participant],
    model_minutes: Mapping[str, float | None],
    *,
    validity: Validity | None,
    valid_dongs: Mapping[str, int] | None,
    n_boot: int,
    seed: int,
    satisfaction_min: float | None,
    sus_min: float | None,
    rent_period: Sequence[str | None] | None = None,
) -> dict[str, Any]:
    """JSON으로 그대로 쓸 수 있는 참가자 분석. 기준값이 None(계획서 TODO)이면 그 판정은 None.

    validity·valid_dongs·rent_period는 판정 스크립트(run.candidate_validity) 결과다. validity가
    None이면 K2 스크립트 판정을 보류한다(참가자 판정은 그대로 낸다). rent_period(K2를 판정한
    월세 통계 기간 [시작, 끝])는 settings에 그대로 싣는다.
    """
    if not people:
        raise ValueError("분석할 참가자가 없다")
    # 부트스트랩 재표본은 값의 순서에 달려 있다. 원자료 행 순서와 무관하게 참가자 번호 순으로 둔다.
    people = sorted(people, key=lambda p: p.id)

    def s(values: Sequence[float]) -> dict[str, Any]:
        return stat(values, n_boot, seed)

    k1 = _k1(people, n_boot, seed)
    k2 = _k2(people, validity, valid_dongs, n_boot, seed)
    k3, k9 = _k3(people), _k9(people)
    service = s([float(p.b_satisfaction) for p in people])
    sus = s([sus_score(p.sus) for p in people])
    median = k1["reduction"]["median"]
    return {
        "n": len(people),
        "orders": _orders(people),
        "k1": k1,
        "k2": k2,
        "k3": k3,
        "k9": k9,
        "satisfaction": {
            "service": service,
            "existing": s([float(p.a_satisfaction) for p in people]),
            "diff": s([float(p.b_satisfaction - p.a_satisfaction) for p in people]),
        },
        "sus": sus,
        "commute_check": commute_check(people, model_minutes),
        "decisions": {
            "min_participants_met": len(people) >= MIN_PARTICIPANTS,
            "k1_met": _at_least(median, K1_TARGET),
            "k2_met": _k2_met(k2),
            "k3_met": k3["b_median"] <= K3_TARGET,
            "k9_met": _k9_met(k9),
            "satisfaction_met": _at_least(service["mean"], satisfaction_min),
            "sus_met": _at_least(sus["mean"], sus_min),
        },
        "settings": {
            "n_boot": n_boot,
            "boot_seed": seed,
            "satisfaction_min": satisfaction_min,
            "sus_min": sus_min,
            "min_participants": MIN_PARTICIPANTS,
            "task_limit_min": TASK_LIMIT_MIN,
            "k1_target": K1_TARGET,
            "k2_target": K2_TARGET,
            "k3_target": K3_TARGET,
            "k9_target": K9_TARGET,
            "min_k9_n": MIN_K9_N,
            "min_valid_dongs": MIN_VALID_DONGS,
            "k2_rent_period": None if rent_period is None else list(rent_period),
        },
    }
