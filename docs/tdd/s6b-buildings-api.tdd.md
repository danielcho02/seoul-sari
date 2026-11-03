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
| `backend/sari/api/predictions.py` | S7a `predictions.csv` 읽기(표준 라이브러리 csv, manifest sha256 확인), S6a → S7a 키 변환 |
| `backend/sari/api/schemas.py` | `BuildingRequest(AreaRequest)`와 응답 모델 |
| `backend/sari/api/bench_buildings.py` | 합성 서울 규모 벤치 |
| `backend/sari/db/migrations/202611031000_building_dong_adm_cover.sql` | S6a MEDIUM 7: `building_dong_adm_idx`를 `(adm_cd10, building_key)`로 |
| `backend/sari/db/migrations/202611031010_building_stats_area.sql` | `building_stats.area_m2_p50`(응답 `area_m2`). S6a 적재기 `_INSERT_STATS`가 채운다 |
| `backend/tests/s6b_fixtures.py`, `test_buildings_api.py` | S4 세계(행정동 12개·실제 역 좌표 그래프) 위 건물 82개(동마다 일반 7개 + 특수 5개, 사직동은 없음), 테스트 |
| `docs/api/openapi.json`, `frontend/src/api/openapi.snapshot.json` | 재생성(기존 S4 스키마는 바뀌지 않음, 새 스키마 20개) |
| `infra/template.yaml` | 라우트 `POST /v1/recommendations/buildings`, 스로틀 2 rps·버스트 4(S4와 같음) |

S4 코드는 복사하지 않고 나눠 쓴다: `fetch_source_meta`(출처 기준일)·`weighted_score`(가중합)·`known_percentiles`를 `sari.recommend`에서 함수로 뺐고, `build_sources`·`lambda_event(url)`·벤치 도우미를 공개 이름으로 바꿨다. S4 테스트는 그대로 통과한다.

## 4. 계산

1. **대상 동 확인**: 형식(`^11\d{8}$`, 1~10개, 중복 없음)은 Pydantic이, `adm_dong`에 있는지는 읽기 전용 연결에서 확인한다. 없는 코드는 같은 봉투 422(`fields: ["adm_cd10s.<위치>"]`)다.
2. **후보 읽기**: `building_dong_adm_idx`로 대상 동의 건물 키만 읽고(Index Only Scan), 건물·요청 면적 구간 통계·도보·점수는 기본 키로 붙인다. 도보(`building_station_walk`)는 `graph_sha256`이 지금 그래프 파일과 같을 때만 쓴다.
3. **통근(D1)**: 대상 동 대표점과 "좌표 + 지금 그래프 도보"가 있는 건물을 한 번의 역방향 다익스트라(S2 `commute_minutes`)로 같이 계산한다. 건물은 `basis = building`, 나머지(오피스텔·연립다세대, 좌표 없는 아파트, 예전 그래프 도보)는 그 동 대표점 값으로 `basis = dong`이다. 예전 그래프 도보가 있으면 건물 수를 경고 로그로 남긴다.
4. **하드 필터 퍼널**: 요청 유형(D2 세 유형) → 요청 `area_band` 통계가 있음(선호 면적) → 최근 12개월 월세 중앙값 ≤ 최대 월세이고 보증금 중앙값 ≤ 최대 보증금 → `min_build_year` 이상(값이 있으면 건축연도 모름도 뺀다) → 통근 ≤ 최대 통근(닿지 않음 제외). 단계마다 남은 수가 `funnel`이다.
5. **모자란 동**: 후보가 `MIN_CANDIDATES = 5` 미만이면 처음으로 5 밑이 된 단계(`FEW_BUILDINGS`·`FEW_IN_AREA_BAND`·`FEW_IN_BUDGET`·`FEW_IN_BUILD_YEAR`·`FEW_IN_COMMUTE`)를 붙인다. 요청 유형이 단독다가구뿐이면 `NO_BUILDING_TYPE`이고 동 시세는 단독다가구로 보인다(D2).
6. **점수**: 같은 요청의 모든 후보 건물 안 중간 순위 백분위(S4와 같다). 주거비 = 환산월세(월세 중앙값 + 보증금 중앙값 × 전환율 / 12, 전환율이 없으면 월세 중앙값)가 낮을수록, 통근 = 짧을수록, 교통·생활편의 = 건물 기준이면 `building_score`, 아니면 `dong_score`(모르면 null → 총점에 50). 동 안에서 점수 순, 같으면 건물 키 순, 동마다 `limit`개.
7. **표본**: 건물 통계 표본이 `SMALL_SAMPLE = 10` 미만이면 `small_sample`이고, 이유 문장에 같은 유형·면적 구간의 동 시세(S1b `rent_stats`, 대체 수준이 구·서울이면 "구 시세"·"서울 시세")를 함께 적는다.
8. **예상 월세**: `SARI_RENT_MODEL_DIR`(S7a `derived/rent-model/<수집일>/`)가 있으면 처음 쓸 때 읽어 둔다. 건물 × 요청 구간 예측이 있으면 `source = model | baseline`과 보증금 단계 5개, 없으면 `recent_median`(최근 중앙값 한 단계)이다. S7a 키에는 산 여부가 없어 산 지번 건물에는 붙이지 않는다. 파일이 없거나 깨지면(sha256·열·출처·숫자) 오류 로그를 남기고 모두 `recent_median`으로 답한다(`meta.sources.rent_model = null`).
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
| 후보 5개 미만 동에 이유 코드(첫 미달 단계), 퍼널은 줄기만 한다 | 수락 기준 1 | `test_shortage_reason_is_the_first_stage_below_the_minimum`(7가지), `test_dong_with_fewer_than_five_candidates_gets_a_reason`(5가지) |
| 표본이 작으면 표본 수와 동 시세를 함께 낸다 | 위험 항목 | `test_small_sample_buildings_show_the_count_next_to_the_dong_rent` |
| 최근 실거래 수준·전용면적·건축연도가 `building_stats` 그대로다 | PRD 5.3 | `test_recent_values_come_from_building_stats`, `test_stats_keep_the_median_exclusive_area_for_the_s6b_response`(S6a 적재기) |
| S7a가 없으면 `recent_median`, 있으면 `model`·단계 5개(보증금이 오르면 월세가 내림)·`meta.sources.rent_model`, 다른 구간·산 지번에는 붙지 않음 | 요구 1 | `test_without_an_s7a_export_*`, `test_s7a_export_is_used_when_present`, `test_s7a_prediction_for_another_band_is_not_used`, `test_s7a_prediction_is_not_attached_to_a_san_lot` |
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
| 계약: 라우트·봉투 오류·`basis`·`expected.source`·`maxItems 10`, 커밋된 openapi.json = 코드 | 계약 | `test_contract_has_the_buildings_route_with_enveloped_errors`, `test_committed_openapi_matches_code`(S4) |
| 따뜻한 상태 p95 ≤ 1초 | 수락 기준 5 | `test_buildings_bench_times_the_full_request_path_on_a_small_db`(늘), `test_buildings_p95_within_budget_at_seoul_scale`(`SARI_BENCH=1`) |

## 6. 벤치

`TEST_DATABASE_URL=… uv run python -m sari.api.bench_buildings --rows 1000000 --per-dong 100 --repeats 50` (로컬 PostgreSQL 16.15 + PostGIS, 이 세션의 클라우드 컨테이너). 합성 서울: 행정동 427개, 월세 계약 100만 건, 건물 42,700개(아파트 1/3에 좌표·도보·점수), 역 385개. 요청은 늘 대상 동 10개(최대)이고 절반은 거의 모두 통과시키는 넉넉한 조건(`limit` 20)이다. 첫 3번은 버린다.

| 측정(50회) | p50 | p95 | 최대 |
|---|---:|---:|---:|
| 전체 요청(Mangum 핸들러, 요청마다 DB 접속 포함) | 83.6ms | 140.2ms | 142.8ms |
| 건물 SQL만(접속 포함) | 63.8ms | 89.6ms | 100.0ms |

상태 200이 50/50, 요청당 돌려준 건물 평균 65.5개. 배포본(us-east-1 Lambda 512MB ↔ RDS t3.micro)은 사람이 다시 잰다.

## 7. RED → GREEN 기록

1. 마이그레이션·적재기: `test_stats_keep_the_median_exclusive_area_for_the_s6b_response` RED(`TypeError: float() argument must be … not 'NoneType'` — 열은 생겼지만 적재기가 채우지 않음) → `_INSERT_STATS`에 `percentile_cont(0.5) … area_m2` → `tests/test_buildings.py` 42 passed.
2. API: `tests/test_buildings_api.py`를 먼저 쓰고 돌림 → 수집 오류(`sari.api.buildings`·`sari.recommend_buildings`·`sari.api.predictions` 없음). 구현 뒤 71 passed. 첫 통과라 응답을 직접 열어 건물/동 기준 통근, 표본 문구의 동·구 시세, 사직동 `FEW_BUILDINGS`를 눈으로 확인했다.
3. 리뷰 반영: 8장.

## 8. 리뷰

(리뷰 반영 뒤 채운다)

## 9. 확인한 것과 못 한 것

- 확인: `uv sync --locked --group model`, `ruff check`, `ruff format --check`, `pyright sari`, `pytest --cov=sari --cov-fail-under=80`(로컬 PostGIS, DB 테스트 포함), 프런트 `npm ci`·`lint`·`coverage`, `sam validate --lint`, `sam build`(API 패키지 32MB).
- 미검증(실데이터): 수락 기준 1 "페르소나 3개 × 상위 3개 동 중 7곳 이상에서 예산 안 후보 5개 이상". 합성 데이터로는 의미가 없어 재지 않았다. 실데이터 적재 뒤 `shortage_reason` 분포와 함께 잰다.
- 미검증(배포본): 따뜻한 상태 p95 ≤ 1초는 로컬 합성 벤치 수치뿐이다.

## 10. 남은 일

- S6b 화면(S5b 병합 뒤): 동 상세 건물 목록, `location`이 있으면 그 좌표, 없으면 `address`를 브라우저에서 지오코딩해 표시만(실패하면 핀 없이 목록에만). `basis = dong`은 "동 기준"으로 표시.
- S7a 예측을 Lambda에 싣는 방법(`SARI_RENT_MODEL_DIR`는 로컬 경로만 읽는다). 통근 그래프 파일과 같은 방식으로 인프라에서 정한다.
- S7a 키에 산 여부를 넣으면(`rent_contract`에 `LOTNO_SE`) 산 지번 건물에도 예측을 붙인다.
- 예산 필터는 건물 통계의 중앙값 기준이다. 실데이터에서 후보가 너무 적으면 25분위 기준이나 S7a 보증금 단계별 예상 월세 기준을 검토한다(설정값 `MIN_CANDIDATES`·`SMALL_SAMPLE`도).
- 이미 적재된 `building_stats`의 `area_m2_p50`은 다음 건물 적재 전까지 null이다.
