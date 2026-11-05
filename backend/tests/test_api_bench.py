"""S4 요청 경로 벤치(sari.api.bench). 작은 DB로 늘 돌리고, 100만 건 측정은 SARI_BENCH=1일 때만."""

import os

import pytest

from sari.api.bench import run

ADMIN_DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN_DSN, reason="TEST_DATABASE_URL이 없어 건너뛴다")


def test_bench_times_the_full_request_path_on_a_small_db():
    result = run(ADMIN_DSN or "", rows=3000, repeats=3)

    assert result["rent_contract_rows"] == 3000
    assert result["statuses"] == {"200": 3}
    assert 0 < result["full_request"]["p50_ms"] <= result["full_request"]["max_ms"]
    assert result["rent_sql_with_connect"]["p95_ms"] > 0


@pytest.mark.skipif(os.environ.get("SARI_BENCH") != "1", reason="100만 건 벤치: SARI_BENCH=1")
def test_full_request_p95_within_budget_at_one_million_contracts():
    result = run(ADMIN_DSN or "", rows=1_000_000, repeats=50)

    assert result["statuses"] == {"200": 50}
    assert result["full_request"]["p95_ms"] < 800  # plan S4 배포 기준을 로컬 상한으로 쓴다


def test_buildings_bench_times_the_full_request_path_on_a_small_db():
    from sari.api.bench_buildings import run as run_buildings

    result = run_buildings(ADMIN_DSN or "", rows=3000, per_dong=6, repeats=3)

    assert result["buildings"] == 427 * 6
    assert result["statuses"] == {"200": 3}
    assert result["target_dongs_per_request"] == 10
    assert 0 < result["full_request"]["p50_ms"] <= result["full_request"]["max_ms"]
    assert result["building_sql_with_connect"]["p95_ms"] > 0


@pytest.mark.skipif(os.environ.get("SARI_BENCH") != "1", reason="서울 규모 벤치: SARI_BENCH=1")
def test_buildings_p95_within_budget_at_seoul_scale():
    from sari.api.bench_buildings import run as run_buildings

    result = run_buildings(ADMIN_DSN or "", rows=1_000_000, per_dong=100, repeats=50)

    assert result["statuses"] == {"200": 50}
    assert result["full_request"]["p95_ms"] < 1000  # plan S6b 수락 기준(따뜻한 상태 p95 ≤ 1초)
