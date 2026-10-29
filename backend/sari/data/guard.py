"""적재 단위별 행 수 급감 가드(docs/plan.md 3장 운영).

같은 단위(예: 계약월)의 행 수가 직전 적재보다 MAX_DROP 넘게 줄면 그 단위는 교체하지 않는다.
이번에 받지 않은 단위는 건드리지 않으므로 최근 3개월 재수집은 막히지 않는다.
"""

from collections.abc import Mapping
from dataclasses import dataclass

MAX_DROP = 0.5


@dataclass(frozen=True)
class UnitPlan:
    replace: list[str]
    held: list[str]


def plan_unit_replacements(
    previous: Mapping[str, int], incoming: Mapping[str, int], max_drop: float = MAX_DROP
) -> UnitPlan:
    replace, held = [], []
    for unit in sorted(incoming):
        before = previous.get(unit, 0)
        dropped = before > 0 and incoming[unit] < before * (1 - max_drop)
        (held if dropped else replace).append(unit)
    return UnitPlan(replace=replace, held=held)
