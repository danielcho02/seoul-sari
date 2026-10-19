# S1b 월세 시세 — 테스트 보장표

키 없이 만들 수 있는 부분(정제·적재·통계)만 다룬다. 수집 Lambda(서울 열린데이터·R-ONE 호출)는 키가 생기면 붙인다.

- 코드: `backend/sari/data/rent_clean.py`(정제, 순수 함수), `backend/sari/data/rent.py`(적재·통계)
- 마이그레이션: `backend/sari/db/migrations/202610192000_rent.sql`(`rent_contract`, `rent_stats`, `conversion_rate`)
- 테스트: `backend/tests/test_rent_clean.py`(단위), `backend/tests/test_rent_load.py`(PostGIS 통합)

## 보장표

| 보장 | 근거(plan S1b·데이터 규칙 4) | 테스트 |
|---|---|---|
| 갱신 계약은 뺀다 | 신규 계약만 | `test_renewal_contracts_are_excluded` |
| 신규·갱신 빈 값은 기본으로 빼고 비율을 보고한다 | `NEW_UPDT_YN` 빈 값 | `test_blank_new_flag_is_excluded_by_default_and_share_reported` |
| 설정으로 빈 값을 넣을 수 있다(10% 초과 시 비교용) | 같은 항목 | `test_blank_new_flag_can_be_included` |
| 완전 중복 행은 한 번만 남긴다 | 표본 6.7% 중복 | `test_exact_duplicates_are_dropped` |
| 기간은 접수연도가 아니라 계약일로 거른다 | 연도 불일치 | `test_period_filter_uses_contract_date_not_receipt_year`, `test_rows_outside_file_month_are_dropped` |
| 금액의 콤마를 없앤다 | 금액 콤마 | `test_commas_in_amounts_are_stripped` |
| 월세 0은 전세로 나누고 통계에서 뺀다 | 전세·월세 구분 | `test_jeonse_and_wolse_are_split_by_zero_rent`, `test_percentiles_match_hand_computation` |
| 단독다가구는 지번을 버리고 법정동 단위만 쓴다 | 지번 없음 | `test_detached_houses_ignore_jibun` (+ DB CHECK) |
| 법정동코드 10자리·면적 구간(≤33, 33~60, >60) | 테이블 정의 | `test_beop_code_and_area_band` |
| 형식 오류 행은 적재하지 않고 세어 보고한다 | 오류 처리 | `test_malformed_rows_are_counted_not_loaded` |
| 면적 NaN·무한대·1만㎡ 이상, 금액 0~2³¹−1 밖은 형식 오류 행이다(적재 전체가 죽지 않는다) | DB 리뷰 1 | `test_non_finite_or_overflowing_numbers_are_invalid_rows` |
| 층·건축년도는 "2.0"을 받고, 못 읽으면 None으로 두고 계약은 살린다 | DB 리뷰 2 | `test_floor_and_build_year_parse_leniently` |
| 신규·갱신·빈 값이 아닌 구분값은 `unknown_flag`로 따로 세고 뺀다 | DB 리뷰 6 | `test_unknown_new_flag_is_counted_separately_from_renewal` |
| 완전 중복은 업무 필드만 본다(접수연도가 달라도 같은 계약) | DB 리뷰 7 | `test_dedupe_ignores_non_business_fields_like_receipt_year` |
| 427 동 × 3 구간의 `all` 값이 모두 있다(대체 포함) | 수락 기준 3 | `test_every_dong_and_band_has_all_type_value_with_fallback_at_n30` |
| n=30 경계: 30건은 동 값, 29건은 구, 구도 모자라면 서울 | 대체 규칙 | 같은 테스트, `test_fallback_threshold_is_configurable` |
| 여러 행정동에 걸친 법정동 거래는 각 동에 들어가고 `shared_beop`로 표시 | 법정동 → 행정동 | 같은 테스트(나동) |
| 구 대체는 `adm_dong.sgg_cd5`가 아니라 행정동코드 앞 5자리로 붙인다 | DB 리뷰 3 | `test_gu_fallback_uses_dong_code_prefix_not_sgg_column` |
| 매핑표에 없는 법정동의 기간 안 월세 계약 수를 로그와 `LoadResult.unmapped`로 보고한다 | DB 리뷰 4 | `test_contracts_with_unmapped_beop_are_counted` |
| 전세만 있는 조합은 `rent_stats`에 없다 | 전세·월세 구분 | `test_jeonse_only_contracts_produce_no_stats` |
| `include_blank_flag=True`로 적재하면 빈 값 행이 `new_renewal IS NULL`로 들어간다 | 빈 값 규칙 | `test_blank_new_flag_rows_load_only_when_included` |
| p25·p50·p75가 손 계산과 같다(`percentile_cont`) | 중앙값·분위수 | `test_percentiles_match_hand_computation` |
| 통계 기간: 수집월과 전달을 빼고 12개월 | 최근 2개월 제외 | `test_stats_window_excludes_recent_two_months_and_old_rows` |
| 같은 스냅샷 재적재 시 행 수·체크섬·통계가 같다 | 멱등 | `test_reload_same_snapshot_is_idempotent` |
| 계약월 행 수가 50% 넘게 줄면 그 달은 교체하지 않는다 | 급감 가드 | `test_month_that_drops_by_more_than_half_is_held`, `test_empty_month_file_still_counts_as_a_unit` |
| 막힌 달이 있으면 나머지는 커밋하고 CLI는 종료 코드 1, 통계는 그 달의 직전 데이터를 쓴다 | DB 리뷰 5 | `test_held_month_keeps_previous_stats_and_cli_exits_nonzero` |
| manifest 행 수 불일치·API 오류 페이지·이상한 파일 이름은 거부(아무것도 안 바뀜) | 적재 입력 검증 | `test_rejects_manifest_row_count_mismatch_and_error_pages`, `test_rejects_unexpected_file_name` |
| API 사용자는 새 테이블을 읽기만 한다 | 테이블별 GRANT | `test_api_role_reads_rent_tables_but_cannot_write` |
| 거래 건수를 인기 지표로 쓰지 않는다 | 데이터 규칙 4 | 리뷰 항목. `n`은 대체 수준 판단과 보고에만 쓴다 |

## 가정

- OA-21276 필드 이름은 샘플 API(`/sample/json/tbLnOpendataRentV/1/5/`) 응답과 대조해 맞는 것을 확인했다(2026-10-19). `FLR`은 `2.0` 같은 실수로 온다. 모두 `rent_clean.py` 맨 위 상수에 모았다.
- `RENT_SE`(전세·월세)는 쓰지 않고 월세 0 여부로 나눈다. 두 값이 어긋나는 행의 비율은 실데이터 적재 때 확인한다.
- 법정동코드 = `CGG_CD`(5자리) + `STDG_CD`(5자리). 서울은 행정 구 코드와 법정동코드 앞 5자리가 같다고 보고 구 대체에 쓴다.
- 스냅샷 파일 이름은 `<YYYY-MM>_<페이지>.json`, 본문은 API 응답 그대로다. 계약월이 적재 단위다.
- "최근 2개월"은 수집일이 속한 달과 그 전달이다(수집일 2026-10-19 → 통계 2025-09-01 ~ 2026-08-31).

## 남은 일(키가 생기면)

- 수집 Lambda(VPC 밖): 계약월 단위 페이지 수집 → `raw/seoul-rent/<수집일>/` → manifest → 적재. 24개월 백필, 이후 월 1회 최근 3개월 재수집.
- R-ONE 전월세전환율 수집·`conversion_rate` 적재(테이블만 있다).
- 상식 범위 검사: 관악·광진·동대문구 ≤33㎡ 신규 월세 중앙값 40~75만원. 실데이터 적재 뒤 확인한다.
- `docs/eval/rent-drop-check.md`(2025-09-30 전후 구별 중앙값 비교).
