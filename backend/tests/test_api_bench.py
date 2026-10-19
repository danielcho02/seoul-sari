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
