# S7a 예상 월세 모델 — 테스트 보장표

키 없이 만들 수 있는 부분(데이터셋·분할·기준선·모델·평가·내보내기·CLI)만 다룬다. 실데이터 실행, R-ONE 전환율 적재, S6a 역 도보 특징, 적재 Lambda는 남은 일이다.

- 코드: `backend/sari/model/dataset.py`, `rent_model.py`, `synthetic.py`, `backend/sari/data/snapshot.py`(`area="derived"` 추가)
- 의존성: `[dependency-groups] model`(scikit-learn 1.9.1, numpy 2.5.4, pandas 3.0.6). `requirements.txt`는 그대로다(`uv export --no-dev --no-hashes --no-emit-project`로 확인). CI는 `uv sync --locked --group model`
- 테스트: `backend/tests/test_rent_model.py`(단위·합성 데이터·PostGIS 통합), `backend/tests/test_snapshot.py`
- 사용자 여정: 데이터 담당이 로컬 배치로 "보증금 X만원이면 예상 월세 Y만원"을 건물 × 면적 구간마다 만들어 `derived/`로 넘기고, 응답은 모델·기준선 중 어느 쪽 값인지 밝힌다(plan S7a, D5).

## 보장표

| 보장 | 근거(plan S7a·D5·데이터 규칙) | 테스트 |
|---|---|---|
| 시험 기간 = 미완성 최근 2개월(수집월·전달)을 뺀 그 앞 완전한 2개월. 학습은 그보다 앞 | 시간 분할 | `test_time_split_tests_two_complete_months_and_skips_incomplete_recent_two` |
| 학습에 시험·최근 달 행이 없고, 최근 달은 어느 쪽에도 없다 | 누설 | `test_split_keeps_test_and_recent_rows_out_of_training` |
| 시험 기간에 계약이 없으면(잘못된 as_of) 실패한다 | 조용한 실패 방지 | `test_split_fails_loudly_without_test_rows` |
| 시험 기간 이후의 월세·전환율을 망가뜨려도 모델·기준선 예측이 같다 | 누설, "미래 달을 특징으로 쓰지 않는다" | `test_test_period_and_later_data_cannot_change_predictions` |
| 표본 100건에서 보증금을 0→30,000만원으로 올리면 예측 월세가 오르지 않고, 보증금이 실제로 예측을 움직인다 | 수락 기준 3, D5 부호 테스트 | `test_raising_deposit_never_raises_predicted_rent` |
| 같은 데이터·seed → 같은 지표 | 수락 기준 1 | `test_same_data_and_seed_give_identical_metrics` |
| 같은 입력 → 같은 내보내기 파일(sha256) | 재현성 | `test_export_is_reproducible` |
| 시험 MAE가 10% 이상 낮을 때만 모델(정확히 10%는 모델, 90.01은 기준선) | 수락 기준 2 | `test_model_is_used_only_when_test_mae_is_at_least_10_percent_lower` (5가지) |
| 구조가 있는 합성 세계에서는 모델, 기준선 가정 세계에서는 기준선을 고르고 두 수치를 남긴다 | 결정 규칙 양방향 | `test_structured_world_adopts_the_model`, `test_group_median_world_keeps_the_baseline` |
| 기준선 = 법정동 × 유형 × 구간 환산월세 중앙값 − 보증금 × 학습 끝 전환율 ÷ 12(손 계산과 같다) | 기준선 정의 | `test_baseline_matches_hand_computation` |
| 표본 min_n 미만이면 구 → 서울 → 전체 중앙값 | S1b 대체 규칙 | `test_baseline_falls_back_to_gu_then_seoul_then_overall` |
| MAE·MAPE가 손 계산과 같다 | 지표 | `test_mae_and_mape_match_hand_computation` |
| 전환율은 계약월 이전 마지막 값을 쓰고 면적으로 규모 구간을 고른다. 없는 달이 있으면 실패한다 | S1b "마지막 값", 조용한 실패 방지 | `test_frame_converts_rent_with_last_known_rate_by_area_band`, `test_frame_rejects_months_without_a_known_rate` |
| 전세 행(월세 0)이 섞이면 실패한다 | 데이터 계약 | `test_frame_rejects_non_wolse_rows` |
| S6a 건물 특징: 역 도보시간을 붙이고, 건축연도는 빈 값만 채운다. 없으면 빈 값 | S6a 연결점 | `test_frame_takes_s6a_building_features`, `test_frame_without_building_features_keeps_walk_minutes_missing` |
| 건물 키는 지번을 4자리로 맞추고, 단독다가구·지번 없음은 키가 없다 | D1·D2 | `test_building_key_zero_pads_jibun` (4가지), `test_detached_houses_and_missing_jibun_have_no_building_key` |
| 내보내기: `derived/rent-model/<수집일>/`에 manifest(sha256)·예측·평가. 건물 × 구간마다 보증금 5단계, 예측이 단계마다 오르지 않음, `source`가 결정과 같음, 단독다가구 없음 | 수락 산출물, D5 출처 표시 | `test_export_writes_snapshot_manifest_with_building_band_deposit_grid` |
| `derived` 영역 스냅샷은 `raw`와 같은 형식이고 다른 영역 이름은 거부한다 | 3장 원본 스냅샷 규칙 | `test_derived_results_use_the_same_layout_under_derived`, `test_write_snapshot_rejects_unsafe_names[overrides4]` |
| CLI `train`·`evaluate`·`export`가 돈다 | 산출물 | `test_cli_runs_train_evaluate_export_on_synthetic_data` |
| DB에서 월세 계약(전세 제외)과 전환율을 읽는다. 전환율이 비면 CLI가 실패한다 | 데이터 계약 | `test_db_reader_returns_wolse_contracts_and_rates`, `test_cli_fails_loudly_when_conversion_rate_is_not_loaded` |
| API는 scikit-learn·pandas를 import하지 않는다 | 3장 Lambda 패키지 한도 | `test_api_does_not_import_the_model_stack` |
| 합성 데이터는 rent_contract 모양이고, 2025-09-30부터 건수가 절반 수준이며, seed가 같으면 같다 | 데이터 규칙 4 | `test_synthetic_rows_look_like_rent_contract`, `test_synthetic_counts_drop_to_about_half_from_2025_09_30`, `test_synthetic_generator_is_seeded` |
| 결정은 내보내는 모집단(건물 키가 있는 시험 행)으로 재고, 표본 30건 이상 유형에서 모델이 기준선보다 나쁘면 기준선 | 리뷰 H2 | `test_structured_world_adopts_the_model`, `test_a_housing_type_where_the_model_loses_is_reported` |
| 미완성 최근 달은 내보내기 바이트를 바꾸지 못하고, 다시 학습은 시험 기간까지 쓰며, 최근 12개월에 계약이 있는 건물만 내보낸다 | 리뷰 H1 | `test_export_ignores_incomplete_recent_months_and_refits_on_all_complete_months` |
| 기준선으로 결정되면 `source = baseline` 예측을 내보내고 보증금 단계마다 오르지 않는다 | 리뷰 H1, D5 기본 경로 | `test_baseline_decision_exports_baseline_predictions` |
| 내보내기에 입력 지문(행 수·첫·마지막 계약일·sha256)과 sklearn·numpy·pandas 버전을 남기고, 내용이 다른 스냅샷을 `--force` 없이 덮어쓰지 않는다(같은 내용은 그대로) | 리뷰 H3 | `test_export_records_an_input_fingerprint`, `test_export_refuses_to_overwrite_a_different_snapshot` |
| 기준선 MAE 0 이하, 결정 시험 행 100건 미만, 마지막 계약일이 as-of보다 31일 넘게 이르면 결정하지 않고 실패한다 | 리뷰 M2 | `test_decision_fails_closed_without_a_positive_baseline_mae`, `test_evaluation_fails_closed_with_too_few_test_rows`, `test_evaluation_fails_closed_when_data_stops_long_before_as_of` |
| 기준선은 학습 마지막 달까지 12개월만 쓴다 | santa 리뷰 MEDIUM, 데이터 규칙 4 | `test_baseline_uses_only_the_last_12_months_of_training` |
| 모델 MAE가 NaN이면 결정하지 않고 실패한다. `DATABASE_URL` 없이 DB를 읽으려 하면 실패한다 | santa 리뷰 LOW | `test_decision_fails_closed_when_model_mae_is_not_finite`, `test_cli_requires_database_url` |
| 첫 계약월~시험 끝 사이에 계약이 0건인 달이 있으면 평가·내보내기가 실패한다. 기준선 창은 데이터의 마지막 달이 아니라 `train_end`에 맞춘다 | santa 2차 MEDIUM | `test_evaluation_fails_when_a_contract_month_has_no_rows`(학습·학습 끝·시험 달 3가지), `test_baseline_window_ends_at_train_end_even_if_the_last_month_is_empty` |
| DB에서 갱신·신규갱신 빈 값 계약은 읽지 않는다 | 리뷰 M5, 데이터 규칙 4 | `test_db_reader_returns_wolse_contracts_and_rates` |
| 거래 건수를 인기 지표·특징으로 쓰지 않는다 | 데이터 규칙 4 | 리뷰 항목. 특징 목록(`FEATURES`)에 건수가 없다 |
| 내보내기 격자가 비었거나 예측에 NaN·inf가 있으면 쓰지 않고 실패한다. 0으로 잘린 행은 `extrapolated`, 기준선 예측은 `baseline_level`(beop·gu·seoul·overall)을 쓴다 | 리뷰 M1 | `test_export_fails_on_an_empty_grid`, `test_export_fails_on_non_finite_predictions`(2가지), `test_baseline_export_marks_zero_clipped_rows_and_the_fallback_level`, `test_model_export_has_no_baseline_level` |
| 학습은 최근 24개월만 쓴다(평가·내보내기·`train`) | 리뷰 M3 | `test_training_uses_at_most_the_last_24_months` |
| 전환율은 3개월까지만 이어 쓰고, 기준선 전환율은 `conversion_rate` 표에서 고르며, 쓴 달을 보고서에 남긴다 | 리뷰 M4 | `test_frame_rejects_a_conversion_rate_older_than_three_months`, `test_baseline_takes_its_rate_from_the_conversion_rate_table`, `test_baseline_refuses_a_stale_table_rate`, `test_report_records_the_conversion_rate_months_used` |
| S6a 건물 표 매칭률을 남기고 1% 밑이면 실패한다 | 리뷰 M6 | `test_frame_records_the_s6a_building_match_and_fails_near_zero`, `test_report_records_the_building_match` |
| `train`은 시험 지표도 보이고, 보고서에 코드 SHA가 있다 | 리뷰 L1·후속 | `test_cli_train_shows_test_metrics`, `test_report_records_the_code_sha` |

## TDD 증거

명령은 `backend/`에서 `TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres`로 돌렸다.

1. `7948c30` 의존성: `uv add --group model scikit-learn numpy pandas`. `uv export --no-dev --no-hashes --no-emit-project` 결과가 `requirements.txt`와 같았다.
2. RED(`e833de7`): `uv run --group model pytest -q tests/test_rent_model.py tests/test_snapshot.py`
   - `test_rent_model.py`는 수집 단계에서 `ModuleNotFoundError: No module named 'sari.model'`(구현 없음).
   - `test_snapshot.py`는 2개 실패: `TypeError: write_snapshot() got an unexpected keyword argument 'area'`.
3. GREEN(`cbb19a7`): 같은 명령으로 44개 통과. 처음 실행은 173초였다. 16개 OpenMP 스레드가 작은 합성 데이터에서 학습보다 비싸서(1회 4.6초 → 1스레드 0.9초) 테스트 모듈만 `threadpool_limits(1)`로 돌린다. 32초가 됐다.
   - 부호 테스트의 검출력: 같은 데이터로 단조 제약 없이 학습하면 표본 100건 중 56건에서 보증금을 올릴 때 예측이 오른다. 제약을 걸면 0건이다.
   - 합성 seed 1·7·11·23에서 구조 세계는 MAE 39~45% 감소(모델), 기준선 가정 세계는 −6.3~+1.3%(기준선)였다.
4. pyright(`2c9d8f2`): `uv run --group model pyright sari`가 18개 오류(pandas 3 인라인 타입: `frame[mask]`가 `Series | DataFrame`, `.any()`가 `Series | bool` 등)에서 0개가 됐다. `# type: ignore` 없이 `.loc`, `bool()`, numpy 배열로 고쳤다.
5. 전체: `uv run --group model pytest --cov=sari --cov-report=term-missing --cov-fail-under=80` → 131개 통과, 전체 92.95%. `dataset.py` 97%, `rent_model.py` 97%, `synthetic.py` 100%. 덮지 않은 줄은 빈 계약 입력, 건물 키 중복 오류, 학습에 없던 전환율 구간 오류, 기준선 내보내기 분기, `__main__`이다.

6. MLE 리뷰(`ecc:mle-reviewer`, HEAD `09787fe`): CRITICAL 0, HIGH 3(H1 내보내기 누설 방지 무검증, H2 결정 모집단·유형 점검, H3 입력 버전·덮어쓰기), MEDIUM 6, LOW 3, 판정 BLOCK.
   - RED(`c094081`): M2 테스트 3개 `DID NOT RAISE ValueError`, M5 `assert [55, 60, 65] == [55]`, 모듈 수집 단계 `ImportError: building_slices_that_regress`.
   - GREEN: `tests/test_rent_model.py` 43개 통과. 전체 139개 통과, 커버리지 93.26%, pyright 0, ruff 통과. L2(threadpoolctl을 `model` 그룹에 선언)·L3(CLAUDE.md `uv sync --group model`)도 고쳤다. `requirements.txt`는 그대로다.
   - 합성 seed 7 결정 지표(건물 행 322건): 모델 MAE 8.44, 기준선 15.00 → 모델. 기준선 가정 세계: 9.17 vs 9.07, 아파트·오피스텔 악화 → 기준선.

7. santa 리뷰(2026-10-29): MEDIUM 기준선 창, LOW `decide()` 모델 MAE NaN, LOW `DATABASE_URL` 기본값.
   - RED(`ea6dd53`): 기준선 `assert array([47.5]) == approx([40.0])`(24개월 중앙값), `decide(nan, 10)` `DID NOT RAISE`, CLI `psycopg.OperationalError: ... no password supplied`(빈 URL로 libpq 기본값에 접속).
   - GREEN(`83c0ab3`): 12개월 창을 넣자 달 400건 기준선 가정 세계에서 seed 7이 모델로 바뀌었다(9.17 vs 10.20). 기준선이 서울 값으로 내려가는 칸이 늘어서다. 이 세계 테스트 2개는 달 800건으로 바꿨다(seed 7: 9.24 vs 9.05 → 기준선). `tests/test_rent_model.py` 44개 통과.
   - 합성 seed 7 결정 지표: 모델 MAE 8.44, 기준선 16.24 → 모델. seed 1·11·23은 모델 카드 표.
8. santa 2차 리뷰: MEDIUM 달 완결성 검사 없음·기준선 창이 데이터 마지막 달 기준, LOW 기준선 가정 세계 설명(구 × 유형 × 구간).
   - RED(`8416e85`): 빈 달 3가지 `DID NOT RAISE`, `fit_baseline()`에 `end` 인자가 없어 `TypeError`.
   - GREEN(`e89ddec`): 전체 162개 통과(건너뜀 0), 커버리지 94%. 합성 seed 7 수치는 그대로다(모든 달에 계약이 있다).

## 가정

- 원본 수집일(`--as-of`)은 S1b 스냅샷 manifest의 `collected`다. 통계와 같은 "최근 2개월 제외" 규칙을 쓴다.
- 전환율 R-ONE 규모 구간(≤30, 30~60, >60㎡)은 면적 구간(≤33, 33~60, >60㎡)과 경계가 달라 면적으로 따로 고른다.
- 내보낼 때는 고른 쪽을 시험 기간까지 포함해 다시 학습한다. 결정은 그 전의 시험 결과로 내린다.
- 시험 기간 계약의 계약월은 학습 범위 밖이라 트리가 마지막 학습 달처럼 다룬다. 계약월 자체는 예측 시점에 아는 값이다.

## 남은 일

리뷰 후속(MEDIUM·LOW, 이번 PR에서 고치지 않음):

- 처리됨(PR #TBD) M1 내보내기 점검: 빈 격자·NaN·inf면 실패, 0으로 잘린 높은 보증금 예측 표시(`extrapolated`), 기준선 대체 수준 열(`baseline_level`)
- 처리됨(PR #TBD) M3 학습 기간 상한(24개월, `MAX_TRAIN_MONTHS`) 두기. 기준선 12개월 창은 santa 리뷰에서 고쳤다(7번)
- 처리됨(PR #TBD) M4 전환율 신선도: 이어 쓰는 기간 상한(3개월, `MAX_RATE_CARRY_MONTHS`), 쓴 전환율 달을 보고서에 기록(`baseline_rate_months`, `conversion_rate`), 기준선 전환율을 학습 행이 아니라 `conversion_rate` 표에서 가져오기(`fit_baseline(..., rates=)`, `evaluate`·`export`가 `rates=`를 받는다)
- 처리됨(PR #TBD) M6 S6a 건물 표 연결 시 매칭률 기록(`building_matched` 열, `building_match`, 보고서 `building_match`), 1% 밑이면 실패
- 처리됨(PR #TBD) L1 `train` 명령: 아무것도 남기지 않고 학습 적합도만 보여 준다. 빼거나 시험 지표를 보이게 한다 → 시험 기간 지표(`n_test`, `test`)를 함께 찍는다
- 처리됨(PR #TBD) 코드 SHA를 보고서에 넣기(`code.git_sha`, `code.dirty`)

실데이터 쪽:

- 실데이터 실행과 모델 카드 수치 교체(`docs/eval/rent-model.md`)
- R-ONE 전환율 수집·`conversion_rate` 적재(테이블만 있다)
- S6a 건물 표를 `build_frame(buildings=...)`에 연결(역 도보시간). 건물 키에 산 여부 맞추기
- `derived/rent-model` → DB 적재 Lambda와 예측 테이블
