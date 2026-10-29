from sari.data.guard import plan_unit_replacements


def test_unit_dropping_more_than_half_is_held():
    plan = plan_unit_replacements(previous={"2026-05": 1000}, incoming={"2026-05": 499})

    assert plan.replace == []
    assert plan.held == ["2026-05"]


def test_unit_dropping_exactly_half_is_replaced():
    plan = plan_unit_replacements(previous={"2026-05": 1000}, incoming={"2026-05": 500})

    assert plan.replace == ["2026-05"]
    assert plan.held == []


def test_new_unit_is_always_replaced():
    plan = plan_unit_replacements(previous={}, incoming={"2026-08": 10})

    assert plan.replace == ["2026-08"]


def test_monthly_recollection_of_last_three_months_is_not_blocked():
    # 24개월이 적재된 상태에서 최근 3개월만 다시 받는다. 늦게 들어온 신고로 행 수는 늘거나 같다.
    previous = {f"2025-{m:02d}": 900 for m in range(1, 13)} | {
        f"2026-{m:02d}": 900 for m in range(1, 13)
    }
    incoming = {"2026-07": 950, "2026-08": 900, "2026-09": 400}

    plan = plan_unit_replacements(previous=previous, incoming=incoming)

    # 50% 넘게 줄어든 2026-09만 막고 나머지는 교체한다.
    assert plan.replace == ["2026-07", "2026-08"]
    assert plan.held == ["2026-09"]
    # 이번에 받지 않은 21개월은 건드리지 않는다.
    assert len(plan.replace) + len(plan.held) == 3


def test_zero_previous_rows_never_blocks():
    plan = plan_unit_replacements(previous={"2026-01": 0}, incoming={"2026-01": 0})

    assert plan.replace == ["2026-01"]
