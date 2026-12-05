# S6b 건물·단지 추천 API — TDD 기록

## 1. 근거와 범위

- 계획: [개발 계획](../plan.md) 5장 S6b(수락 기준·위험), 6장 D1(좌표는 OA-15818 아파트만 저장, 나머지는 동 기준)·D2(B: 아파트·오피스텔·연립다세대, 건물 후보는 12개월 월세 3건 이상)·D3(A: 세대수 없음), 부록 A(계약)·B(페르소나).
- 따른 패턴: S4 지역 추천([s4-area-api.tdd.md](s4-area-api.tdd.md)) — 요청 검증기, 오류 봉투, 읽기 전용 연결, `CommuteStore`, 템플릿 이유 문장, `python -m sari.api.bench` 벤치.
- 범위: 백엔드 API, S6a 리뷰 MEDIUM 7(인덱스), 계약·OpenAPI·프런트 스냅샷, 인프라 라우트·스로틀, 합성 데이터 벤치.
- 범위 밖: S6b 화면(S5b 병합 뒤 별도 PR), Bedrock 문장(S7b), 실데이터 적재, AWS 배포.

## 2. 사용자 여정

1. 지역 추천(S4)에서 고른 동(최대 10개) 안에서, 같은 조건(예산·통근·면적·유형)과 건축연도 하한을 만족하는 건물·단지를 동마다 적합도 순으로 받고 싶다.
2. 건물의 최근 실거래 수준과 표본 수를 보고, 표본이 적으면 동 시세와 나란히 비교하고 싶다.
3. 통근시간이 건물 위치로 계산됐는지 동 대표점 값인지 알고 싶다.
4. 후보가 적은 동은 왜 적은지(예산·건축연도·통근 등) 알고 싶다.

## 3. 산출물

| 파일 | 내용 |
|---|---|
| `backend/sari/recommend_buildings.py` | 하드 필터 퍼널, 모자란 동 이유 코드, 후보 안 백분위 가중합, 템플릿 문장(순수 함수), 건물·동 SQL(읽기 전용) |
| `backend/sari/api/buildings.py` | 라우트(얇게), `PredictionStore`(S7a 예측 지연 로드), 응답 조립 |
| `backend/sari/api/predictions.py` | S7a `predictions.csv` 읽기(표준 라이브러리 csv, manifest sha256 확인), 기존 CSV 키를 일반 지번 PNU로 변환, DB 발행본 조회 |
| `backend/sari/api/schemas.py` | `BuildingRequest(AreaRequest)`와 응답 모델 |
| `backend/sari/api/bench_buildings.py` | 합성 서울 규모 벤치 |
| `backend/sari/db/migrations/202611031300_building_dong_adm_cover.sql` | S6a MEDIUM 7: `building_dong_adm_idx`를 `(adm_cd10, building_key)`로 |
| `backend/sari/db/migrations/202611031310_building_stats_area.sql` | `building_stats.area_m2_p50`(응답 `area_m2`). S6a 적재기 `_INSERT_STATS`가 채운다 |
| `backend/tests/s6b_fixtures.py`, `test_buildings_api.py` | S4 세계(행정동 12개·실제 역 좌표 그래프) 위 건물 82개(동마다 일반 7개 + 특수 5개, 사직동은 없음), 테스트 |
| `docs/api/openapi.json`, `frontend/src/api/openapi.snapshot.json` | 재생성(기존 S4 스키마는 바뀌지 않음, 새 스키마 20개) |
| `infra/template.yaml` | 라우트 `POST /v1/recommendations/buildings`, 스로틀 2 rps·버스트 4(S4와 같음) |

S4 코드는 복사하지 않고 나눠 쓴다: `fetch_source_meta`(출처 기준일)·`weighted_score`(가중합)·`known_percentiles`를 `sari.recommend`에서 함수로 뺐고, `build_sources`·`lambda_event(url)`·벤치 도우미를 공개 이름으로 바꿨다. S4 테스트는 그대로 통과한다.

## 4. 계산

1. **대상 동 확인**: 형식(`^11\d{8}$`, 1~10개, 중복 없음)은 Pydantic이, `adm_dong`에 있는지는 읽기 전용 연결에서 확인한다. 없는 코드는 같은 봉투 422(`fields: ["adm_cd10s.<위치>"]`)다.
2. **후보 읽기**: `building_dong_adm_idx`로 대상 동의 건물 키만 읽고(Index Only Scan), 건물·요청 면적 구간 통계·도보·점수는 기본 키로 붙인다. 도보(`building_station_walk`)와 건물 점수(`building_score`)는 같은 트랜잭션에서 함께 쓰이므로 그래프 버전은 `building_score.graph_sha256` 하나다(#51). 이 값이 지금 그래프 파일과 같을 때만 둘 다 쓴다. NULL·불일치·점수 행 없음이면 둘 다 동 기준이다.
3. **통근(D1)**: 대상 동 대표점과 "좌표 + 지금 그래프 도보"가 있는 건물을 한 번의 역방향 다익스트라(S2 `commute_minutes`)로 같이 계산한다. 건물은 `basis = building`, 나머지(오피스텔·연립다세대, 좌표 없는 아파트, 예전 그래프 도보)는 그 동 대표점 값으로 `basis = dong`이다. 예전 그래프 도보가 있으면 건물 수를 경고 로그로 남긴다.
4. **하드 필터 퍼널**: 요청 유형(D2 세 유형) → 요청 `area_band` 통계가 있음(선호 면적) → 최근 12개월 월세 중앙값 ≤ 최대 월세이고 보증금 중앙값 ≤ 최대 보증금 → `min_build_year` 이상(값이 있으면 건축연도 모름도 뺀다) → 통근 ≤ 최대 통근(닿지 않음 제외). 단계마다 남은 수가 `funnel`이다.
5. **모자란 동**: 후보가 `MIN_CANDIDATES = 5` 미만이면 처음으로 5 밑이 된 단계(`FEW_BUILDINGS`·`FEW_IN_AREA_BAND`·`FEW_IN_BUDGET`·`FEW_IN_BUILD_YEAR`·`FEW_IN_COMMUTE`)를 붙인다. 요청 유형이 단독다가구뿐이면 `NO_BUILDING_TYPE`이고 동 시세는 단독다가구로 보인다(D2).
6. **점수**: 같은 요청의 모든 후보 건물 안 중간 순위 백분위(S4와 같다). 주거비 = 환산월세(월세 중앙값 + 보증금 중앙값 × 전환율 / 12, 전환율이 없으면 월세 중앙값)가 낮을수록, 통근 = 짧을수록, 교통·생활편의 = 건물 기준(위 2의 그래프 버전이 맞을 때)이면 `building_score`, 아니면 `dong_score`(모르면 null → 총점에 50). 동 안에서 점수 순, 같으면 건물 키 순, 동마다 `limit`개.
7. **표본**: 건물 통계 표본이 `SMALL_SAMPLE = 10` 미만이면 `small_sample`이고, 이유 문장에 같은 유형·면적 구간의 동 시세(S1b `rent_stats`, 대체 수준이 구·서울이면 "구 시세"·"서울 시세")를 함께 적는다.
8. **예상 월세**는 `SARI_RENT_MODEL_DIR`(S7a `derived/rent-model/<수집일>/`)가 설정돼 있으면 해당 CSV에서 읽고, 설정이 없으면 DB의 활성 발행본에서 조회한다.
   - 현재 건물 키는 일반·산 지번을 구분하는 PNU 19자리와 주택유형 코드로 구성한다. 기존 CSV의 `법정동코드-본번-부번-한글 주택유형` 키는 일반 지번에만 연결한다. 같은 건물·면적 구간에 두 키가 모두 있으면 PNU 행을 쓴다.
   - CSV는 열 이름으로 읽어 7열·9열을 모두 받는다. 보증금 단계 중 `extrapolated`와 0만원 예측을 제외한다. 예측이 남으면 출처(`model` 또는 `baseline`)와 단계를 반환하고, 없으면 `recent_median` 한 단계를 반환한다.
   - 설정된 CSV가 없거나 깨지면(sha256·열·출처·숫자) 오류 로그를 남기고 최근 중앙값으로 답한다. 이때 `meta.sources.rent_model`은 `null`이고 `rent_model_status`는 `unavailable`이다.
9. **지도 핀(규칙 1)**: 서버는 지오코딩하지 않는다. 저장된 좌표(`location`, 아파트만)와 지번 주소(`address`, 우리 데이터로 만든 문자열)만 준다. 좌표 없는 건물의 핀은 S6b 화면이 브라우저에서 카카오 JS SDK로 그때그때 찍는다.

## 5. 수락 기준 ↔ 테스트

| 요구 | 근거 | 테스트 |
|---|---|---|
| 페르소나 3개 × S4 상위 3개 동의 모든 후보가 하드 필터(예산·통근·면적 구간·유형·동 소속)를 만족한다 | 수락 기준 2 | `test_persona_buildings_in_top3_areas_all_satisfy_hard_filters[P1·P2·P3]` |
| 건축연도 하한: 더 오래됐거나 모르는 건물은 빠진다 | 산출물 "선호 건축연도 필터" | `test_min_build_year_drops_older_and_unknown_years` |
| 선호 면적은 `area_band` 통계로 거른다 | 산출물 "선호 면적 필터" | `test_area_band_is_the_preferred_area_filter` |
| 유형 부분집합, 단독다가구만이면 건물 없음 + `NO_BUILDING_TYPE` + 동 시세 | D2 | `test_housing_type_subset_returns_only_those_types`, `test_detached_only_request_has_no_building_candidates` |
| 좌표 건물은 `building_station_walk`로 새로 계산(`basis = building`, 독립 계산값과 같고 동 값보다 짧음) | 수락 기준 3 | `test_building_with_stored_coordinates_gets_its_own_commute` |
| 좌표 없는 건물은 동 대표점 값 + `basis = dong` + 문장에 "동 대표점 기준" | 수락 기준 3 | `test_building_without_coordinates_uses_the_dong_value_and_says_so` |
| 통근 상한은 건물 기준 값으로 건다 | 수락 기준 2·3 | `test_commute_filter_uses_the_building_basis` |
| 예전 그래프 도보 → 동 기준 + 경고 로그, 그래프 sha가 없으면 모두 동 기준 | 정합성 | `test_stale_building_walks_fall_back_to_the_dong_and_are_logged`, `test_no_graph_sha_means_every_building_is_dong_basis` |
| `building_score`가 없으면 생활편의는 동 기준 | D1 | `test_building_without_a_score_row_takes_dong_amenity` |
| 공유 법정동 건물은 후보 동마다 그 동 값으로 나온다 | S6a `shared_beop` | `test_shared_beop_building_appears_in_each_candidate_dong` |
| 후보 5개 미만 동에 이유 코드(첫 미달 단계), 퍼널은 줄기만 한다 | 수락 기준 1 | `test_shortage_reason_is_the_first_stage_below_the_minimum`(7가지), `test_dong_with_fewer_than_five_candidates_gets_a_reason`(6가지, `FEW_IN_AREA_BAND` 포함) |
| 표본이 작으면 표본 수와 동 시세를 함께 낸다 | 위험 항목 | `test_small_sample_buildings_show_the_count_next_to_the_dong_rent` |
| 최근 실거래 수준·전용면적·건축연도가 `building_stats` 그대로다 | PRD 5.3 | `test_recent_values_come_from_building_stats`, `test_stats_keep_the_median_exclusive_area_for_the_s6b_response`(S6a 적재기) |
| S7a 유무에 따른 출처·보증금 단계, 면적 구간과 일반·산 지번 구분 | 요구 1 | `test_without_an_s7a_export_*`, `test_s7a_export_is_used_when_present`, `test_s7a_prediction_for_another_band_is_not_used`, `test_s7a_prediction_is_attached_only_to_the_correct_san_lot` |
| 기존 CSV 일반 지번 호환, 같은 구간의 PNU 행 우선 | 형식 호환 | `test_legacy_export_from_env_matches_general_lots_only`, `test_prediction_parser_prefers_pnu_per_band_even_if_all_its_steps_are_hidden` |
| S7a 키·열이 모델 내보내기와 같다 | 형식 고정 | `test_s7a_key_matches_the_model_export_key` |
| S7a 파일은 한 번 읽고, 깨지면(5가지) 500이 아니라 `recent_median` + 오류 로그 | 견고성 | `test_prediction_file_from_env_loads_once`, `test_broken_s7a_export_falls_back_to_the_median_and_is_logged`, `test_prediction_parser_*` |
| 목록 상한(11개)·빈 목록·중복·형식·서울 밖 코드 등 잘못된 입력 → 봉투 422, S4 규칙 그대로 | 수락 기준 4 | `test_invalid_input_returns_enveloped_422`(15가지), `test_missing_target_dongs_is_422`, `test_request_reuses_the_s4_validator` |
| 형식은 맞지만 없는 동 코드 → 봉투 422(위치 경로) | 요구 1 | `test_unknown_but_well_formed_dong_code_is_422_with_its_position` |
| 검증 실패는 DB에 접속하지 않는다 | S4와 같다 | `test_invalid_input_never_opens_a_db_connection` |
| 월세 미적재 503, DB 장애 503 봉투 | S4와 같다 | `test_missing_rent_data_is_503`, `test_db_down_returns_503_envelope` |
| 읽기 전용 사용자(`sari_api`)로 답한다 | 보안 | `test_api_answers_as_the_read_only_user` |
| 대상 동 조회가 `(adm_cd10, building_key)` 인덱스만 읽는다 | S6a MEDIUM 7 | `test_building_query_reads_target_dongs_from_the_covering_index` |
| 요청 중 외부 연결 없음(카카오·VWorld·data.go.kr) | 규칙 1·7 | `test_request_makes_no_outbound_network_call` |
| 로그에 목적지가 없고 지연시간·결과 수만 남는다 | 규칙 1 | `test_logs_never_contain_destination` |
| 예산 경계(중앙값 = 상한)는 통과, 1만원 밑이면 빠진다 | 리뷰(Python) MEDIUM 5 | `test_budget_boundary_is_inclusive` |
| 통근 경계는 반올림 전 값으로 건다(⌈분⌉ 통과, ⌊분⌋ 탈락) | 리뷰(Python) MEDIUM 5 | `test_commute_boundary_uses_the_unrounded_minutes` |
| 하드 필터 검사의 면적 구간은 응답 복사가 아니라 DB `building_stats`로 확인 | 리뷰(Python) MEDIUM 5 | `_check_hard_filters` |
| 통근 데이터에 없는 동은 경고 로그, 동 기준 건물은 빠지고 좌표 건물만 남는다 | 리뷰(Python) MEDIUM 5 | `test_dong_missing_from_commute_data_is_logged` |
| 공유 법정동 건물은 백분위에서 한 번만 센다(같은 건물 = 같은 주거비 백분위, 서로 다른 건물 평균 50) | 리뷰(Python) MEDIUM 4·DB LOW 5 | `test_shared_building_is_counted_once_in_the_cost_percentile` |
| 좌표가 있는데 동 기준이 된 건물에 "좌표가 없어"라고 쓰지 않는다 | 리뷰(Python) HIGH 1 | `test_stale_building_walks_fall_back_to_the_dong_and_are_logged` |
| 깨진 예측 파일은 300초 동안 다시 읽지 않고, 32MB를 넘으면 읽기 전에 거부, `csv.Error`도 대체값 | 리뷰(보안) MEDIUM 1·LOW 2, Python HIGH 2·MEDIUM 3 | `test_prediction_load_failure_is_remembered_until_the_retry_interval`, `test_oversized_prediction_file_is_refused_before_reading`, `test_csv_module_error_falls_back_instead_of_500` |
| S7a 내보내기를 열 이름으로 읽는다(7열·#51의 9열·순서 무관), `extrapolated`·0만원 단계는 건너뛰고 남는 단계가 없으면 최근 중앙값, 필수 열이 없으면 파일 전체를 버린다 | 적대 리뷰 X2 | `test_nine_column_export_is_read_by_column_name_and_skips_extrapolated_steps`, `test_columns_may_come_in_any_order`, `test_building_with_only_extrapolated_steps_falls_back_to_the_median`, `test_missing_required_column_rejects_the_file`, `test_s7a_key_matches_the_model_export_key` |
| 예측 파일 상태를 `meta.sources.rent_model_status`(`ok`·`not_configured`·`unavailable`)로 드러낸다 | 적대 리뷰 X2 | `test_meta_reports_the_rent_model_status`, `test_broken_s7a_export_falls_back_to_the_median_and_is_logged` |
| 계약: 라우트·봉투 오류·`basis`·`expected.source`·`maxItems 10`, 커밋된 openapi.json = 코드 | 계약 | `test_contract_has_the_buildings_route_with_enveloped_errors`, `test_committed_openapi_matches_code`(S4) |
| 따뜻한 상태 p95 ≤ 1초 | 수락 기준 5 | `test_buildings_bench_times_the_full_request_path_on_a_small_db`(늘), `test_buildings_p95_within_budget_at_seoul_scale`(`SARI_BENCH=1`) |

## 6. 벤치

`TEST_DATABASE_URL=… uv run python -m sari.api.bench_buildings --rows 1000000 --per-dong 100 --repeats 50` (로컬 PostgreSQL 16.15 + PostGIS, 이 세션의 클라우드 컨테이너). 합성 서울: 행정동 427개, 월세 계약 100만 건, 건물 42,700개(아파트 1/3에 좌표·도보·점수), 역 385개. 요청은 늘 대상 동 10개(최대)이고 절반은 거의 모두 통과시키는 넉넉한 조건(`limit` 20)이다. 첫 3번은 버린다.

| 측정(50회) | p50 | p95 | 최대 |
|---|---:|---:|---:|
| 전체 요청(Mangum 핸들러, 요청마다 DB 접속 포함) | 89.9ms | 138.9ms | 149.9ms |
| 건물 SQL만(접속 포함) | 70.4ms | 101.6ms | 118.6ms |

상태 200이 50/50, 요청당 돌려준 건물 평균 65.5개. #51 병합·X1 반영 뒤(main `dad3b9d` 위) 다시 재면 전체 p50 87.6ms·p95 158.8ms·최대 192.3ms, 건물 SQL p95 93.6ms다. 리뷰 반영 전(같은 조건) 측정은 전체 p95 140.2ms, 건물 SQL p95 89.6ms였다(차이는 측정 잡음 범위). 배포본(us-east-1 Lambda 512MB ↔ RDS t3.micro)은 사람이 다시 잰다.

## 7. RED → GREEN 기록

1. 마이그레이션·적재기: `test_stats_keep_the_median_exclusive_area_for_the_s6b_response` RED(`TypeError: float() argument must be … not 'NoneType'` — 열은 생겼지만 적재기가 채우지 않음) → `_INSERT_STATS`에 `percentile_cont(0.5) … area_m2` → `tests/test_buildings.py` 42 passed.
2. API: `tests/test_buildings_api.py`를 먼저 쓰고 돌림 → 수집 오류(`sari.api.buildings`·`sari.recommend_buildings`·`sari.api.predictions` 없음). 구현 뒤 71 passed. 첫 통과라 응답을 직접 열어 건물/동 기준 통근, 표본 문구의 동·구 시세, 사직동 `FEW_BUILDINGS`를 눈으로 확인했다.
3. 보안 리뷰 반영(`c407755`): 새 테스트 3개 RED(`csv.Error`가 그대로 올라옴, `PredictionStore(clock=…)` 없음, 크기 상한 없음) → 실패 기억·크기 상한·`csv.Error` 처리 → 80 passed.
4. Python·DB 리뷰 반영: 새 테스트·단언을 먼저 넣어 3개 RED(동 기준 문장에 "좌표가 없어", 통근 데이터 없는 동 경고 없음, 공유 건물 이중 계산으로 주거비 백분위 평균 ≠ 50) → 고친 뒤 `tests/test_buildings_api.py` 85 passed, 전체 872 passed·3 skipped, 커버리지 97%. 리뷰어가 본 "순서에 따른 실패"는 `tests/test_buildings.py tests/test_buildings_api.py`를 같이 돌려 재현되지 않았다(127 passed, 리뷰 중 파일이 바뀐 때의 실행으로 본다).

## 8. 리뷰

Python·DB·보안 리뷰를 따로 받았다(각각 코드만 주고 내 결론은 주지 않았다). CRITICAL은 없었다.

| 리뷰 | 등급 | 내용 | 처리 |
|---|---|---|---|
| Python | HIGH 1 | 좌표가 있지만 도보가 예전 그래프인 건물의 이유 문장이 "저장된 좌표가 없어"라고 거짓을 말한다 | 고침: 좌표 유무로 문장을 나눔("역 거리와 통근시간은 동 대표점 기준입니다(건물 도보 자료를 다시 계산하는 중).") |
| Python·보안 | HIGH 2·LOW 2 | 깨진 예측 CSV의 `csv.Error`가 `ValueError`가 아니라 모든 요청이 500 | 고침 |
| 보안·Python | MEDIUM 1·3 | 예측 파일 실패를 기억하지 않아 요청마다 큰 파일을 다시 파싱(37MB → 1.9초, 약 245MB) | 고침: 실패를 300초 기억, 32MB 상한, 로그에는 예외 종류만 |
| Python·DB | MEDIUM 4·LOW 5 | 공유 법정동 건물이 두 동에 나오면 백분위에서 두 번 센다 | 고침: (건물 키, 값) 중복 없이 센다(`pooled_percentiles`). 부록 A에 적음 |
| Python | MEDIUM 5 | 면적 구간 단언이 항상 참, 경계·`FEW_IN_AREA_BAND` 끝-끝·통근 데이터 없는 동 테스트 없음 | 고침(테스트 추가, 통근 데이터 없는 동 경고 로그) |
| DB | MEDIUM 1 | 커버링 인덱스는 가시성 맵이 채워져야 힙을 건너뛰고, 테스트는 플래너 설정을 끄고 본다 | 문서화: 적재 역할은 소유자가 아니라 VACUUM을 못 하므로 PG13+ 삽입 기준 autovacuum에 맡긴다(마이그레이션 주석). 테스트는 S4 `test_budget_query_*`와 같은 방식(요청 사항)을 유지 |
| DB | MEDIUM 2 | 좌표 없는 건물에도 LATERAL 도보 조회가 돈다 | 고침: `b.geom IS NOT NULL`을 LATERAL 안으로 |
| DB | LOW 3 | 마이그레이션 잠금 대기 상한 없음 | 고침: 새 파일 두 개에 `SET LOCAL lock_timeout = '5s'`(끝에서 되돌림) |
| DB | LOW 4 | `sam deploy`가 마이그레이션보다 먼저면 그 사이 건물 요청이 503(`area_m2_p50` 없음) | 기록: 배포 때 마이그레이션을 먼저 돌린다(10장) |
| DB | LOW 6 | `statement_timeout` 5초는 문장마다라 최악 4문장이면 Lambda 15초에 가깝다 | 기록(실측은 ms 단위). S4와 같은 설정 |
| Python | LOW 6 | 겹친 동은 `adm_cd10s`만, 부록 A는 위치 경로라고 적음 | 고침: 부록 A 문구를 동작에 맞춤 |
| Python | LOW 7·8 | 중복 도우미, `batch.dongs`에 동·건물이 섞인 이름, 좌표는 있는데 도보가 없는 건물이 경고 없이 동 기준 | 고침: `round_or_none`·`fmt_num`·`amenity_counts` 하나씩, 이름·주석, 경고 대상에 포함 |
| Python | LOW 9 | 예측 CSV의 `beop_cd10`·`housing_type`을 키와 대조하지 않음 | 남김(추측성) |
| 보안 | LOW 4 | 모르는 JSON 키 이름이 422 `fields`로 돌아온다 | 남김: S4부터 있던 공용 동작(`errors._field`), 값은 돌려주지 않는다 |

### 적대 리뷰 1라운드(santa-method, PR 코멘트)

#51·#54와 함께 머지할 때 깨지는 조합(X1~X5)이다. 머지 순서는 #54 → #51 → 이 PR이고, 충돌은 이 PR에서 고친다.

| ID | 처리 |
|---|---|
| X2 (HIGH) 예측 CSV 7열 고정 | 고침: 열 이름으로 읽고 `extrapolated` 단계를 건너뜀, `rent_model_status` 추가 |
| X3 (HIGH) 마이그레이션 순서 | 고침: `202611031300`·`202611031310`으로 이름 변경(#51의 `202611031200` 뒤) |
| X1 (CRITICAL) `building_station_walk.graph_sha256` 삭제(#51) | 고침: #51 머지 뒤 rebase. 신선도 = `building_score.graph_sha256 = 지금 그래프`(없으면 false)이고 역 도보와 건물 점수 둘 다 이 값으로 거른다. 벤치·픽스처는 sha를 점수 행에 쓴다. `NO_SCORE_APT`는 "점수 계산 전 좌표 건물(점수·도보 없음) → 통근·편의시설 모두 동 기준"으로 전제를 바꿨다(`test_building_with_coordinates_but_no_points_yet_is_dong_basis`), 예전 그래프 점수도 쓰지 않는다(`test_building_score_from_an_older_graph_is_not_used`). rebase 직후 CI가 `UndefinedColumn`으로 49 errors, 로컬에서도 503으로 RED를 재현한 뒤 고쳤다 |
| X4 (HIGH) `schema.gen.ts`(#54) | 고침: #54 머지 뒤 main으로 rebase, `npm run gen:api`. 재생성 전 `codegen.test.ts` "keeps schema.gen.ts in step" 실패를 재현했고 재생성 뒤 프런트 372 passed |
| X5 (LOW) 건물 통계 체크섬(#51)에 `area_m2_p50` | 고침: `_CHECKSUMS`에 `quote_nullable(s.area_m2_p50)`(`test_checksum_covers_the_stats_area`). #51의 마이그레이션 테스트가 "적용되는 파일은 #51 하나"라고 가정해 S6b 마이그레이션 둘이 붙자 실패했다 → 그 뒤 파일 전부로 단언을 고침 |

## 9. 확인한 것과 못 한 것

- 확인: `uv sync --locked --group model`, `ruff check`, `ruff format --check`, `pyright sari`, `pytest --cov=sari --cov-fail-under=80`(로컬 PostGIS, DB 테스트 포함), 프런트 `npm ci`·`lint`·`coverage`, `sam validate --lint`, `sam build`(API 패키지 32MB).
- 미검증(실데이터): 수락 기준 1 "페르소나 3개 × 상위 3개 동 중 7곳 이상에서 예산 안 후보 5개 이상". 합성 데이터로는 의미가 없어 재지 않았다. 실데이터 적재 뒤 `shortage_reason` 분포와 함께 잰다.
- 미검증(배포본): 따뜻한 상태 p95 ≤ 1초는 로컬 합성 벤치 수치뿐이다.

## 10. 남은 일

- S6b 화면(S5b 병합 뒤): 동 상세 건물 목록, `location`이 있으면 그 좌표, 없으면 `address`를 브라우저에서 지오코딩해 표시만(실패하면 핀 없이 목록에만). `basis = dong`은 "동 기준"으로 표시.
- 예산 필터는 건물 통계의 중앙값 기준이다. 실데이터에서 후보가 너무 적으면 25분위 기준이나 S7a 보증금 단계별 예상 월세 기준을 검토한다(설정값 `MIN_CANDIDATES`·`SMALL_SAMPLE`도).
- 이미 적재된 `building_stats`의 `area_m2_p50`은 다음 건물 적재 전까지 null이다.
- 배포 순서: 이 PR을 배포할 때는 마이그레이션 Lambda를 먼저 돌린다(새 열이 없으면 건물 요청이 503). `docs/deploy.md` 순서 정리는 별도로.
- 모르는 JSON 키 이름이 422 `fields`에 그대로 돌아오는 S4 공용 동작(보안 LOW 4)은 S4·S6b 공통으로 따로 고친다.
