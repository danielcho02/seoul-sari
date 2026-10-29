# S3 편의시설·교통 접근성 점수 — TDD 기록

근거: [개발 계획](../plan.md) 5장 S3. 이번 범위는 API 키 없이 되는 부분(스키마, 업종 매핑, 적재기, 점수, 대표점 점검)이다. 실데이터 적재와 교차 검증은 남은 일에 적는다.

## 산출물

| 파일 | 내용 |
|---|---|
| `backend/sari/db/migrations/202610192100_amenity.sql` | `amenity`, `bus_stop`, `dong_score`. geography 식 GiST 인덱스(`ST_DWithin` 미터 검색용), 테이블별 GRANT |
| `backend/sari/db/migrations/202610192200_dong_score_nullable.sql` | `dong_score.amenity_score`의 NOT NULL을 푼다(자료가 없으면 NULL). 202610192100은 로컬 검증 DB(`zz_perf_*`)에 이미 적용돼 고치지 않고 덧붙였다 |
| `backend/sari/data/amenity.py` | 15083033 업종 매핑, CSV 파서(utf-8/cp949), 스냅샷 적재기(멱등, 카테고리 단위 행 수 급감 가드, 서울 경계 밖 제거), CLI |
| `backend/sari/scores.py` | 측정 SQL, 백분위·점수 순수 함수, `compute_dong_scores`, `score_points`(임의 좌표), 대표점 점검·제안·적용 |
| `backend/tests/test_amenity.py`, `test_scores.py`, `s3_fixtures.py` | 합성 3개 동(가로로 붙은 0.02도 정사각형) 픽스처와 테스트 |

역 좌표는 S2의 `station` 소유라 테이블을 만들지 않았다. `StationPoint(station_key, line, lon, lat)` 목록을 인자로 받아 측정 쿼리 안 `unnest` CTE로만 쓴다(임시 테이블이 없어 `sari_api`의 읽기 전용 트랜잭션에서도 돈다). 환승역은 노선마다 한 행이고 `station_key`가 같다(묶음은 S2가 한다).

## 업종 매핑 (개편 상권업종분류, 소분류 6자리)

| 카테고리 | 코드 |
|---|---|
| convenience_store | G20405 편의점 |
| supermarket | G20404 슈퍼마켓 |
| cafe | I21201 카페 |
| restaurant | 중분류 I201~I207, I210(한식~구내식당·뷔페, 간이 음식점). 주점 I211 제외 |
| clinic | 중분류 Q101 병원, Q102 의원. 요양병원 Q10105 제외 |
| pharmacy | G21501 약국 |

형식이 "영문 1 + 숫자 5"가 아니면(개편 전 코드 `Q01A01` 등) 버리고 `invalid_code`로 센다. 형식은 맞지만 6개 카테고리 밖인 업종(주점 I211, 소매·서비스 등)은 `unknown_category`로 센다. 근거: 업종코드 파일(data.go.kr 15067631)의 제3자 사본이라 공식 파일로 확인하지 못했다.

**분류명 대조(안전장치)**: 코드표는 코드마다 원본 파일의 분류명을 함께 가진다(소분류 매핑은 `상권업종소분류명`, 중분류 매핑은 `상권업종중분류명`. 예: G20405→편의점, I201→한식 음식점업, Q102→의원). 적재 때 매핑된 모든 행의 분류명을 공백을 무시하고 대조한다. 하나라도 다르면 `코드: 기대 '…', 파일 '…'` 목록을 담은 ValueError로 멈추고 아무것도 쓰지 않는다. 코드표가 틀렸거나 분류가 또 바뀐 경우를 잡는다.

## 적재 규칙

- 출처 이름: `sbiz_store`(15083033), `seoul_bus_stop`(OA-15067). manifest의 출처가 다르면 거부한다.
- 버린 건수(`PointLoadResult.dropped`): `bad_row`(열이 모자란 행), `invalid_code`(개편 형식이 아닌 업종코드), `unknown_category`(형식은 맞는 범위 밖 업종), `bad_coord`(빈 값·숫자 아님·무한대), `duplicate_id`(스냅샷의 모든 파일을 합친 뒤 같은 ID, 첫 행 유지), `outside_seoul`(어느 `adm_dong` 폴리곤과도 만나지 않음 — 폴리곤 합집합 대신 인덱스를 타는 `EXISTS`로 판정).
- `adm_dong`이 비어 있으면 거부한다(모든 점이 경계 밖으로 버려지는 사고 방지).
- 행 수 급감 가드 단위: `amenity`는 카테고리, `bus_stop`은 `all`. 여섯 카테고리를 늘 incoming에 넣으므로 한 카테고리가 통째로 사라지면 그 단위는 보류(held)되고 기존 행이 남는다. 나머지 단위는 교체한다.
- 보류 단위의 이번 파일 행은 스테이징에서 빼고 쓰지 않는다. 지울 때는 교체 단위의 기존 행과 함께 **이번에 쓸 ID 전부**를 지운다. 그래서 시설이 보류 카테고리에서 교체 카테고리로 업종을 바꿔도 기본키 `(source, source_id)`가 충돌하지 않고, 그 시설은 새 카테고리로 옮겨진다. 보류 카테고리의 `load_unit` 체크섬은 갱신하지 않는다.
- 멱등: 같은 스냅샷을 두 번 적재하면 `load_unit`의 행 수·체크섬이 같다(테스트).
- **버린 행 비율 관문**: 품질 때문에 버린 행(`bad_row`·`invalid_code`·`bad_coord`·`duplicate_id`·`outside_seoul`)이 대상 행(남은 행 + 버린 행)의 `max_drop_share`(기본 5%, CLI `--max-drop-share`)를 넘으면 아무것도 쓰지 않고 ValueError로 멈춘다(롤백). 한도와 같으면 통과한다. `unknown_category`(6개 카테고리 밖 업종)는 일부러 거르는 행이라 넣지 않는다. 실제 상가 파일에서는 이 행이 대부분이다.
- **첫 적재 관문(amenity)**: `load_unit`에 이 출처 행이 없는 첫 적재는 급감 가드(before=0)가 없다. 그래서 업종코드 체계가 다른 파일(개편 전 `Q01A01` 등)이면 6개 단위가 0행으로 커밋될 수 있다. 들어온 행이 없거나 `invalid_code`가 파싱한 전체 행(남은 행 + 버린 행)의 50%(`MAX_INVALID_SHARE_FIRST_LOAD`)를 넘으면 아무것도 쓰지 않고 ValueError로 멈춘다(롤백). 들어온 행이 0인 카테고리는 적재마다 경고 로그를 남긴다(점수에서 inactive로 빠진다). 첫 적재에서는 경고로 끝내지 않고 ValueError로 멈춘다. 0행으로 기록된 카테고리는 다음 적재부터 급감 가드(before=0)가 지키지 못하기 때문이다(3차 리뷰 MEDIUM). 원본을 확인해 정말 없을 때만 CLI `--allow-empty-category`(함수 인자 `allow_empty_category=True`)로 허용한다. `unknown_category`는 세지 않는다. 실제 서울 파일은 이 행이 대부분이라, 셌다면 모든 실파일이 첫 적재에서 막혔다(2차 리뷰 HIGH). 기본 한도(5%)에서는 옛 코드 파일이 버린 행 비율 관문에서 먼저 멈춘다. 오류 메시지의 버린 건수에 `invalid_code`가 보인다. 50% 관문은 `--max-drop-share`를 올렸을 때의 안전장치다.
- **보류는 실패로 올린다**: 보류 단위가 있으면 나머지 단위를 커밋한 **뒤** `LoadHeldError`(`sari.data.adm_dong`)를 던진다. 메시지에 단위별 `이전→이번` 행 수가 있다. CLI는 이를 로그로 남기고 종료 코드 1로 끝난다(`rent.py`와 같다). 그래서 스케줄 잡이 카테고리가 낡은 채로 성공처럼 보이지 않는다. 열린 트랜잭션 없이 불러야(CLI·Lambda) 커밋이 보장된다. 호출자 트랜잭션 안에서 부르면 커밋은 호출자 몫이다.

## 점수 식

측정은 SQL 한 문장에서 한다. 행정동 대표점과 임의 좌표가 같은 `measure_points`를 거친다.

- 시설·정류장 반경: `ST_DWithin(geom::geography, …, 미터)`(회전타원체). geography 식 GiST 인덱스를 탄다.
- 역: 인자로 받은 수백 개라 인덱스가 없다. EPSG:5186(중부원점, 미터) 평면에서 다룬다. 서울은 중앙자오선 127° 근처라 평면 거리 오차가 0.01% 안이다. 경위도 도(degree) 거리로 고르면 동서·남북 축척이 달라(위도 37.5°에서 약 0.79배) 동쪽 500m 역보다 북쪽 600m 역을 고를 수 있는데, 5186은 이 문제가 없다(테스트).
  - 점마다 역 전체를 훑지 않도록 평면을 한 변 1,600m(`STATION_GRID_M` = 반경 800m × 2)인 칸으로 나눈다. 점이 속한 칸과 둘레 8칸의 역만 후보로 해시 조인한다. 임시 테이블·인덱스 없이 한 문장이라 읽기 전용 트랜잭션에서도 돈다.
  - 반경 800m 안의 역은 모두 후보다(칸 한 변 ≥ 반경). 후보 중 최근접 역이 한 변(1,600m) 안이면 그 역이 전체 최근접이다. 둘레 칸 밖의 역은 모두 1,600m보다 멀기 때문이다. 아니면(역이 먼 점, 합성 서울 배치에서 5천 점 중 45개) 그 점만 예전처럼 역 전체를 평면 KNN(`ORDER BY g <-> 점 LIMIT 1`)으로 훑는다. 고른 역 하나만 회전타원체 거리를 잰다.
  - 결과는 예전 3회 전체 스캔과 같다. 무작위 배치를 무식한 SQL 정의와 정확히 비교하는 테스트가 있고, 합성 데이터 5천 점·427개 동에서 바꾸기 전 모듈과 값이 모두 같았다.

**생활편의(0~100)**
1. 카테고리별로 대표점 직선 600m 안 시설 수를 센다.
2. 카테고리별 백분위: `pct(x) = 100 × #{기준 분포 r ≤ x} / n`. 기준 분포는 배치마다 한 번 정렬하고(`sort_reference`) `bisect_right`로 센다. 점마다 427개를 훑지 않는다. 결과는 선형 정의와 비트 단위로 같다(무작위 500개 속성 테스트).
   - 동률: 같은 값은 모두 같은(가장 높은) 순위를 받는다. 예) 기준 [0, 2, 2, 5]에서 2 → 75.
   - 0건: 기준 분포와 상관없이 0. 시설이 없으면 편의도 없다.
   - 기준 분포 = 행정동 427개 대표점의 개수. 임의 좌표(건물)도 `dong_score`에 저장된 행정동 분포를 기준으로 한다. 분포 최댓값보다 크면 100.
3. 평균: 서울 전체가 0인 카테고리(정보 없음)는 평균에서 빼고 `inactive_categories`로 보고한다. 카테고리가 하나만 있으면 그 백분위가 점수다. 자료가 있는 카테고리가 하나도 없으면 0이 아니라 **NULL**(모름)이다.

**교통 접근성(0~100)** = 100 × (0.40·도보 + 0.15·역 + 0.20·노선 + 0.25·버스)

| 성분 | 식 | 근거 |
|---|---|---|
| 도보 | 도보 분 = 최근접 역 직선거리 × 1.3 / 75m/분(4.5km/h). 5분 이하 1, 20분 이상 0, 사이 선형 | S2 파라미터 기본값과 같은 속도·우회계수 |
| 역 | min(800m 안 역 수(station_key 기준) / 3, 1) | 환승역은 1개로 센다 |
| 노선 | min(800m 안 노선 수 / 4, 1) | |
| 버스 | min(300m 안 정류장 수 / 6, 1) | |

역 입력이 없으면(임의 좌표를 역 없이 잰 경우) 교통 접근성은 0이 아니라 None(모름)이다. 절대 기준이라 임의 좌표도 기준 분포 없이 같은 식을 쓴다. 가중치와 상한은 `scores.py` 상수다. S4 통합 뒤 결과 분포를 보고 조정한다.

**0과 NULL을 가른다**: 0은 "주변에 없음", NULL(None)은 "자료가 없어 모름"이다. S4는 NULL 점수를 0으로 바꾸지 말고 따로 다룬다.

**계산 전 확인(`compute_dong_scores`)**: 다음 중 하나라도 어긋나면 `dong_score`를 지우기 전에 ValueError로 멈춘다. 빈 결과를 성공처럼 커밋하지 않는다.
- `adm_dong` 행 수 = `expected_dongs`(기본 427, 합성 픽스처는 3). 빈 `adm_dong`도 여기서 걸린다.
- 역 목록(`stations`), `amenity`, `bus_stop`이 비어 있지 않다.

**커밋**: 입력 SELECT보다 먼저 `conn.transaction()`을 연다(적재기와 같은 규칙). 열린 트랜잭션 없이 부르면 확인·측정·교체가 한 트랜잭션으로 커밋된다. 예전에는 SELECT가 암묵적 트랜잭션을 먼저 열어 교체가 SAVEPOINT로만 끝났고, 호출자가 commit하지 않으면 사라졌다. 호출자 트랜잭션 안에서 부르면 커밋은 호출자 몫이다.

`dong_score`에는 점수 외에 카테고리별 개수(`amenity_counts`), 교통 입력값(`transit_inputs`), `inputs_version`을 함께 둔다. 자료가 없는 카테고리의 개수는 0이 아니라 null이다. `inputs_version`은 `stations=<S2 버전>;sbiz_store=<스냅샷>;seoul_bus_stop=<스냅샷>;inactive=<자료 없는 카테고리>` 꼴이라, 평균에서 빠진 카테고리가 점수 옆에 남는다. 보고서의 0개 동 목록(`zero_by_category`)은 자료가 있는 카테고리만 낸다. 다시 계산하면 통째로 바꾼다.

## 임의 좌표 점수는 배치 작업이다

`score_points`는 S6a가 건물 점수를 **미리 계산해 저장할 때** 부르는 배치 함수다. S6b API는 요청마다 부르지 않고 저장된 점수를 읽는다. `dong_score` 행 수가 `adm_dong` 행 수와 다르면(대표점을 옮겨 행이 지워진 뒤 재계산 전) 백분위 기준이 빠진 동만큼 치우치므로 ValueError로 멈춘다. 한 번에 `MAX_POINTS_PER_CALL`(5,000)개까지만 받고, 넘으면 ValueError로 멈춘다. 호출자가 5천 개씩 나눠 부른다. 5천 점 한 묶음은 아래 측정에서 약 5.4초다(문장 하나가 Lambda·`statement_timeout` 안에 끝나는 크기). 측정 SQL은 임시 테이블 없이 읽기 전용이라 `sari_api`로도 돌지만, 대량 계산은 배치에서 한다.

### 성능 측정 (2026-10-19, 로컬)

조건: 로컬 PostGIS 16.9(Docker, JIT 켜짐), 합성 데이터(격자 행정동 427개, 시설 18만 개 — 서울 밀도와 비슷해 600m 안 약 300개, 버스정류장 1.1만 개, 역-노선 730행), 3회 중앙값. 스크립트는 저장소 밖(세션 스크래치)에 두었다.

| 작업 | 바꾸기 전 (`1f34bde`) | 바꾼 뒤 (`ed903ef`) |
|---|---|---|
| `compute_dong_scores` 427개 동 | 2.05초 | 0.50초 |
| `measure_points` 5천 점 | 13.83초 | 4.63초 |
| `score_points` 5천 점 | 12.65초 | 5.39초 |

바꾼 뒤 남은 시간의 대부분(점당 약 0.9ms)은 시설 600m 개수(geography 인덱스 + 후보 약 250개의 회전타원체 거리)다. 평면 거리로 바꾸면 더 빨라지지만 경계의 개수가 바뀔 수 있어 이번에는 손대지 않았다.

## 대표점 점검

- `find_rep_point_issues`: 600m 안 시설(`amenity` 전체)이 0개(`no_store_600m`)이거나 최근접 역이 2km 넘는(`station_over_2km`) 대표점 목록. 역 목록이 비어 있으면 2km 기준을 조용히 건너뛴 짧은 목록이 나오므로 ValueError로 멈춘다.
- `propose_rep_points`: 동 폴리곤 안 시설 좌표의 경도·위도 각각 중앙값을 제안한다(`store_median`). 중앙점을 쓸 수 없으면 — 폴리곤 밖이거나(오목한 동), 폴리곤 안이라도 600m 안에 시설이 없으면(서쪽·동쪽 끝에 상가가 몰리고 가운데가 공원·하천인 동) — 동 안 시설 중 600m 안 시설이 가장 많은 곳으로 한다(`store_densest`). 동률이면 중앙점에 가까운 곳, 그다음 `(source, source_id)` 순. 그래서 옮긴 대표점은 늘 600m 안에 시설이 1개 이상이다("보정 후 상가 0개 대표점 0개" 수락 기준). 폴리곤 안에 시설이 없으면 제안하지 않는다. DB는 바꾸지 않는다.
- `apply_rep_point`: 사람이 고른 제안만 적용한다. 좌표가 경계 밖이면 거부하고, `rep_point_source`를 방법 이름으로 바꾼다. 그 동의 `dong_score` 행은 낡았으므로 같은 트랜잭션에서 지운다. `compute_dong_scores`를 다시 돌려 채운다. `adm_dong` 재적재는 `rep_point_source`가 `point_on_surface`가 아니면 대표점을 유지한다(S1a).

## 테스트 (수락 기준 대응)

| 수락 기준 / 요청 | 테스트 |
|---|---|
| 백분위 동률·0건·카테고리 하나 | `test_percentile_ties_share_the_upper_rank`, `test_percentile_zero_count_is_zero_even_when_everyone_has_zero`, `test_amenity_score_with_a_single_category_uses_only_that_category` |
| 이분 탐색 = 선형 정의(속성 테스트) | `test_bisect_scores_equal_the_linear_definition_on_random_data` |
| 격자 조인 = 역 전체 스캔(정의) | `test_station_measures_match_brute_force_on_random_layout`(먼 점·환승역 포함, 정확히 같음) |
| 배치 크기 제한 | `test_point_scoring_refuses_batches_over_the_chunk_limit`(5,000개 통과, 5,001개 거부) |
| 모든 동이 두 점수를 가진다(합성 3개 동) | `test_every_dong_gets_both_scores`, `test_inactive_categories_are_reported_stored_as_null_and_versioned` |
| 자료 없음은 0이 아니라 NULL | `test_amenity_score_is_none_when_no_category_has_data`, `test_transit_score_bounds_and_midpoint`, `test_amenity_score_is_null_when_no_dong_has_any_facility_nearby`, `test_point_without_station_input_has_unknown_transit` |
| 계산 전 확인(동 수·빈 입력) | `test_compute_refuses_wrong_dong_count_without_touching_scores`, `test_compute_refuses_empty_adm_dong`, `test_compute_refuses_missing_inputs_without_touching_scores`(역·amenity·bus_stop), `test_rep_point_check_needs_station_input` |
| 커밋 보장·부분 기준 거부 | `test_compute_commits_when_called_without_open_transaction`, `test_point_scoring_refuses_partial_dong_reference` |
| 서울 밖 좌표 제거·건수 보고 | `test_load_drops_points_outside_seoul_and_reports_counts`, `test_load_bus_stops` |
| 버린 행 비율 관문 | `test_too_many_dropped_rows_fail_the_whole_load`, `test_drop_share_gate_ignores_out_of_scope_rows_and_allows_the_limit` |
| 첫 적재 코드 불일치·0행 카테고리 거부·경고 | `test_first_load_fails_when_a_category_has_no_rows`, `test_cli_allows_empty_category_only_with_explicit_flag`, `test_first_load_fails_when_codes_do_not_match`(전부 옛 코드: 기본 한도·한도 끔, 67% 옛 코드), `test_first_load_succeeds_when_most_rows_are_valid_out_of_scope_codes`(범위 밖 6행 + 범위 안 4행), `test_load_warns_for_categories_without_incoming_rows` |
| 보류는 커밋 뒤 실패(CLI 종료 코드 1) | `test_held_category_raises_after_committing_the_other_units`, `test_cli_exits_non_zero_when_a_category_is_held` |
| 행이 없는 조회 결과는 분명한 오류(pyright) | `test_load_raises_clear_error_when_boundary_check_returns_no_row` |
| 업종 매핑 | `test_category_mapping`(개편 전 코드 포함), `test_parse_fails_when_mapped_code_names_differ_from_expected`, `test_parse_name_check_ignores_spacing` |
| 멱등 재적재 | `test_reloading_same_snapshot_is_idempotent` |
| 보류 카테고리 ↔ 교체 카테고리 이동 | `test_store_moving_from_held_category_to_replaced_category` |
| 파일 사이 중복·짧은 행 | `test_duplicate_ids_across_files_are_dropped_and_counted`, `test_parse_sbiz_drops_and_counts_unknown_and_bad_rows` |
| 임의 좌표 점수 | `test_arbitrary_point_scores_match_dong_at_same_location`, `test_point_scoring_works_in_read_only_transaction`, `test_nearest_station_uses_metric_distance_not_degrees` |
| 대표점 제안·적용 | `test_rep_point_issues_flag_no_store_and_far_station`, `test_proposal_moves_to_store_median_and_apply_marks_source`, `test_proposal_in_empty_gap_falls_back_to_densest_store`(두 군집, 적용 뒤 0건 대표점 없음·`dong_score` 무효화), `test_proposal_falls_back_to_densest_store_when_median_is_outside` |
| 권한 | `test_loader_role_loads_and_api_role_only_reads` |

커버리지(`pytest --cov=sari --cov-fail-under=80`, 2026-10-29 3차 리뷰 반영 뒤 다시 잼, 141개 통과): 전체 92.62%, `sari/scores.py` 99%, `sari/data/amenity.py` 98%. 빠진 줄은 `__main__` 블록과 "조회가 행을 돌려주지 않음" 분기다. `EXPLAIN`으로 반경 검색이 `amenity_geog_idx`(Bitmap Index Scan)를 타는 것을 확인했다(합성 5만 행). `uv run --with pyright pyright sari`: 오류 0개(S1a 수정 병합 `b3ce760` 이후).

## TDD 진행 기록 (사실)

| 커밋 | 순서 | 근거 |
|---|---|---|
| `bed180f`, `5860aab` (첫 구현) | 테스트와 코드를 **같은 커밋**에 넣었다. RED 체크포인트 커밋이 따로 없다 | 테스트 파일을 모듈보다 먼저 썼지만, 구현 전 실행은 수집 단계의 ImportError(모듈이 아직 없음)뿐이었다. 동작 수준의 RED는 기록하지 않았다 |
| `9121bdb`, `b137ed5` (DB 리뷰 반영) | 실패 테스트를 먼저 쓰고 돌린 뒤 고쳤다. 테스트와 수정은 같은 커밋이다 | 구현 전 실행: 7개 실패, 47개 통과(`test_amenity.py`·`test_scores.py`). 새 테스트 둘(분류명 공백 무시, 미터 거리 최근접 역)은 그때도 통과했다(기존 코드가 이미 만족해 회귀 방지용). 중복 키 검사 단언은 GREEN 뒤에 더했다 |
| `1f34bde` → `da74d1a` RED → `2415846`, `ed903ef` GREEN (성능) | 바꾸기 전 동작을 고정하는 테스트를 먼저 커밋했다. 이어 RED 체크포인트를 따로 커밋했다 | `1f34bde`: 역 측정을 무식한 SQL 정의와 비교하는 테스트. 바꾸기 전 구현에서 통과(정확히 같음). RED: `sort_reference`·`MAX_POINTS_PER_CALL`이 없어 `test_scores.py` 수집 단계 ImportError. GREEN: `test_scores.py` 32개 통과(이분 탐색) → 같은 32개 통과(격자 조인). 이어 전체 121개 통과, 커버리지 91.2% |
| `7d6f9c3` RED → `28d9cdc`, `70a3eff` GREEN (silent-failure 리뷰 반영) | RED 체크포인트를 따로 커밋했다 | RED: 26개 실패, 40개 통과. 원인은 모두 아직 없는 동작이었다(LoadHeldError 없음, 비율 관문 없음, `max_drop_share`·`expected_dongs` 인자 없음, None 대신 0.0, 사전 확인 없음, `amenity.py:242`의 TypeError). GREEN: 적재기 37개 통과 → 전체 102개 통과. pyright 오류 6개 → 5개(S3 파일 0개) |
| `fc0a7b1` RED → `19c01b0` GREEN (santa 리뷰 반영, 2026-10-29) | RED 체크포인트를 따로 커밋했다 | RED: 새 테스트 5개 실패(부분 기준 거부 없음, 첫 적재 관문 2건 없음, 경고 없음, 다른 연결에서 dong_score 0행 = 커밋 안 됨), 69개 통과(`test_amenity.py`·`test_scores.py`). GREEN: 같은 두 파일 74개 통과 |
| `d31966e` RED → `b98772f` GREEN (2차 santa 리뷰 HIGH, 2026-10-29) | RED 체크포인트를 따로 커밋했다 | 첫 적재 관문이 형식은 맞는 범위 밖 업종까지 세어 실제 서울 파일을 모두 막았다. RED: 5개 실패(범위 밖 다수 파일 거부, `invalid_code` 사유 없음), 37개 통과(`test_amenity.py`). GREEN: 42개 통과 |
| `177682f` RED → `c5ef4c2` GREEN (3차 santa 리뷰 MEDIUM, 2026-10-29) | RED 체크포인트를 따로 커밋했다 | 첫 적재의 0행 카테고리가 경고만 남기고 성공했다. RED: 19개 실패(대부분 아직 없는 `allow_empty_category` 인자의 TypeError), 25개 통과(`test_amenity.py`). GREEN: 44개 통과. 다른 동작을 보는 기존 테스트는 일부 카테고리만 있는 작은 파일을 쓰므로 테스트 안 `load_amenity` 래퍼가 허용을 켠다 |

## 남은 일 (실데이터)

- 15083033 서울 파일을 국내 PC에서 받아 `raw/sbiz_store/<수집일>/`로 적재한다. 다음 갱신이 2026-10-31 예정이라 갱신 뒤 다시 받는다. 실제 머리글이 `상가업소번호·상호명·상권업종중분류명·상권업종소분류코드·상권업종소분류명·경도·위도`인지 확인한다. 분류명 대조가 실패하면 공식 업종코드 파일(15067631)로 코드표를 고친다.
- 심평원 병원·약국(15001698·15001673): 별도 `source`로 넣는다. 상가정보와 같은 시설이 두 번 세지지 않게 중복 제거 규칙(이름+거리)을 정한다.
- OA-15067 버스정류소: 실제 CSV 머리글이 미리보기(`노드 ID·정류소명·X좌표·Y좌표`)와 같은지 첫 파일에서 확인한다. 서울 버스는 경기도 정류소에도 서므로 서울 밖 비율이 5%를 넘을 수 있다. 그러면 관문에 걸린다. 비율을 확인하고 근거를 남긴 뒤에만 `--max-drop-share`를 올린다.
- S2 역 데이터가 나오면 `StationPoint` 목록(환승역 묶음 포함)과 버전 문자열로 `compute_dong_scores`를 돌린다. 점수 계산 CLI도 그때 붙인다.
- 427개 동 실행 뒤 대표점 점검 보고서(옮긴 동 목록, 카테고리별 0건 동 목록)를 남기고, 옮긴 동은 S2 `dong_station_walk`를 다시 계산한다.
- 교차 검증: 행정동 폴리곤 안 편의점 수 vs OA-22172 편의점 점포 수, 상관계수 ≥ 0.8.
