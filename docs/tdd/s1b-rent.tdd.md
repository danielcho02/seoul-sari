# S1b 월세 시세 — 테스트 보장표

키 없이 만들 수 있는 부분(정제·적재·통계)만 다룬다. 수집 Lambda(서울 열린데이터·R-ONE 호출)는 키가 생기면 붙인다.

- 코드: `backend/sari/data/rent_clean.py`(정제, 순수 함수), `backend/sari/data/rent.py`(적재·통계)
- 마이그레이션: `backend/sari/db/migrations/202610192000_rent.sql`(`rent_contract`, `rent_stats`, `conversion_rate`), `202610192030_load_unit_high_water.sql`(`load_unit.max_row_count`), `202610192040_rent_subsets.sql`(`rent_stats`를 유형 부분집합 비트마스크 키로 다시 만들고, 예산 비율용 커버링 부분 인덱스)
- 테스트: `backend/tests/test_rent_clean.py`(단위), `backend/tests/test_rent_load.py`(PostGIS 통합), `backend/tests/test_snapshot.py`(파일 하나씩 읽기)

## 보장표

| 보장 | 근거(plan S1b·데이터 규칙 4·리뷰) | 테스트 |
|---|---|---|
| 갱신 계약은 뺀다 | 신규 계약만 | `test_renewal_contracts_are_excluded` |
| 신규·갱신 빈 값은 기본으로 빼고 비율을 보고한다 | `NEW_UPDT_YN` 빈 값 | `test_blank_new_flag_is_excluded_by_default_and_share_reported` |
| 설정으로 빈 값을 넣을 수 있다(10% 초과 시 비교용) | 같은 항목 | `test_blank_new_flag_can_be_included`, `test_blank_new_flag_rows_load_only_when_included` |
| 완전 중복 행은 한 번만 남긴다. 업무 필드(`KEY_FIELDS`, 접수연도 제외)를 파싱·정규화한 값으로 키를 만든다('1,000'과 '1000', '23.1'과 '23.10', '20260512'와 '2026-05-12', 층 '3'과 '3.0'은 같은 계약). 못 읽는 층은 원문으로 구분한다. `natural_key(원본 행)`은 형식 오류 행에서도 예외를 내지 않는다(S6a가 원본에서 키를 다시 만든다) | 표본 6.7% 중복, DB 리뷰 7, santa 리뷰 | `test_exact_duplicates_are_dropped`, `test_dedupe_ignores_non_business_fields_like_receipt_year`, `test_dedupe_key_uses_parsed_values_not_raw_text` |
| 기간은 접수연도가 아니라 계약일로 거른다 | 연도 불일치 | `test_period_filter_uses_contract_date_not_receipt_year`, `test_rows_outside_file_month_are_dropped` |
| 금액의 콤마를 없앤다 | 금액 콤마 | `test_commas_in_amounts_are_stripped` |
| 월세 0은 전세로 나누고 통계에서 뺀다 | 전세·월세 구분 | `test_jeonse_and_wolse_are_split_by_zero_rent`, `test_jeonse_rows_are_left_out_of_rent_stats`, `test_percentiles_match_hand_computation` |
| 단독다가구는 지번을 버리고 법정동 단위만 쓴다 | 지번 없음 | `test_detached_houses_ignore_jibun` (+ DB CHECK) |
| 법정동코드 10자리·면적 구간(≤33, 33~60, >60) | 테이블 정의 | `test_beop_code_and_area_band` |
| 형식 오류 행은 적재하지 않고 세어 보고한다 | 오류 처리 | `test_malformed_rows_are_counted_not_loaded` |
| 면적 NaN·무한대·1만㎡ 이상, 금액 0~2³¹−1 밖은 형식 오류 행이다 | DB 리뷰 1 | `test_non_finite_or_overflowing_numbers_are_invalid_rows` |
| 층·건축년도는 "2.0"을 받고, 못 읽으면 None으로 두고 계약은 살린다 | DB 리뷰 2 | `test_floor_and_build_year_parse_leniently` |
| 신규·갱신·빈 값이 아닌 구분값은 `unknown_flag`로 따로 세고 뺀다 | DB 리뷰 6 | `test_unknown_new_flag_is_counted_separately_from_renewal` |
| 읽는 필드의 키가 없으면(필드 이름 변경) 빈 값이 아니라 형식 오류다 | 실패 감추기 리뷰 H2 | `test_missing_field_is_invalid_not_blank` |
| 형식 오류가 1%(설정값)를 넘으면 롤백하고 `RentLoadError(invalid_share)`(부분 적재 없음). 필드 이름이 바뀐 응답은 0행으로 "성공"하지 않는다 | H2 | `test_snapshot_over_invalid_share_is_rejected_without_partial_load`, `test_invalid_share_at_threshold_loads`, `test_invalid_share_threshold_is_configurable`, `test_renamed_api_field_fails_instead_of_loading_zero_rows` |
| 정제 후 0행인 계약월(빈 페이지·갱신만)이 있으면 롤백하고 `RentLoadError(empty_month)` | H2 | `test_month_that_cleans_to_zero_rows_is_rejected` |
| 달마다 받은 행 수가 API `list_total_count`와 같아야 한다(빠진 페이지·수집 중 바뀐 총건수·총건수 없음은 `total_mismatch`) | H3 | `test_rows_must_match_api_total_per_month` (3가지) |
| 427 동 × 3 구간의 `all`(`type_mask` 15) 값이 모두 있다(대체 포함). 하나라도 없거나 행정동 수가 기대값(기본 427)과 다르면 롤백하고 `RentLoadError(stats_coverage)` | 수락 기준 3, H2 | `test_every_dong_and_band_has_all_type_value_with_fallback_at_n30`, `test_missing_dong_band_stats_roll_back_the_load` |
| 주거유형 부분집합 15개(비트마스크: 아파트 1, 오피스텔 2, 연립다세대 4, 단독다가구 8) × 구간 × 동·구·서울 대체를 미리 계산한다. 부분집합 값은 합집합 계약의 분위수다 | 성능 리뷰 1 | `test_stats_cover_every_type_subset_by_bitmask` |
| `type_mask(유형 목록)`은 비었거나 모르는 유형이면 `ValueError`(S4 요청 검증) | 성능 리뷰 1 | `test_type_mask_rejects_empty_or_unknown_types` |
| 예산 안 거래 비율 쿼리 모양(월세·구간·유형·계약일 범위, 법정동·보증금·월세만 읽음)은 `rent_contract_wolse_budget_idx`만 읽는다(인덱스 전용 스캔). 쓰는 쿼리가 없는 `rent_contract_beop_date_idx`는 지웠다 | 성능 리뷰 2 | `test_budget_query_reads_only_the_covering_partial_index` |
| 적재는 계약월씩 읽고 정제·가드·교체한 뒤 다음 달 페이지를 읽는다(메모리에 한 달 치만) | 성능 리뷰 4 | `test_loader_streams_one_contract_month_at_a_time`, `test_files_are_read_one_at_a_time_only_by_manifest_name` |
| n=30 경계: 30건은 동 값, 29건은 구, 구도 모자라면 서울 | 대체 규칙 | 같은 테스트, `test_fallback_threshold_is_configurable` |
| 여러 행정동에 걸친 법정동 거래는 각 동에 들어가고 `shared_beop`로 표시 | 법정동 → 행정동 | 같은 테스트(나동) |
| 구 대체는 `adm_dong.sgg_cd5`가 아니라 행정동코드 앞 5자리로 붙인다 | DB 리뷰 3 | `test_gu_fallback_uses_dong_code_prefix_not_sgg_column` |
| 매핑표에 없는 법정동의 기간 안 월세 계약 수를 로그와 `LoadResult.unmapped`로 보고하고, 1%(설정값)를 넘으면 롤백 | DB 리뷰 4, H2 | `test_unmapped_beop_contracts_are_counted_below_threshold`, `test_unmapped_share_over_threshold_rolls_back` |
| p25·p50·p75가 손 계산과 같다(`percentile_cont`) | 중앙값·분위수 | `test_percentiles_match_hand_computation` |
| 통계 기간: 수집월과 전달을 빼고 12개월 | 최근 2개월 제외 | `test_stats_window_excludes_recent_two_months_and_old_rows` |
| 통계 기간 12개월 중 `load_unit`(seoul-rent)에 없거나 행 수가 0인 계약월이 하나라도 있으면 롤백하고 `RentLoadError(missing_months)`. 서울 대체값이 빈칸을 채워 커버리지 검사만으로는 3개월 적재도 통과했다 | 데이터 규칙 4(12개월 롤링), santa 리뷰 | `test_stats_window_with_unloaded_months_rolls_back`(12개월 중 3개월만 적재), `test_loaded_month_with_zero_rows_counts_as_missing`. 다른 DB 테스트는 픽스처가 통계 기간의 나머지 달을 적재 경로(`_replace_month`)로 전세 1건씩 넣어 둔다(`PRIOR_MONTHS`, 월세 통계에는 안 들어감) |
| 같은 스냅샷 재적재 시 행 수·체크섬·통계가 같다 | 멱등 | `test_reload_same_snapshot_is_idempotent` |
| 계약월 행 수가 그 달 최고 기록(`load_unit.max_row_count`)의 절반 밑이면 교체하지 않는다. 조금씩 줄어드는 적재로 기준이 내려가지 않는다 | 급감 가드, H3 | `test_month_that_drops_by_more_than_half_is_held_and_raises_after_commit`, `test_repeated_small_drops_cannot_ratchet_below_high_water_mark` |
| 막힌 달이 있으면 나머지 달을 커밋한 뒤 `RentHeldError`(`LoadHeldError`)를 낸다. CLI·적재 Lambda 모두 실패로 끝나고(`python -m`은 종료 코드 1), 통계는 그 달의 직전 데이터를 쓴다 | DB 리뷰 5, H1 | 위 테스트, `test_held_month_keeps_previous_stats_and_cli_fails_loudly` |
| manifest 행 수 불일치·API 오류 페이지·이상한 파일 이름은 거부(아무것도 안 바뀜) | 적재 입력 검증 | `test_rejects_manifest_row_count_mismatch_and_error_pages`, `test_rejects_unexpected_file_name` |
| API 사용자는 새 테이블을 읽기만 한다 | 테이블별 GRANT | `test_api_role_reads_rent_tables_but_cannot_write` |
| 거래 건수를 인기 지표로 쓰지 않는다 | 데이터 규칙 4 | 리뷰 항목. `n`과 행 수는 대체 수준 판단·가드·보고에만 쓴다 |

## TDD 증거

명령은 `backend/`에서 `TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres`로 돌렸다.

1. 첫 구현(`4628d62` 테스트 → `167c5a9` 구현)
   - `test_rent_clean.py`의 첫 10개 테스트는 RED 증거가 없다. `rent_clean.py`를 먼저 쓴 뒤 처음 돌렸고 바로 통과했다(첫 보고에서 밝혔다).
   - `test_rent_load.py`는 `sari.data.rent`가 없어 수집 단계에서 `ModuleNotFoundError`로 실패한 것이 RED였다. 구현 뒤 12개 통과.
2. DB 리뷰 7건(`4a62ede` → `2299c51`)
   - 새 테스트 7개가 단언 실패 또는 `DID NOT RAISE`로 RED였다. CLI 테스트는 처음에 DSN에 비밀번호가 빠진 테스트 설정 문제로 실패해 고친 뒤 `DID NOT RAISE SystemExit`를 확인했다.
   - 전세 통계 제외·`include_blank_flag` 적재 테스트 2개는 동작이 이미 있어 처음부터 통과했다(회귀 방지용).
   - GREEN: 전체 67개 통과.
3. 실패 감추기 리뷰(H1~H3)와 형식 오류 상한
   - 주기 A RED(`81865ec`): `uv run pytest -q tests/test_rent_clean.py tests/test_rent_load.py` → 23개 실패, 15개 통과. `test_missing_field_is_invalid_not_blank`는 `assert (0, 1) == (1, 0)`. 적재 테스트 22개 중 21개는 `TypeError: load_rent() got an unexpected keyword argument 'expected_dongs'`였고, CLI 테스트는 당시 파서에 없던 `--expected-dongs`를 넘긴다.
   - 이 TypeError가 동작 RED를 가려서, 테스트 도우미 `_load`만 잠시 `expected_dongs` 없이 돌렸다(커밋 전에 되돌림). 거부 테스트 5개(0행인 달·매핑 누락·통계 누락·형식 오류 초과·필드 이름 변경)가 모두 `DID NOT RAISE ValueError`였고, 경계 통과 테스트 1개는 예상대로 통과했다. 상한이 5%에서 1%로 바뀌기 전에도 같은 테스트들이 `DID NOT RAISE`와 `max_invalid_share` TypeError로 RED였다.
   - 주기 A GREEN(`1e91738`): 같은 명령으로 38개 통과.
   - pyright: `uv run --with pyright pyright sari`가 고치기 전에는 6개 오류(`rent.py:268` `reportOptionalSubscript`와 S1a 파일 5개)였고, 고친 뒤에는 S1a 파일(`api/main.py`, `adm_dong.py`) 5개만 남았다. `fetchone()`이 None이면 `RuntimeError`를 냈다(assert·ignore 없음). S1a 병합 뒤에는 공용 `sari.db.rows.fetch_one`(`LookupError`)으로 바꿨고 `uv run pyright sari`는 0개다.
   - 주기 B RED(`cde513e`): `uv run pytest -q tests/test_rent_load.py` → 6개 실패, 21개 통과. `DID NOT RAISE LoadHeldError` 2개(막힌 달, 10→6→4 래칫), `DID NOT RAISE ValueError` 3개(페이지 총건수), CLI는 `SystemExit: 1`이었다.
   - 주기 B GREEN(`2de9223`): 전체 78개 통과.
   - 커버리지: `uv run pytest --cov=sari.data.rent --cov=sari.data.rent_clean` → `rent.py` 98%, `rent_clean.py` 100%. 덮지 않은 줄은 INFO-200 총건수 분기, 닿을 수 없는 `fetchone()` None 검사, `__main__`이다.
4. 성능 리뷰(부분집합 통계·예산 인덱스·`COLLATE "C"`·달별 적재)
   - 기준선을 먼저 쟀다(아래 "성능 측정"의 "전").
   - RED(`ddce882`): `uv run pytest -q tests/test_rent_load.py` → 12개 실패, 19개 통과. `rent_stats`를 읽는 테스트는 `UndefinedColumn: column "type_mask" does not exist`, `type_mask`·`iter_month_pages`가 없어 `AttributeError`, 예산 쿼리 실행 계획에 커버링 인덱스가 없어 단언 실패.
   - GREEN(`805f5dc`): 전체 99개 통과, 커버리지 91.39%, pyright 0개. `test_files_are_read_one_at_a_time_only_by_manifest_name`(`snapshot.read_file` 이름 검사)은 리팩터와 함께 쓴 검사라 처음부터 통과했다(RED 없음).
   - `work_mem`을 4MB·32MB·64MB·128MB로 바꿔 새로 고침을 3번씩 돌렸지만 9.8~13.1초 안에서 차이가 측정 잡음보다 작아 설정을 넣지 않았다.
5. santa 적대적 리뷰(2026-10-29)
   - RED(`57205af`): `uv run pytest -q tests/test_rent_clean.py tests/test_rent_load.py` → 2개 실패, 46개 통과. 3개월만 적재한 테스트는 `DID NOT RAISE ValueError`, 키 테스트는 `assert 5 == 4`(표기만 다른 같은 계약이 두 행으로 남음).
   - GREEN(`fac04ac`): 전체 101개 통과, `rent.py` 99%, `rent_clean.py` 100%.
   - `natural_key`의 정의가 바뀌어 이미 적재한 `rent_contract` 키와 새 키가 다르다. 적재가 계약월을 통째로 지우고 다시 넣으므로 다음 적재에서 바뀐다. `202610192000_rent.sql` 6행 주석("원본 행 전체의 sha256")은 틀렸지만 고치지 않았다. 적용한 마이그레이션은 sha256으로 검사해서 주석만 바꿔도 이미 적용한 DB에서 적용기가 멈춘다. 정의는 `rent_clean.py`의 `RentRow.natural_key` 주석과 `parse_row`가 기준이다.

## 성능 측정

로컬 PostgreSQL 16.9(Docker, `work_mem` 4MB), 합성 데이터: 행정동 427개·법정동 467개(40개는 두 동이 공유)·계약 100만 건(24개월, 통계 기간 안 월세 300,125건). 같은 Postgres를 다른 에이전트 테스트가 함께 써서 클라이언트 시간은 흔들린다. 쿼리는 `EXPLAIN ANALYZE`의 서버 실행 시간(7회 중 최솟값)이다. 단일 머신에서 잰 값이다.

- "후" 열의 새로 고침·예산 쿼리·`rent_stats` 조회는 `uv run python -m sari.data.rent_bench`(`backend/sari/data/rent_bench.py`)로 다시 잴 수 있다. 처음 잰 스크립트를 커밋하지 않아 나중에 같은 데이터 모양으로 다시 썼다(합성 계약 분포는 처음과 다를 수 있다). 다시 잰 값은 아래 "재측정"에 있다.
- "전" 열은 이 PR의 이전 코드에서 잰 값이라 지금 저장소로는 재현할 수 없다. 적재 최대 메모리(96만 행)는 스크립트가 재지 않는다(재현 불가).

| 항목 | 전 | 후 |
|---|---|---|
| 예산 안 거래 비율 쿼리(le33, 유형 3종, 12개월) | 76.7ms(병렬 순차 스캔) | 17.4ms(`rent_contract_wolse_budget_idx` 인덱스 전용 스캔, heap fetch 0) |
| S4 요청마다 분위수 계산(유형 2종, le33) | 97.1ms(순차 스캔) | `rent_stats` 조회 1.4ms(같은 계산을 요청 때 하면 인덱스로 33.6ms) |
| `rent_stats` 새로 고침 | 6.3~7.0초(유형 4종 + all, 텍스트 키) | 9.7~13.3초(부분집합 15개, 정수 마스크, `COLLATE "C"`). `COLLATE "C"`를 빼면 13.7~14.9초 |
| 96만 행 스냅샷 적재 최대 메모리(peak working set) | 2.84GiB(119.7초) | 0.17GiB(123.5초) |

재측정(2026-10-29, `python -m sari.data.rent_bench --rows 1000000 --repeats 3`): 새로 고침 14.8·15.2·16.8초, 예산 쿼리 45.5ms, `rent_stats` 조회 1.5ms. 다시 쓴 생성기는 계약을 730일에 고르게 펴고 10건에 1건만 전세라 통계 기간 안 월세가 약 45만 건(처음 데이터는 300,125건)이고, 같은 Postgres를 다른 에이전트 11개의 테스트가 함께 쓰는 중이었다. 그래서 위 "후" 값과 직접 비교하지 않는다. 요청마다 하던 분위수 계산(97.1ms → 1.4ms의 "전")은 스크립트에 없다.

새로 고침은 부분집합 때문에 정렬할 행이 계약당 2행에서 8행으로 늘어 전보다 길다. 월 1회 배치라 Lambda 15분 제한 안이다. 큰 정렬 3개(260만·240만·240만 행)가 `work_mem` 4MB에서 디스크로 넘친다.

## 가정

- OA-21276 필드 이름은 샘플 API(`/sample/json/tbLnOpendataRentV/1/5/`) 응답과 대조해 맞는 것을 확인했다(2026-10-19). `FLR`은 `2.0` 같은 실수로 온다. 모두 `rent_clean.py` 맨 위 상수에 모았다.
- API는 빈 값도 키로 준다고 보고, 읽는 필드의 키가 없으면 형식 오류로 센다(`REQUIRED_FIELDS`). 실제 응답이 빈 값의 키를 빼면 형식 오류 상한에 걸려 적재가 멈춘다(조용히 넘어가지 않는다).
- `RENT_SE`(전세·월세)는 쓰지 않고 월세 0 여부로 나눈다. 두 값이 어긋나는 행의 비율은 실데이터 적재 때 확인한다.
- 법정동코드 = `CGG_CD`(5자리) + `STDG_CD`(5자리). 서울은 행정 구 코드와 법정동코드 앞 5자리가 같다고 보고 구 대체에 쓴다.
- 스냅샷 파일 이름은 `<YYYY-MM>_<페이지>.json`, 본문은 API 응답 그대로다(`list_total_count` 포함). 계약월이 적재 단위다.
- "최근 2개월"은 수집일이 속한 달과 그 전달이다(수집일 2026-10-19 → 통계 2025-09-01 ~ 2026-08-31).

## 남은 일(키가 생기면)

- 수집 Lambda(VPC 밖): 계약월 단위 페이지 수집 → `raw/seoul-rent/<수집일>/` → manifest → 적재. 24개월 백필, 이후 월 1회 최근 3개월 재수집.
  - 한 달의 페이지는 한 번에 모두 받고 응답을 그대로 저장한다. 총건수가 수집 중 바뀌면 그 달을 다시 받는다(적재가 `total_mismatch`로 거부한다).
  - 0건일 수 있는 달(예: 월초의 이번 달)은 넣지 않는다. 적재가 `empty_month`로 거부한다.
  - 적재 Lambda는 `LoadHeldError`·`RentLoadError`를 실패로 올려 알람·DLQ로 보낸다.
- `202610192040_rent_subsets.sql`은 파생 테이블 `rent_stats`를 다시 만들어 비운다. 적용 뒤 적재를 한 번 돌린다.
- S4는 예산 비율 쿼리를 `test_budget_query_reads_only_the_covering_partial_index`의 모양으로 쓰고, 시세는 `type_mask()`로 키를 만들어 `rent_stats`에서 읽는다.
- R-ONE 전월세전환율 수집·`conversion_rate` 적재(테이블만 있다).
- 상식 범위 검사: 관악·광진·동대문구 ≤33㎡ 신규 월세 중앙값 40~75만원. 실데이터 적재 뒤 확인한다.
- `docs/eval/rent-drop-check.md`(2025-09-30 전후 구별 중앙값 비교).
