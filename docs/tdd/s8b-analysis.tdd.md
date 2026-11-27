# S8b 분석 코드(실행 전에 만들 수 있는 부분) — TDD 기록

> 2026-11-27 #57(PR #106)이 참가자 분석을 K1·K2로 바꾸면서 `engine_conditions`·`kpi3_judged`와 관련 테스트를 지웠다. 아래 표의 옛 키·테스트 이름은 작성 당시 기록이고, 지금 정의는 `docs/eval/kpi-protocol.md`가 원본이다(`SUS_MIN`도 이제 68).

## 1. 근거와 범위

- 계획: [개발 계획](../plan.md) S8b, [KPI 실험 계획서](../eval/kpi-protocol.md) 2.5·2.6·3장·4장(사전 등록), [S8a TDD](s8a-kpi.tdd.md) 6장 "남은 일".
- 이 PR은 실제 KPI 실행·보고를 하지 않는다. 합성 데이터로만 돌렸고 실데이터·실제 결과는 보지 않았다. `docs/eval/kpi-report.example.md`는 합성 예시이며 맨 위에 "합성 데이터 예시 — 실제 결과 아님"이라고 적었다.
- 계획서의 지표 정의·판정 기준은 바꾸지 않았다. `protocol.py`에는 계획서 4장·7장에 이미 TODO로 있던 X_s·X_sus 자리(`SATISFACTION_MIN`·`SUS_MIN`, 값은 `None`)만 더했다.
- 요청과 계획서가 다른 두 곳은 계획서를 따랐다(PR 본문 "계획서 질문").
  - 카카오맵 20쌍 오차 통계: D6이 뺐다. 계획서 3.3에 따라 참가자 자기 보고를 외부 정답으로 쓴다.
  - 참가자 무작위 ID: 계획서 3.4는 P01 형식의 번호를 쓰고, 3.1은 순서를 번호대로 돌린다.

## 2. 산출물

| 파일 | 내용 |
|---|---|
| `backend/sari/eval/participants.py` | 익명 원자료 CSV 형식(`COLUMNS`), 검증기, 순서표(`ORDERS`), 번호별 순서 |
| `backend/sari/eval/participant_kpi.py` | SUS(표준 채점), KPI 4, 만족도, KPI 3 참가자 판정, 순서 상쇄 보고, 통근 오차 통계, 4장 판정 |
| `backend/sari/eval/report.py` | 보고서 Markdown 렌더링(판정 요약, 실행 정보, 시뮬레이션 표·민감도, 참가자, 통근 외부 정답, 계획서와 달라진 점, 차트) |
| `backend/sari/eval/synthetic.py` | 합성 페르소나 결과·참가자·통근 모델 값(시드 고정) |
| `backend/sari/eval/charts.py` | 참가자 차트 4개(`participant_chart_specs`). 기존 `_spec`과 같은 색·규칙을 쓴다 |
| `backend/sari/eval/kpi.py` | `summary.engine_conditions`(엔진 1위의 조건별 충족 비율, 참가자 판정 옆에 둔다) |
| `backend/sari/eval/run.py` | 하위 명령 `report`·`check-participants`·`participants-template`, `participant_model_minutes` |
| `docs/eval/kpi-report.example.md` | `report --synthetic 20261103` 출력(합성 예시). 테스트가 명령 출력과 바이트 단위로 같음을 확인한다 |

```
cd backend
uv run python -m sari.eval.run participants-template --out ../data/participants/participants.csv
uv run python -m sari.eval.run check-participants ../data/participants/participants.csv
uv run python -m sari.eval.run report --sim ../data/eval/heldout --participants ../data/participants/participants.csv \
    --changes ../data/participants/changes.md --out ../docs/eval/kpi-report.md
```

## 3. 수락 기준 ↔ 테스트

| 수락 기준(요청·계획서) | 테스트 |
|---|---|
| 원자료에 이름·연락처·주소 열이 없다(3.4) | `test_the_schema_has_no_name_contact_or_address_column` |
| 금지 열은 명확한 오류로 실패한다 | `test_a_personal_data_column_is_refused_by_name`(15가지), `test_an_unknown_column_is_refused`, `test_a_missing_column_is_refused`, `test_duplicate_columns_and_rows_with_extra_cells_are_refused` |
| 참가자는 번호(P01)만 | `test_participant_ids_are_numbers_not_names_and_unique` |
| 목적지는 역 이름만, 집은 구·행정동 이름만 | `test_addresses_are_refused_where_only_a_dong_or_station_name_is_allowed`, `test_real_dong_and_station_names_with_digits_are_accepted`, `test_chosen_dongs_are_dong_names_only` |
| 연락처 값은 어느 칸에서도 거부하고 되풀이하지 않는다 | `test_a_phone_number_or_email_in_any_cell_is_refused_without_echoing_it`, `test_phone_numbers_in_other_formats_are_refused`, `test_unknown_headers_that_look_personal_are_not_echoed` |
| 형식이 틀리면 행·열과 함께 모두 알린다 | `test_out_of_range_values_are_refused_with_row_and_column`, `test_all_problems_are_reported_at_once`, `test_a_cp949_file_gives_a_clear_error` |
| SUS 표준 공식(3.3) | `test_sus_uses_the_standard_scoring`(손계산 5가지), `test_sus_needs_ten_answers_between_1_and_5` |
| KPI 4 = 기존 − 서비스, 부트스트랩은 `kpi.bootstrap_ci` 재사용 | `test_kpi4_is_the_paired_existing_minus_service_time`, `test_kpi4_with_all_positive_differences_is_improved` |
| 만족도·SUS 평균, KPI 3 판정 비율 | `test_satisfaction_and_sus_means`, `test_kpi3_judged_is_the_share_of_yes_per_condition`, `test_constant_values_have_a_degenerate_ci` |
| 4장 판정(KPI 4 하한 > 0, 평균 ≥ X_s·X_sus, 5명 이상) | `test_decisions_follow_the_preregistered_participant_rules`, `test_kpi4_is_improved_only_when_the_ci_lower_bound_is_above_zero`, `test_thresholds_are_inclusive`, `test_undecided_thresholds_give_no_decision` |
| 과제·도구 짝과 순서 상쇄(3.1) | `test_orders_follow_the_protocol_rotation_by_participant_number`, `test_orders_are_counted_and_balance_is_reported`, `test_unbalanced_orders_and_off_rotation_participants_are_flagged`, `test_an_order_with_no_participant_has_no_mean` |
| 통근 외부 정답은 오차 통계만 | `test_commute_check_reports_bias_and_mae_split_by_bus_use`, `test_commute_check_keeps_no_individual_values`, `test_groups_smaller_than_three_are_suppressed`, `test_a_small_subgroup_cannot_be_recovered_by_subtraction`(3/1·7/1·1/3·6/2), `test_subgroups_are_shown_when_both_have_three_or_more`, `test_an_empty_subgroup_does_not_hide_the_other`, `test_hidden_subgroups_are_explained_and_listed_as_a_change`, `test_the_commute_section_shows_only_error_statistics`, `test_cli_report_computes_commute_error_statistics_from_the_model`(DB) |
| 통근 모델 값은 엔진과 같은 함수 | `test_participant_model_minutes_use_the_engine_commute_model`(DB), `..._stop_on_unknown_dongs_and_skip_unknown_stations`, `..._are_none_when_unreachable`, `test_cli_report_stops_cleanly_on_an_unknown_home_dong` |
| 차트는 charts.py 방식·색 | `test_participant_charts_follow_the_same_rules`(라이트·다크), `test_participant_charts_mark_zero_and_the_preregistered_thresholds` |
| 판정은 결과의 `decisions`를 그대로 렌더링 | `test_simulation_decisions_are_rendered_from_the_summary`, `test_participant_decisions_and_pending_thresholds` |
| "계획서와 달라진 점" 절 | `test_too_few_participants_and_off_rotation_orders_are_listed_as_changes`, `test_a_tuning_or_dirty_run_is_listed_as_a_change`, `test_team_written_changes_are_included`, `test_an_undecided_sus_threshold_is_listed_as_a_change`, `test_a_clean_heldout_run_lists_no_automatic_changes` |
| 합성 보고서 맨 위 표시 | `test_a_synthetic_report_starts_with_the_banner`, `test_a_real_report_has_no_banner` |
| 같은 시드면 같은 표(재현성) | `test_synthetic_data_is_reproducible_by_seed`, `test_same_seed_gives_the_same_report`, `test_same_seed_gives_the_same_analysis`, `test_the_committed_example_is_the_synthetic_report_of_the_example_seed` |
| 기존 `run.py` 진입점 확장 | `test_cli_renders_a_synthetic_report_and_its_charts`, `test_cli_checks_a_participant_file`, `test_cli_writes_an_empty_participant_template`, `test_the_simulation_entry_point_still_needs_its_split`, 기존 `test_eval_run.py` 23개 그대로 통과 |

## 4. RED → GREEN

| 커밋 | 단계 | 결과 |
|---|---|---|
| (작업 중) | RED | `test_eval_participant_kpi.py` 수집 오류(`ModuleNotFoundError: sari.eval.participant_kpi`), `test_engine_condition_shares_count_empty_picks_as_unmet` 실패, `test_eval_report.py` 예시 파일 없음 |
| `3a21544` | GREEN | eval 테스트 전체 통과 |
| `ed41c06` | RED → GREEN(리뷰) | 보안 리뷰 테스트 15개 실패 → 통과, 소수 묶음·입력 덮어쓰기 테스트 5개 실패 → 통과 |

참가자 검증기 테스트는 먼저 썼지만 첫 실행 전에 구현을 함께 넣어 RED 실행 기록이 없다.

## 5. 커버리지와 검증

- 로컬 PostGIS(apt `postgresql-16-postgis-3`, Docker 없음)로 DB 테스트까지 돌렸다. `TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres`.
- `uv run pytest --cov=sari --cov-fail-under=80`: 913 통과, 2 건너뜀, 전체 97%.
  - 새 모듈: participants 100%, participant_kpi 100%, report 100%, synthetic 100%, charts 100%, kpi 100%. run 98%(미커버 줄은 S8a의 빈 DB 오류·경고 출력과 `__main__`).
- `uv run ruff check .`, `uv run ruff format --check .`: 통과. `uv run pyright sari`: 0 errors. 의존성 변경 없음(`requirements.txt` 일치).
- 차트 색은 S8a에서 `validate_palette.js`로 검증한 `#2a78d6`(라이트)·`#3987e5`(다크)와 같은 `THEMES`를 쓴다. 계열이 하나라 CVD 쌍 검사는 해당 없다. 차트마다 수치 축은 하나이고 직접 라벨을 단다.

## 6. 리뷰

python-reviewer와 security-reviewer 역할의 독립 리뷰를 한 번씩 받았다. 둘 다 계획서 정의와 다른 계산은 찾지 못했다(SUS, KPI 4 부호·판정, 부트스트랩 설정, 순서표).

| 등급 | 지적 | 처리 |
|---|---|---|
| HIGH | 주소 패턴이 `종로3가`·`을지로3가`·`종로1·2·3·4가동`·`신길3동`을 거부한다 | 띄어 쓴 번호·번지·호·지번만 주소로 본다. 실제 이름 8개 테스트 |
| MEDIUM | 고른 동 칸에 사람 이름·부분 주소가 들어간다 | `…동`·`…가` 형식만 받는다 |
| MEDIUM | 전화번호 형식 빈틈(`010 - 1234 - 5678`, `82 10…`) | 한 칸에 숫자가 8개 이상이면 연락처로 거부 |
| MEDIUM | 모르는 열 이름(머리글이 없으면 첫 줄 전체)이 오류에 그대로 나온다 | 수상한 열 이름은 "n번째 열"로만 알린다 |
| MEDIUM | 역 이름 오류가 그 글을 되풀이하고, 서울 밖 역(판교)이면 보고서가 멈춘다 | 역이 풀리지 않으면 "모델 값 없음"으로 세고 글을 옮기지 않는다. 모르는 구·동은 참가자 번호만 알리고 멈춘다 |
| MEDIUM | n = 1인 버스 묶음의 치우침이 그 사람의 오차다 | 3명 미만 묶음은 수만 싣고 통계를 비운다 |
| MEDIUM | 판정 테스트가 `"충족" in "미충족"`으로 늘 통과한다 | 판정 칸 전체를 비교 |
| LOW | CP949 파일 오류, `report --out`이 입력을 덮어쓸 수 있음, 옛 summary.json의 `KeyError`, P00·P001, `:g` 반올림, 템플릿 폴더, 조건 상수 중복 | 모두 고침 |
| LOW | 손계산 대신 구현을 되풀이한 판정 테스트 | 차이 4·5·6·7분 손계산 사례 추가 |
| MEDIUM(적대 리뷰 1라운드) | 하위 묶음을 따로 숨겨 `전체`와 `버스 안 씀`의 뺄셈으로 숨긴 `버스 씀` 값이 복원된다 | 하위 묶음 하나라도 1~2명이면 두 하위 묶음을 모두 숨긴다(전체만). 숨기면 5.1에 자동으로 올린다 |
| LOW(적대 리뷰 1라운드) | 숫자 칸의 긴 소수(7.333333333)가 전화번호로 거부된다 | 연락처 검사는 글 칸에만. 숫자 칸은 형식·범위 검사 |
| LOW(적대 리뷰 1라운드) | 5명을 번호대로 돌린 2/1/1/1을 "계획서와 달라진 점"으로 올린다 | 번호대로 돌린 수(`rotation_counts`)와 다를 때만 올린다 |
| LOW(적대 리뷰 1라운드) | CLAUDE.md에 원자료 위치가 없다 | `data/participants/` 아래에 두라고 적었다 |
| 그대로 둠 | 순서별 KPI 4 평균은 순서마다 2명(목표 8명)이라 개인 값에 가깝다 | 탐색시간은 통근과 달리 민감하지 않고 계획서 3.3의 상쇄 보고에 필요해 그대로 둔다 |

## 7. 남은 일

- 실데이터 검증 실행: 계획서 7장 TODO(X1·X_s·X_sus·전환율·시드 해시 등)를 채우고 서명표를 받은 뒤 `--split heldout` 1회 실행. 실행 기록(`heldout-runs.tsv`)을 커밋한다.
- 참가자 모집·테스트(팀 밖 5명 이상, 목표 8명): 과제 T1·T2의 목적지 역과 문구를 먼저 계획서에 덧붙인다. 원자료는 `participants-template`로 만들고 `check-participants`로 확인한 뒤 `data/participants/`(`.gitignore`, 커밋하지 않음)에 둔다.
- 팀 밖 기준선 공정성 검토(계획서 8장).
- 실제 보고서: `report --sim … --participants … --changes …`로 `docs/eval/kpi-report.md`를 만들고 차트를 그린다(`.charts.json`을 Vega-Lite로 렌더링).
- `check-participants`는 이름을 형식으로만 본다. 행정동·역 목록과의 대조는 `report`가 DB·그래프로 한다.
