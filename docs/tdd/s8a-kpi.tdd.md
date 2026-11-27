# S8a KPI 실험 계획서·분석 뼈대 — TDD 기록

> 2026-11-27 #57(PR #106)이 지표 이름·키를 바꿨다(KPI 3 → 조건 충족률 `cond_rate`, KPI 4 → 참가자 K1, `kpi3_with_commute` → `cond_rate_with_commute`). 아래 표의 옛 이름·테스트 이름은 작성 당시 기록이고, 지금 정의는 `docs/eval/kpi-protocol.md`가 원본이다.

## 1. 근거와 범위

- 계획: [개발 계획](../plan.md) S8a·S8b. 결정 D6(C 혼합과 순환 평가를 막는 조건)이 S8a 절보다 우선한다. D6 본문은 `docs/decisions-d1-d3-d6`·`docs/contract-commute-legs` 브랜치의 plan.md에 있다.
- 기반: `feat/s4-area-api`(`e5b5674`). 엔진(`sari.recommend`)과 API(`sari.api.areas`)는 바꾸지 않았다.
- 계획서: [KPI 실험 계획서](../eval/kpi-protocol.md). 사전 등록 값은 `backend/sari/eval/protocol.py`다.
- 범위 밖:
  - 참가자 원자료 분석 코드(S8b): 공식은 계획서 3.3에 고정했다.
  - 차트 그리기(S8b).
  - plan.md S8a 절 고치기: D6 기록 브랜치가 main에 병합된 뒤 계획서를 가리키게 한다. 지금 고치면 그 브랜치와 충돌한다.

## 2. 사용자 여정

1. 팀원으로서 결과를 보기 전에 KPI 정의, 기준선, 판정 기준을 고정하고 싶다. 그래야 결과에 맞춰 기준을 바꿨다는 의심을 받지 않는다.
2. 분석 담당으로서 명령 한 번으로 페르소나 100명의 엔진 1위·기준선 4개 결과와 신뢰구간을 다시 만들고 싶다(시드 고정).
3. 검토자로서 검증용 페르소나가 조정에 쓰이지 않았고 빈 추천이 분모에서 빠지지 않았음을 확인하고 싶다.

## 3. 산출물

| 파일 | 내용 |
|---|---|
| `backend/sari/eval/fare.py` | 수도권 전철 거리비례 운임(공식 값, 출처 URL·확인일). 운임 거리 = 그래프 최단거리(km) |
| `backend/sari/eval/protocol.py` | 사전 등록 값과 TODO 6개. 빈 값이 있으면 `settings()`가 이름을 모두 알리고 멈춘다 |
| `backend/sari/eval/personas.py` | 하드 조건만 있는 `Persona`, 목적지 역 이름 풀기, 시드 생성기, 검증용 시드 커밋-공개 검사, 검증용 전용 목적지(공간 묶음, 2km 간격 검사) |
| `backend/sari/eval/baselines.py` | 기준선 ①②③④(사람이 쓰는 정보만, ④는 직선거리 통근 반경 15km/h) |
| `backend/sari/eval/kpi.py` | KPI 1~3, 지배 비율, 부트스트랩 95% 신뢰구간, 판정, R-ONE·법정 상한 두 시나리오 요약 |
| `backend/sari/eval/charts.py` | Vega-Lite 명세 4개(그리지 않는다) |
| `backend/sari/eval/run.py` | 역↔행정동·구 인접(PostGIS), 예산 표본, 엔진(API와 같은 함수), CSV/JSON 내보내기, 명령행, 검증용 시작 표식·실행 기록, git 커밋(`-dirty`) |
| `backend/tests/test_eval_*.py` | 5개 파일, 111개 테스트(실데이터 그래프 검사 1개는 그래프가 있을 때만) |
| `docs/eval/kpi-protocol.md` | 사전 등록 계획서(D6 조건, 판정 기준, 위협 요인, 참가자 절차·동의, 서명표) |

## 4. 작업별 RED → GREEN 기록

| 커밋 | 단계 | 실행한 명령 | 결과 |
|---|---|---|---|
| `9e36d49` | RED | `uv run pytest tests/test_eval_fare.py … tests/test_eval_run.py` | 수집 오류 5건, 모두 `ModuleNotFoundError: No module named 'sari.eval'` |
| `2b58609` | GREEN(일부) | `uv run pytest tests/test_eval_fare.py tests/test_eval_personas.py` | 39 통과. kpi·charts·run 테스트는 아직 RED |
| `12d9326` | GREEN | `uv run pytest tests/test_eval_*.py` → `uv run pytest --cov=sari --cov-fail-under=80` | 87 통과 → 전체 437 통과, 커버리지 96.24% |
| `896d905` | RED(리뷰 지적) | `uv run pytest tests/test_eval_*.py` | 13 실패 / 83 통과. 실패는 모두 아래 7장 지적 항목이다 |
| `15bbe27` | GREEN | `uv run pytest tests/test_eval_*.py` → `uv run pytest --cov=sari --cov-fail-under=80` | 96 통과 → 전체 446 통과, 커버리지 96.29% |
| `7a64782` | RED(Santa 리뷰, 8장) | `uv run pytest tests/test_eval_*.py` | 수집 오류 2건(`COMMUTE_PROXY_KMH`·`heldout_destinations` 없음), charts·run 6 실패 / 20 통과 |
| `a118f49` | GREEN | `uv run pytest tests/test_eval_*.py` → `uv run pytest --cov=sari --cov-fail-under=80` | 103 통과 → 전체 453 통과, 커버리지 96.35% |
| `4ba9824` | RED(Santa 2차, 9장) | `uv run pytest tests/test_eval_*.py` | personas 수집 오류(`min_split_gap_km` 없음), run·kpi 4 실패 / 51 통과 |
| `724ab8e` | GREEN | `uv run pytest tests/test_eval_*.py` → `uv run pytest --cov=sari --cov-fail-under=80` | 108 통과·1 건너뜀 → 전체 537 통과·2 건너뜀, 커버리지 96.41% |

## 5. 보장 목록

| # | 보장 | 테스트 | 종류 | 결과 |
|---|---|---|---|---|
| 1 | 어른 교통카드 운임이 공식 이용거리별 운임표 13칸과 같다(경계 "N km까지" 포함) | `test_adult_card_fare_matches_the_official_distance_table` | 단위 | PASS |
| 2 | 운임 구조가 설정값(가짜 파라미터)을 그대로 따르고, 간선 합의 부동소수 오차로 한 단위를 더 받지 않으며, 음수·NaN·무한대는 거부한다 | `test_fare_structure_…`, `test_floating_point_…`, `test_invalid_distance_…` | 단위 | PASS |
| 3 | 운임 거리는 가장 빠른 경로가 아니라 최단거리(km)다. 닿지 않는 역은 결과에 없다 | `test_fare_distance_is_the_shortest_km_…`, `test_unreachable_…`, `test_shortest_km_…` | 단위 | PASS |
| 4 | `Persona`에는 하드 조건만 있고 가중치 필드가 없다 | `test_persona_has_only_hard_conditions_…` | 단위 | PASS |
| 5 | 같은 시드면 같은 페르소나, 값은 주어진 목적지·예산·통근 후보에서만 나오고 목적지는 고르게 나뉜다 | `test_same_seed_…`, `test_values_come_only_…`, `test_destinations_are_spread_evenly` | 단위 | PASS |
| 6 | 조정용 경로는 검증용 시드를 거부하고, 검증용은 사전 등록 해시와 맞는 시드로만 돈다(해시가 없으면 거부) | `test_tuning_path_refuses_…`, `test_heldout_runs_only_…`, `test_cli_refuses_the_heldout_seed_on_the_tuning_split` | 단위·통합 | PASS |
| 7 | 검증용은 같은 출력 폴더나, 같은 시드 해시가 실행 기록(`docs/eval/heldout-runs.tsv`)에 있으면 다시 돌지 않는다. 기록은 커밋해야 다른 클론에서도 막힌다. 기록을 지우거나 커밋하지 않은 클론에서는 막지 못한다(코드가 커밋을 강제하지 않는다) | `test_cli_runs_the_heldout_split_only_once`, `test_heldout_run_is_logged_and_refused_in_another_folder`, `test_tuning_runs_are_not_logged` | 통합 | PASS |
| 8 | 목적지 역 이름이 없거나 둘 이상이거나 서울 밖이면 멈춘다. 사전 등록 목적지는 서로 다른 30개다 | `test_unknown_ambiguous_or_outside_seoul_…`, `test_protocol_lists_30_…` | 단위 | PASS |
| 9 | KPI 1 = 월세 + 보증금 × 전환율 ÷ 12 + 왕복 운임 × 22일. 걷는 동은 운임 0, 닿지 않는 역은 오류 | `test_monthly_cost_…`, `test_outcome_…`, `test_walk_only_…`, `test_unreachable_boarding_…` | 단위 | PASS |
| 10 | KPI 3 조건 4개의 경계값과 면적 조건(동 단위 표본) | `test_conditions_are_judged_…`(5가지) | 단위 | PASS |
| 11 | 지배 비율: 엔진이 비면 실패, 기준선만 비면 엔진이 지지 않음, 같으면 나쁘지 않음, KPI 3은 통근 조건을 뺀 헤드라인으로 비교, 민감도는 법정 상한 비용으로 판정 | `test_dominance_rules_…`, `test_dominance_uses_the_sensitivity_…` | 단위 | PASS |
| 12 | 부트스트랩: 두 점 [0, 1]의 구간은 (0, 1), 상수는 그 값, 같은 시드면 같은 구간, 값이 없으면 None | `test_bootstrap_ci_…` 4개 | 단위 | PASS |
| 13 | 빈 추천이 분모에 남는다. 손계산 4명의 지배 비율(0.5·0.75·0.5·모두 0.25)과 차이 평균이 맞다 | `test_summary_counts_empty_…`, `test_summary_differences_…`, `test_empty_recommendation_is_a_failure_in_the_denominator`(DB) | 단위·통합 | PASS |
| 14 | 판정이 사전 등록 규칙(KPI 1 ≤ X1, KPI 2·3 개선)과 같고, 짝이 없으면 판정하지 않는다 | `test_decisions_…`, `test_no_pairs_…` | 단위 | PASS |
| 15 | 기준선 ①②③④의 규칙(예산 안 정의, 인접 구, 같은 노선, 직선 통근 반경, 동률. ①은 거리 → 월세 → 보증금 → 코드) | `test_in_budget_…`, `test_b1_…`(2개), `test_b2_…`, `test_b3_…`, `test_b4_…` | 단위 | PASS |
| 16 | 사전 등록 값이 비면 실행을 막고, 전환율은 면적 구간 3개 모두가 있어야 하며, 법정 상한 = 기준금리 + 2%p다 | `test_settings_…` 3개, `test_cli_refuses_to_run_with_empty_placeholders` | 단위·통합 | PASS |
| 17 | 차트마다 수치 축 하나·행 축 하나, 색은 검증된 테마에서만, 추정값마다 직접 라벨, 짝 없는 행은 0으로 그리지 않음, JSON으로 직렬화된다 | `test_eval_charts.py` 8개 | 단위 | PASS |
| 18 | 예산 표본 = 통계 기간의 신규 월세 계약. 역↔폴리곤과 구 인접이 합성 폴리곤에서 손으로 센 값과 같다 | `test_budgets_are_…`, `test_world_maps_…` | 통합(DB) | PASS |
| 19 | 합성 DB에서 실제 엔진으로 끝까지 돌고, 엔진 1위가 API 1위와 같다(12명) | `test_simulation_runs_…`, `test_engine_arm_equals_the_api_top_result`, `test_engine_picks_meet_…` | 통합(DB) | PASS |
| 20 | CSV(Excel용 BOM)·JSON·차트 명세 내보내기와 명령행 조정용 실행 | `test_results_are_exported_…`, `test_cli_runs_a_tuning_split_and_records_the_data_vintage` | 통합(DB) | PASS |
| 21 | 음수 시드는 거부한다(`Random(-s)` = `Random(s)`라 검증용을 우회할 수 있다). 검증용 시드는 2**40 이상이어야 한다 | `test_negative_seeds_are_rejected`(2가지), `test_heldout_seed_must_be_too_large_…` | 단위 | PASS |
| 22 | 사전 등록 해시는 소문자 16진수 64자여야 한다(대문자·공백이면 조정용 거부가 꺼진다) | `test_settings_need_a_lowercase_hex_sha256_commitment`(3가지) | 단위 | PASS |
| 23 | 엔진 전환율이 없으면 멈춘다. 예산 표본은 API 입력 범위 안이다 | `test_missing_engine_conversion_rate_stops_the_run`, `test_budgets_stay_inside_the_api_input_range` | 통합(DB) | PASS |
| 24 | `summary.json`에 데이터 기준(통계 기간·계산일·엔진 전환율·예산 표본 수·그래프 sha256)이 남는다. 맞닿은 구가 없는 구는 경고한다 | `test_cli_runs_a_tuning_split_and_records_the_data_vintage` | 통합(DB) | PASS |
| 25 | 판정 옆에 빈 추천 비율이 있다 | `test_decisions_follow_the_preregistered_rules` | 단위 | PASS |
| 26 | 내보내기가 중간에 실패하면 폴더가 남지 않는다(검증용 "한 번만" 검사를 막지 않는다). 기준선은 행 축을 물려받지 않는다 | `test_a_failed_export_leaves_no_partial_output`, `test_every_chart_has_one_…` | 통합·단위 | PASS |
| 27 | KPI 3 헤드라인은 통근 조건을 뺀 3개, 4개 값은 `kpi3_with_commute`로 함께 낸다 | `test_summary_differences_…` | 단위 | PASS |
| 28 | 기준선별 빈 결과 수가 `decisions.baseline_empty`에 있고, 빈 기준선을 뺀 지배 비율·KPI 3 민감도(`baseline_nonempty`)를 낸다 | `test_summary_counts_empty_…`, `test_sensitivity_drops_personas_whose_baseline_is_empty` | 단위 | PASS |
| 29 | 검증용은 공간 묶음째 떼고(30곳이 묶음에 빠짐없이, 검증용 10곳), 조정용 페르소나에 나오지 않는다. 검증용 역이 조정용 역에서 2km 안이면 생성이 멈춘다. 실데이터 그래프가 있으면 30곳의 최소 간격이 2km 이상이다(그래프가 없으면 건너뜀) | `test_heldout_destinations_are_whole_spatial_clusters`, `test_a_heldout_station_too_close_…`, `test_real_destinations_keep_…`, `test_destinations_are_spread_evenly` | 단위 | PASS(실데이터 1개는 SKIP) |
| 30 | `settings`에 `min_budget_share`·`commute_proxy_kmh`·`git_sha`가 남는다. 작업 트리가 더러우면 `-dirty`, git이 없으면 `"unknown"`이고 실행은 계속된다 | `test_decisions_follow_…`, `test_cli_runs_a_tuning_split_…`, `test_git_sha_…`(3개) | 단위·통합 | PASS |
| 31 | 검증용은 계산 전에 시작 표식을 배타적으로 만든다. 표식이 이미 있으면(겹친 실행) 계산 전에 멈추고 결과 폴더를 만들지 않는다 | `test_an_overlapping_heldout_run_is_refused_before_computing`, `test_a_heldout_run_leaves_its_start_marker` | 통합 | PASS |
| 32 | `git_sha`는 추적하지 않는 파일(시작 표식 등)로 `-dirty`가 되지 않고, 추적하는 파일을 고치면 `-dirty`다(실제 임시 git 저장소). 검증용은 표식 전에 한 번 읽어 요약·실행 기록에 같은 값을 쓴다. 표식이 있으면 복구 순서를 알린다 | `test_git_sha_ignores_untracked_files_in_a_real_repo`, `test_heldout_run_reads_the_commit_once_before_claiming`, `test_an_overlapping_…` | 단위·통합 | PASS |

E2E(Playwright)는 해당 없다. 화면 없는 배치 분석이다.

## 6. 커버리지와 남은 일

- `uv run pytest --cov=sari --cov-fail-under=80`: 561 통과, 2 건너뜀(`SARI_BENCH` 벤치, 실데이터 그래프 검사), 전체 96.48%(2026-10-29 3차 재실행 `748b577`, DB 테스트 포함).
  - `sari/eval`은 kpi·fare·charts·baselines 100%, personas 99%, protocol 98%, run 97%다.
  - run의 미커버 줄은 빈 DB 오류 3곳, 경고 출력, 명령행 진입점이다.
- `uv run ruff check .`, `uv run ruff format --check .`: 통과. `uv run pyright sari`: 0 errors.
- 차트 색: dataviz `validate_palette.js`로 `#2a78d6`(라이트, 바탕 `#fcfcfb`)와 `#3987e5`(다크, 바탕 `#1a1a19`)를 검사해 ALL CHECKS PASS를 받았다(계열 하나라 CVD 쌍 검사는 해당 없음).
- 남은 일(팀): 계획서 7장 TODO 채우기, 팀 밖 기준선 검토, 서명표, 참가자 과제 문구, 실데이터에서 30개 역·25개 구 인접 확인.
- 남은 일(S8b): 검증용 1회 실행, 차트 그리기, 참가자 원자료 분석 코드(KPI 4, SUS, 통근 외부 정답).

## 7. 코드 리뷰(python-reviewer)

CRITICAL·HIGH는 없었다. MEDIUM·LOW는 아래처럼 처리했다(`896d905` RED → `15bbe27` GREEN).

| 등급 | 지적 | 처리 |
|---|---|---|
| MEDIUM | 음수 시드는 같은 수열을 내 검증용 시드 거부를 우회한다 | 음수 시드 거부 |
| MEDIUM | 작은 정수 시드는 해시로 되돌릴 수 있다. 해시 형식을 검사하지 않는다 | 검증용 시드 2**40 이상(`secrets.randbits(64)`로 고름), 해시는 소문자 16진수 64자 |
| MEDIUM | 엔진 전환율이 비면 주거비 점수가 조용히 바뀐다 | 멈춘다. 엔진 전환율은 `data.engine_rate`에 남긴다(엔진은 배포본처럼 DB 최신값, KPI 1은 고정값. 계획서 2.1) |
| MEDIUM | API가 거부할 예산의 페르소나 | 예산 표본을 API 입력 범위로 거른다 |
| MEDIUM | `summary.json`만으로는 어떤 데이터로 돌렸는지 모른다 | `data` 블록 추가 |
| MEDIUM | 판정이 빈 추천을 가린다 | `decisions.engine_empty_share` 추가. 빈 추천은 이미 지배 비율·KPI 3에서 실패로 센다 |
| LOW | 실패한 내보내기가 반쯤 쓴 폴더를 남긴다 | 다 만든 뒤에 쓴다 |
| LOW | 구 인접 허용치가 실데이터에 너무 작으면 기준선 ②가 조용히 좁아진다 | 맞닿은 구가 없는 구를 경고한다. 계획서 7장 확인 항목에도 넣었다 |
| LOW | 기준선 층이 행 축을 물려받아 행마다 끊겨 그려질 수 있다 | 행 축을 데이터 층에만 둔다 |
| LOW | 운임 거리는 가장 가까운 역 기준이고, 통근은 가까운 역 3개 중 가장 빠른 역 기준이다 | 모든 방법에 같은 규칙이라 그대로 두고 계획서 5장에 한계로 적었다 |

## 8. Santa 적대적 리뷰(2026-10-29)

판정은 NAUGHTY(평가가 엔진에 유리하게 기울어 있음)였다. `7a64782` RED → `a118f49` GREEN으로 모두 고쳤다.

| 등급 | 지적 | 처리 |
|---|---|---|
| MEDIUM | 기준선 ①~③이 최대 통근을 보지 않는데 KPI 3 통근 조건은 엔진 자신의 필터와 같다 | 기준선 ④(직선거리 통근 반경, 15km/h 가정값) 추가. KPI 3 헤드라인과 지배 비율은 통근 조건을 빼고 세고, 4개 값은 `kpi3_with_commute`로 함께 낸다. 계획서 5장에 "통근 조건은 엔진 자신의 필터"를 적었다 |
| MEDIUM | 기준선이 비면 엔진 승으로 세고, 그 수가 `decisions`에 없다 | `decisions.baseline_empty`(기준선별), 빈 기준선을 뺀 민감도 `baseline_nonempty` |
| MEDIUM | 조정용·검증용이 시드만 다르고 같은 데이터 풀이다 | 목적지 순서 3번째마다 10곳을 검증용 전용으로 뗐다. 계약 풀을 나누지 않는 이유와 남는 겹침은 계획서 5장에 적었다 |
| LOW | "한 번만"은 같은 출력 폴더에만 해당한다 | 시드 해시를 키로 한 실행 기록 `docs/eval/heldout-runs.tsv`(커밋, 추가만). 보장 #7 문구를 실제 범위로 고쳤다 |
| LOW | `settings`에 `MIN_BUDGET_SHARE`와 git SHA가 없다 | `min_budget_share`, `git_sha`(git이 없으면 `"unknown"`) |
| LOW | 기준선 ① 동률 규칙이 계획서와 다르다 | 코드를 (거리, 월세, 보증금, 코드)로 고쳤다 |

## 9. Santa 2차 리뷰(2026-10-29)

`4ba9824` RED → `724ab8e` GREEN.

| 등급 | 지적 | 처리 |
|---|---|---|
| MEDIUM | "3번째마다" 규칙은 검증용 역이 조정용 역에서 0.5~1.3km(강남–역삼, 종각–광화문 등)라 이웃을 사실상 조정한다 | 공간 묶음 11개 중 4개(10곳)를 묶음째 검증용으로. 2km 간격 규칙을 `generate`가 실행 때 그래프 좌표로 검사. 실데이터 테스트는 그래프가 커밋되지 않아 이 환경에서는 SKIP |
| LOW | `git_sha`가 더러운 작업 트리를 무시한다 | `git status --porcelain`이 비지 않으면 `-dirty`. `commute_proxy_kmh`도 기록 |
| LOW | 시작 때 검사·끝에 기록이라 겹친 두 실행이 모두 통과한다 | 계산 전에 시드 해시별 시작 표식을 `open(..., "x")`로 만든다. `.gitattributes`에 실행 기록 `merge=union` |

## 10. Santa 3차 리뷰(2026-10-29)

`17a8fca` RED → `748b577` GREEN. 전체 561 통과, 2 건너뜀, 커버리지 96.48%.

| 등급 | 지적 | 처리 |
|---|---|---|
| MEDIUM | 검증용 실행이 늘 `-dirty`를 남긴다(시작 표식·`data/derived`·옛 출력 폴더가 추적하지 않는 파일) | `git status --porcelain --untracked-files=no`. `git_sha()`를 표식 전에 한 번 불러 요약과 기록에 같은 값. 임시 git 저장소로 테스트 |
| LOW | 낡은 주석("중간 실패는 다시 돌릴 수 있다"), 표식 메시지에 복구 방법이 없다 | 주석 고침. 메시지에 "결과 폴더 확인 → 표식 삭제 → 보고서에 기록" |
