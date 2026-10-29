# S4 지역 추천 API — TDD 기록

## 1. 근거와 범위

- 계획: [개발 계획](../plan.md) 5장 S4, 부록 A(계약 초안)·B(페르소나), 결정 D4(A: 지하철+도보만)·D5(A: 가중합 + 템플릿 문장이 기본 경로, Bedrock 문장·학습 모델은 나중에 바꿔 끼움).
- 통합 기반: `feat/s2b-station-graph`(S1a `cd4f2b3` 포함) 위에 `feat/s1b-rent`·`feat/s3-scores`를 병합했다. S1b·S3 브랜치의 그 뒤 로컬 커밋(아직 push 전)은 병합하지 않았다.
- 범위 밖: 프런트 연동(S5b), 배포·스로틀·CORS(인프라), Bedrock 문장(S7b), 학습 모델(S7a).

## 2. 사용자 여정(계획에서 가져옴)

1. 대학생·직장인으로서 목적지·예산·최대 통근·중요도를 넣으면, 예산 안 거래가 충분하고 통근이 짧은 행정동을 이유와 함께 받고 싶다.
2. 조건에 맞는 동이 없으면 왜 없는지(예산·통근·둘 다) 알고 싶다.
3. 목적지 근처에 역이 없거나 걷는 편이 빠르면 결과가 지하철 값처럼 보이지 않기를 바란다.
4. 잘못 입력하면 어떤 칸이 틀렸는지 알고 싶다(입력값을 되돌려주지는 않는다).

## 3. 산출물

| 파일 | 내용 |
|---|---|
| `backend/sari/recommend.py` | 하드 필터, 후보 안 백분위, 가중합 순위, 빈 결과 사유, 템플릿 문장(순수 함수), 읽기 전용 연결(`statement_timeout` 5초), 월세 SQL |
| `backend/sari/api/schemas.py` | 요청(엄격 모드)·응답·오류 Pydantic 모델. 열거값은 도메인 Literal(`Fallback`, `EmptyReason`, `Mode`)을 그대로 쓴다 |
| `backend/sari/api/areas.py` | 라우트(얇게), `CommuteStore`(통근 그래프 지연 로드), 응답 조립 |
| `backend/sari/api/errors.py` | 오류 봉투, 예외 처리기, `CatchAllMiddleware`, 실패 로그(종류·SQLSTATE·파일:줄만) |
| `backend/sari/api/main.py` | `create_app()` 앱 팩토리, 상태 확인, Lambda 핸들러 |
| `backend/sari/api/openapi.py` | `uv run python -m sari.api.openapi` → `docs/api/openapi.json` |
| `docs/api/openapi.json` | 계약의 기준(6장) |
| `backend/tests/s4_fixtures.py`, `test_recommend.py`, `test_areas_api.py` | 실제 역 좌표 11개 합성 그래프, 행정동 12개, 정제 거래 약 950건, 테스트 |

## 4. 계산

1. **통근**: S2 `commute_minutes`가 동마다 분·환승·`mode`(`subway`·`walk_only`)와 목적지 단위 `dest_far_from_station`을 낸다. 그래프 JSON과 대표점 도보 JSON은 검증을 통과한 첫 요청이 읽는다. 지금 그래프 파일의 sha256과 지금 `adm_dong` 대표점을 `load_dong_walk`에 넘기고, 어긋나면 503이다. 목적지 좌표는 DB로 보내지 않는다.
2. **예산 안 비율**: 요청의 면적 구간·주거유형에 맞는 12개월 월세 계약(`rent_kind = wolse`, 기간은 `rent_stats` 기간, 양 끝 포함) 중 `보증금 ≤ 최대 보증금`이면서 `월세 ≤ 최대 월세`인 비율이다. 중앙값·표본 수·대체 수준(표본 30건 미만이면 구 → 서울)은 S1b가 미리 계산한 `rent_stats`에서 주거유형 비트마스크(`type_mask`, 15 = 전체)로 읽는다. 요청마다 세는 것은 같은 대체 수준 모집단의 예산 안 계약 수(커버링 부분 인덱스)뿐이고 분모는 `rent_stats.n`이다. 마스크 15·2·9와 세 구간에서 `rent_stats`와 값이 같음을 테스트로 묶었다.
3. **하드 필터**: 예산 안 비율 ≥ 0.2(`MIN_BUDGET_SHARE`)이고 통근 ≤ 최대 통근시간이다. 경계값은 통과한다.
4. **점수**: 후보 안 중간 순위 백분위 `100 × (bisect_left + bisect_right) / 2 / k`(k = 그 항목을 아는 후보 수)다. 동률은 같은 값이고 평균은 정확히 50이라, 모르는 점수에 넣는 50과 같은 눈금이다. 3차 리뷰 전에는 S3 `percentile`과 같은 "자기 이하 비율 × 100"(꼭대기 순위, 평균 50 + 50/k)이었다. 그때는 아는 동이 적으면 가장 나쁜 아는 동도 모르는 동(50)을 이겼다(아는 동 1개면 100). 바꾸면서 주거비·통근을 포함한 모든 백분위 값이 달라졌고, 단위 테스트 기댓값도 중간 순위 값으로 고쳤다(`1477386`). 예를 들어 후보 2개면 75·25이고, 1개면 50이다(전에는 100·50, 100).
   - 주거비 = (예산 안 비율 백분위 + 환산월세 중앙값이 낮을수록 높은 백분위) / 2. 전환율이 없으면 예산 안 비율만 쓴다.
   - 통근 = 통근시간이 짧을수록 높은 백분위.
   - 역 접근성 = `dong_score.transit_score`, 생활편의 = `dong_score.amenity_score`. 값이 없으면(행 없음·NULL) "모름"이다. 모르는 동은 아는 동끼리의 백분위에서 빠지고 `breakdown`의 그 항목이 null이다. 모든 후보가 모르면 모두 null이다(같은 값끼리의 백분위 100으로 부풀리지 않는다).
   - 총점 = Σ 중요도 × 백분위 / Σ 중요도(네 항목 전체 합, 동마다 다시 나누지 않는다). 모르는 항목의 백분위는 고정 중간값 `UNKNOWN_PERCENTILE = 50`으로 넣는다. 모든 후보가 모르는 항목은 모두 50이라 순위에 영향이 없다. 같은 점수는 행정동 코드 순이다. `meta.scores_missing`은 돌려준 동 중 모르는 점수가 하나라도 있는 동의 수이고, 그런 동의 이유 문장에는 "교통(·생활편의) 점수 자료가 없어 총점에서 중간값(50)으로 계산했습니다."가 붙는다.
   - 1차 수정(`549a0a4`)은 아는 항목만으로 동마다 다시 나눴다. 그러면 교통을 모르는 동이 교통 중요도 99에서 1위, 100에서 꼴찌가 되어(santa 2차) 고정 대치로 바꿨다(`d2bce15`). 분모가 모든 동에 같으므로 속성 7이 동마다 모름이 섞여도 다시 성립한다.
   - `dong_score` 행이 없는 동의 `amenity`는 `{}`가 아니라 6개 카테고리 모두 null이다.
5. **환산월세** = 월세 중앙값 + 보증금 중앙값 × 전환율 / 1200(만원)이다(전환율로 환산한 중앙값, 계약별 환산값의 중앙값이 아니다). 전환율은 `conversion_rate`의 최신 월(서울)이고 면적 구간을 R-ONE 규모 구간에 가장 가깝게 맞춘다(≤33→≤30, 33~60→30~60, >60→>60). 월세 기간 끝보다 3개월 넘게 오래되면 `stale: true`다.
6. **이유 문장**: 계산된 수치(중앙값, 예산 안 비율, 가까운 역·도보 분, 통근 분·환승 수)와 대체 수준·D4 표시만 넣는다. 통계 기간은 "최근 12개월"이 아니라 실제 기간(`meta.rent_period`, 예: 2025-09~2026-08)을 쓴다. 구·서울로 대체된 동은 시세와 예산 안 비율 모두 "구 전체"·"서울 전체" 값이라고 문장에 밝힌다. 지하철 경로면 "지하철로 N분(환승 t회)", 도보가 이기면 "걸어서 N분"이다. `reason.source = "template"`, `rent.source = "median"`(D5).
7. **데이터 없음**: `rent_stats`가 비면 빈 결과(`NO_AREA_IN_BUDGET`)로 속이지 않고 503 `RENT_DATA_UNAVAILABLE`이다.

## 5. 오류 봉투

모든 오류가 `{success: false, data: null, error: {code, message, fields}, meta: null}`이다. FastAPI 기본 `{"detail": …}`는 나오지 않는다. 봉투는 계약 모델(`ErrorEnvelope`)로 만든다.

| 상황 | 상태 | `error.code` |
|---|---|---|
| 입력 검증 실패, 깨진 JSON(`fields: ["body"]`) | 422 | `VALIDATION_ERROR` (`fields` 최대 20개) |
| 없는 경로(끝 슬래시 포함, 리다이렉트 없음)·메서드 | 404·405(`Allow` 유지) | `NOT_FOUND`·`METHOD_NOT_ALLOWED` |
| DB 접속·쿼리 실패(5초 시간 초과 포함) | 503 + `Retry-After` | `DB_UNAVAILABLE` |
| 통근 그래프 파일 없음·형식 오류·다른 빌드·대표점 이동 | 503 + `Retry-After` | `COMMUTE_DATA_UNAVAILABLE` |
| 월세 통계 미적재 | 503 + `Retry-After` | `RENT_DATA_UNAVAILABLE` |
| 그 밖의 예외(라우트 밖 포함) | 500 | `INTERNAL_ERROR` |

메시지는 고정 문구다. 입력값, Pydantic 메시지, 예외 메시지는 응답과 로그 어디에도 넣지 않는다. 처리기가 없는 예외는 `CatchAllMiddleware`가 Starlette보다 먼저 잡는다. 그래서 Starlette가 다시 던진 예외를 Mangum이 트레이스백과 함께 로그에 남기는 일이 없다. 실패 로그에는 예외 종류, SQLSTATE, 파일:줄만 남기고, 성공 로그에는 `latency_ms`와 `results`만 남긴다(데이터 규칙 1). `sari` 로거는 INFO다(Lambda 루트 로거는 WARNING).

**DB 연결을 FastAPI 의존성으로 두지 않은 이유**: FastAPI는 본문 검증 오류를 내기 전에 의존성부터 푼다. 그래서 DB 의존성이면 잘못된 요청마다 DB에 접속하고, DB가 내려가 있으면 422 대신 503을 낸다. 의존성(`get_commute_store`)은 아무것도 읽지 않는 저장소만 넘기고, 연결은 검증 뒤 `_recommend`에서 연다. `test_invalid_input_never_opens_a_db_connection`이 이를 지킨다.

## 6. 계약(contract-first)

| 항목 | 내용 |
|---|---|
| 기준 산출물 | `docs/api/openapi.json`. 코드(Pydantic 모델)에서 만들고 스냅샷 테스트가 둘이 같은지 본다 |
| 제공자 | 추천·API 역할(S4) |
| 소비자 | 프런트(S5a 목업 → S5b 연동, 프런트·인프라 역할), 이후 S6b·S7b |
| 변경 절차 | 계약 변경은 이 파일의 diff로 소비자와 검토한 뒤 병합한다(plan 8장 "병렬 작업 충돌") |
| 제공자 검증 | 테스트의 모든 응답(성공·빈 결과·422·404·405·500·503)을 계약 모델로 왕복 검증한다(`_contract`). 문서에 없는 필드가 섞이면 실패한다 |
| 남은 일 | S5b에서 `openapi.json`으로 소비자 타입을 생성하고, 손으로 쓴 `frontend/src/api/types.ts`와 목업 픽스처를 계약에 맞춘다(이 단계는 `frontend/`를 건드리지 않았다) |

### 프런트 목업(S5a)과 다른 점 — API가 기준

| 항목 | 목업 `types.ts` | API |
|---|---|---|
| 면적 구간 | `le33` / `33_60` / `gt60` | `le33` / `33to60` / `gt60` (`rent_contract.area_band`와 같다) |
| 역이 먼 동 표시 | 화면에서 `walk_min > 15` | `nearest_station.far_from_station`(가장 가까운 역 직선 `MAX_WALK_KM` 초과, 지금 1km. 문장·스키마 설명도 이 값으로 만든다). 문장에도 "버스 이용 시 달라질 수 있습니다" |
| `commute` | `minutes`, `transfers` | `mode`(`subway` \| `walk_only`), `legs`(walk·ride·transfer, 정수 분 합 = `minutes`, walk의 역 이름은 해당 없으면 null) 추가 |
| `rent` | 5개 필드 | `median_converted_rent`(전환율 없으면 null), `source: "median"` 추가 |
| `reason.source` | `template` \| `llm` | 이 경로는 항상 `template`(Bedrock 문장은 `/v1/explanations`, S7b) |
| `meta` | `rent_period`, `sources{rent, conversion_rate{as_of, stale}}`, `candidates`, `empty_reason` | `commute{mode, dest_far_from_station, walk_only, unreachable}`, `scores_missing`, `sources.conversion_rate.rate_pct`, `sources.scores` 추가. `breakdown.station`·`breakdown.amenity`와 `amenity`의 카테고리 개수는 모르면 null이다. 성공 응답의 `rent_period`·`sources.rent`는 null이 아니다 |
| `error` | `code: string`, `fields?` | `code`는 8개 열거값, `fields`는 항상 배열 |
| 상태 코드 | 목업은 200만 | 422·404·405·500·503(`Retry-After`) |
| 요청 | 모든 필드 | `mode`(기본 `subway`), `housing_types`(기본 4종), `limit`(기본 10)은 생략 가능. 금액·중요도는 정수(엄격 모드) |

## 7. 작업별 RED → GREEN 기록

| 커밋 | 단계 | 실행한 명령 | 결과 |
|---|---|---|---|
| `1c2a9ca` | 최초 구현(RED → GREEN을 한 커밋에 묶음) | `uv run pytest -q tests/test_recommend.py tests/test_areas_api.py` | RED: 수집 오류 2건(`sari.recommend`·`sari.api.schemas` 없음). GREEN: 전체 271 통과 |
| `d91e4fe` | 리팩터(동작 보존) | `uv run pytest -q` | 271 통과, `openapi.json` 바이트 동일 |
| `331e27a` | S2b(+S1a) 병합 | `uv run pytest -q` | 새 통근 API 때문에 S4 테스트 37개 실패, 상류 테스트는 모두 통과 |
| `1ebb713` | RED | `uv run pytest -q tests/test_recommend.py tests/test_areas_api.py` | `test_areas_api.py` 수집 오류(`CommuteStore` 없음), `test_recommend.py` 2 실패(수단별 문장) / 22 통과 |
| `e57b677` | GREEN | `uv run pytest -q --cov=sari --cov-fail-under=80` | 326 통과, 커버리지 95.38% |
| `5e2ced2` | RED(자체 리뷰에서 찾음) | `uv run pytest -q tests/test_areas_api.py -k empty_db` | 빈 `adm_dong`에서 콜드 스타트하면 `assert 500 == 503` |
| `cdc08a0` | GREEN | `uv run pytest -q --cov=sari --cov-fail-under=80` | 327 통과, 커버리지 95.43% |
| `2519bcd` | RED(`commute.legs`, 계약 변경) | `uv run pytest -q tests/test_areas_api.py` | 수집 오류(`split_minutes`·`LineId` 없음) |
| `1377606` | GREEN | `uv run pytest -q --cov=sari --cov-fail-under=80`, `uv run pyright sari` | 379 통과, 커버리지 96.05%, pyright 0 |
| `bcbc03c` | 벤치(기준선) | `uv run python -m sari.api.bench --rows 1000000 --repeats 50` | 전체 경로 p50 358ms / p95 1016ms, 월세 SQL(접속 포함) p50 430ms / p95 840ms → p95 800ms 초과 |
| `3e32c00` | RED(본문 크기, security-reviewer MEDIUM) | `uv run pytest -q tests/test_areas_api.py` | 수집 오류(`MAX_BODY_BYTES` 없음) |
| `a977ffe` | GREEN | 전체 테스트, `uvx --from cfn-lint cfn-lint infra/template.yaml` | 384 통과(1 건너뜀), 커버리지 95.82%, cfn-lint 통과 |
| `242bcf5` | S1b 병합(사전 계산 부분집합 시세) | `uv run pytest -q tests/test_areas_api.py` | `rent_stats.housing_type` 제거로 S4 대조 테스트 3개 실패 |
| `8f3b033` | RED(사전 계산 중앙값 읽기) | 같음 | 4 실패(페르소나 3개 환산월세, 표 값 변조 테스트) / 91 통과 |
| `cea6be9` | GREEN | 전체 테스트(`--cov-fail-under=80`), `SARI_BENCH=1 uv run pytest tests/test_api_bench.py`, `uv run python -m sari.api.bench --rows 1000000` | 396 통과(1 건너뜀), 커버리지 95.97%, pyright 0. 로컬 합성 100만 건 전체 경로 p50 202ms / p95 473ms(이전 p95 1016ms). 배포본 p95는 재지 않았다 |
| `df6bc51` | RED(santa 리뷰) | `uv run pytest -q tests/test_recommend.py tests/test_amenity.py tests/test_areas_api.py` | 9 실패 / 152 통과: 카테고리 개수 null이면 `assert 500 == 200`, 모르는 점수가 null이 아님, `scores_missing` 없음, 문장 범위·기간, 편의시설 1000 → 501 → 251 `DID NOT RAISE LoadHeldError` |
| `549a0a4` | GREEN | 같음 + `tests/test_scores.py` | 위 9개 통과. 속성 테스트 입력은 모름을 항목 전체에만 넣도록 좁혔다(2차에서 되돌림) |
| `c3038d9` | RED(santa 2차) | `uv run pytest -q tests/test_recommend.py`, `… tests/test_areas_api.py -k six_categories` | `test_recommend.py` 수집 오류(`UNKNOWN_PERCENTILE` 없음), 행 없는 동 `assert {} == {…6개 null}` |
| `d2bce15` | GREEN | `uv run pytest -q tests/test_recommend.py tests/test_areas_api.py` | 131 통과. 속성 테스트는 동마다 None을 뽑는 입력 3000회 × 4항목 |
| `f407b2c` | RED(santa 3차) | `uv run pytest -q tests/test_recommend.py` | 5 실패 / 31 통과: 중간 순위 값, 아는 동 1개(최하)가 모름보다 높음, 교통 중요도 100에서 동점(코드 순으로만 맞던 순서), 2개 동 기댓값, `MAX_WALK_KM` 1.5면 "1.5km" |
| `1477386` | GREEN | `uv run pytest -q tests/test_recommend.py tests/test_areas_api.py` | 135 통과. 속성 테스트(동마다 None, 3000회 × 4) 그대로 통과. 꼭대기 순위 기댓값 3개(주거비만, 모름 50, 모두 모름)를 중간 순위 값으로 고쳤다. `openapi.json`은 바이트가 같다(1km 그대로) |

최초 구현은 테스트와 구현을 한 커밋에 넣었다(체크포인트 분리 누락). 그 뒤 주기부터 RED 커밋과 GREEN 커밋을 나눴다.

## 8. 보장 목록

| # | 보장 | 테스트 | 종류 | 결과 |
|---|---|---|---|---|
| 1 | 코드에서 만든 OpenAPI가 커밋된 계약과 같다 | `test_committed_openapi_matches_code` | 계약 | PASS |
| 2 | 오류 코드는 열거값, `fields` 필수, 성공 응답의 기간·출처는 null이 아니다 | `test_contract_spells_out_error_codes_and_non_null_fields` | 계약 | PASS |
| 3 | 모든 응답이 계약 모델과 필드·값까지 같다 | `_post`·`_contract`(모든 API 테스트) | 계약 | PASS |
| 4 | P1~P3 결과가 하드 필터를 100% 만족하고 빠진 후보가 없다. 대체 수준·표본 수·비율·중앙값·환산월세가 SQL과 독립적으로 센 값과 같다 | `test_persona_results_all_satisfy_hard_filters` | 통합 | PASS |
| 5 | 표본 30건은 동 값, 29건은 구 값 | `test_min_sample_boundary_keeps_30_at_dong_and_moves_29_to_gu` | 통합 | PASS |
| 6 | 주거유형 전체일 때 S1b `rent_stats`와 같은 값 | `test_all_types_match_s1b_rent_stats` | 통합 | PASS |
| 7 | 중요도를 올리면 그 항목 상위 5개 평균이 낮아지지 않는다(4항목) | `test_property_…`(무작위 3000회 × 4, 동마다 모름 섞임. 모름은 총점에 쓴 50으로 센다), `test_raising_a_weight_…`(3 페르소나 × 4) | 속성 | PASS |
| 8 | 조건에 맞는 동이 없으면 200, 빈 목록, 사유 코드. 목적지 근처 역 없음도 meta에 드러난다 | `test_empty_result_is_200_with_reason_code` | 통합 | PASS |
| 9 | 목적지 1km 안에 역이 없으면 모든 결과가 `walk_only`이고 meta와 문장이 그렇게 말한다 | `test_destination_without_nearby_station_is_visible` | 통합 | PASS |
| 10 | 월세 통계가 없으면 503 `RENT_DATA_UNAVAILABLE` | `test_missing_rent_data_is_503_not_an_empty_budget_result` | 통합 | PASS |
| 11 | 잘못된 입력 22가지와 깨진 본문 4가지가 모두 봉투 422이고 500은 0건이다 | `test_invalid_input_returns_enveloped_422`, `test_malformed_body_…` | 통합 | PASS |
| 12 | 잘못된 입력은 DB에 접속하지 않는다 | `test_invalid_input_never_opens_a_db_connection` | 통합 | PASS |
| 13 | 통근 파일이 없거나, 다른 빌드이거나, 대표점이 옮겨졌거나, 형식이 틀리거나, `adm_dong`이 비었으면 503 | `test_missing_commute_files_return_503` 외 4개 | 통합 | PASS |
| 14 | `sari_api`(읽기 전용) 사용자로 콜드 스타트와 응답이 된다. 요청 연결은 쓰기를 막고 5초 시간 제한이 있다 | `test_api_cold_starts_and_answers_as_read_only_user`, `test_request_connection_is_read_only`, `…statement_timeout` | 통합 | PASS |
| 15 | 로그에 목적지·예외 메시지·트레이스백이 없다(라우트 밖 예외, Mangum 경로 포함) | `test_logs_never_contain_destination`, `test_error_outside_the_route_…`, `test_db_error_logs_only_the_sqlstate` | 보안 | PASS |
| 16 | 템플릿 문장은 계산된 수치만 쓰고 수단에 맞게 말한다 | `test_reason_text_…` 3개 | 단위 | PASS |
| 17 | 돌려준 동마다 `commute.legs`가 있고 정수 분의 합 = `commute.minutes`, ride 노선은 프런트 id, 환승 leg 수 = `transfers`, 도보만이면 walk 하나 | `_check_legs`(페르소나·도보 목적지), `test_split_minutes_…` | 통합·단위 | PASS |
| 19 | 4KB를 넘는 본문은 파싱 전에 413 봉투로 1초 안에 끊고(TestClient·Lambda 핸들러), 한도와 같은 본문은 정상 검증을 받는다 | `test_oversized_body_…` 2개, `test_body_at_the_cap_is_still_parsed` | 보안 | PASS |
| 18 | 계약의 노선 열거값 = S2b `FRONTEND_LINE_IDS`. 프런트 id가 아닌 노선이 든 그래프는 콜드 스타트에서 503 | `test_line_id_enum_…`, `test_graph_with_a_non_frontend_line_id_is_rejected` | 계약·통합 | PASS |
| 20 | 카테고리 개수가 null(모름)이어도 200이고 null로 돌려준다(행이 없으면 6개 모두 null). 모르는 점수는 아는 동의 백분위에서 빠지고 총점에는 50으로 들어간다. 모든 후보가 모르면 100이 아니라 null이다. 모르는 동이 중요도 99·100에서 같은 자리다(코드 순 동점 정렬 없이 점수로). 아는 동 1~3개 중 가장 나쁜 동은 모르는 동보다 높지 않다. `meta.scores_missing` = 모르는 점수가 있는 동의 수 | `test_unknown_scores_and_counts_are_null_not_500_or_100`, `test_scores_missing_…`, `test_unknown_scores_are_left_out_…`, `test_factor_unknown_for_every_candidate_…`, `test_unknown_station_does_not_jump_…`, `test_worst_known_dong_never_scores_above_an_unknown_dong`, `test_percentile_ranks_are_mid_ranks_with_mean_50`, `test_dong_without_score_row_…`, `test_reason_text_says_when_a_score_was_imputed` | 통합·단위 | PASS |
| 21 | 대체된 동의 문장은 시세·예산 안 비율의 범위(구·서울 전체)와 실제 통계 기간을 밝힌다 | `test_reason_text_marks_fallback_…`, `test_reason_text_names_seoul_scope_…`, `test_reason_text_uses_only_computed_numbers` | 단위 | PASS |
| 22 | 편의시설 적재가 1000 → 501 → 251로 조금씩 줄면 최고 값(1000) 기준으로 보류한다 | `test_creeping_drop_is_held_against_the_high_water_count` | 통합 | PASS |

E2E(Playwright)는 해당 없다. 화면이 없는 API이고, 사용자 흐름 E2E는 S5b에서 프런트와 함께 한다.

## 9. 커버리지와 남은 일

- `uv run pytest --cov=sari --cov-fail-under=80`(`1477386`, 통합 픽스처 커밋 `9591161` 포함, 로컬 PostGIS): 455 통과·1 건너뜀(100만 건 벤치, `SARI_BENCH=1`), 전체 96.10%(2818줄 중 110줄 미커버). `recommend.py` 100%, `api/schemas.py` 100%, `api/areas.py` 98%. `api/openapi.py`의 미커버 2줄은 파일 쓰기 진입점이다.
- 로컬 벤치 `uv run python -m sari.api.bench`(행정동 427개, 계약 100만 건, Mangum 경로, 웜 50회)
  - 요청마다 백분위를 다시 셀 때: 전체 경로 p50 358ms / p95 1016ms, 월세 SQL(접속 포함) p95 840ms.
  - S1b 사전 계산 `rent_stats`(주거유형 부분집합 `type_mask`)에서 중앙값을 읽고 예산 안 계약 수만 셀 때: 전체 경로 p50 202ms / p95 473ms, 월세 SQL p95 196ms. 로컬 합성 벤치마크 값이다(로컬 PostGIS, 합성 100만 건). 배포본 p95는 아직 재지 않았다. 100만 건 예산 테스트는 `SARI_BENCH=1`일 때만 돈다. 배포본 기준(웜 p95 ≤ 800ms, 콜드 ≤ 5초)은 사람이 잰다.
- 인프라: 추천 POST는 따로 2 rps(버스트 4)로 묶고, 그 밖의 경로는 기본 10 rps다. 등록하지 않은 경로는 API Gateway가 봉투 없는 404로 답한다.
- 실데이터에서 할 일: 페르소나 결과(동 목록과 순위)의 상식 점검, 서울 1년치 계약에서 예산 비율 SQL 지연 측정(느리면 인덱스 → 2차원 히스토그램), S3 실점수 통합 뒤 수락 기준 재측정.
- 배포에서 할 일: 통근 그래프 파일을 Lambda가 읽는 방법(S3 `derived/`), API Gateway 라우트별 스로틀·CORS.
- `uv run pyright sari`: S4 파일은 오류 0이다. S1b `rent.py:268`·S3 `amenity.py:242`의 `fetchone()[0]` 2건은 각 브랜치에서 고친다.
