# S4 지역 추천 API — TDD 기록

근거: [개발 계획](../plan.md) 5장 S4, 부록 A·B, 결정 D4(A: 지하철+도보만)·D5(A: 가중합 + 템플릿 문장이 기본 경로). 통합 기반은 S2b(그래프) 위에 S1b(월세)·S3(점수)를 병합한 브랜치다.

## 산출물

| 파일 | 내용 |
|---|---|
| `backend/sari/api/schemas.py` | 요청·응답 Pydantic 모델. 요청은 엄격 모드(모르는 필드, 문자열 숫자, NaN, bool 거부) |
| `backend/sari/recommend.py` | 하드 필터, 후보 안 백분위, 가중합 순위, 빈 결과 사유, 템플릿 문장(순수 함수)과 읽기 전용 DB 조회 |
| `backend/sari/api/main.py` | `POST /v1/recommendations/areas`, 오류 봉투 처리기, 통근 그래프 콜드 스타트 로드 |
| `backend/sari/api/openapi.py` | `uv run python -m sari.api.openapi` → `docs/api/openapi.json` |
| `docs/api/openapi.json` | 계약의 기준. 스냅샷 테스트가 코드와 비교한다 |
| `backend/tests/s4_fixtures.py`, `test_recommend.py`, `test_areas_api.py` | 실제 역 좌표 11개 합성 그래프, 행정동 12개, 정제 거래 약 950건 픽스처와 테스트 |

## 계산

1. **통근**: S2 `commute_minutes`(메모리 그래프 + `dong_station_walk`). 그래프 JSON과 대표점 도보 JSON은 첫 요청 때 한 번 읽는다(`SARI_COMMUTE_GRAPH`, `SARI_DONG_WALK`, 기본값은 `data/derived/`). 두 파일의 `graph_sha256`이 다르면 503이다. 목적지 좌표는 DB로 보내지 않는다.
2. **예산 안 비율**: 요청의 면적 구간·주거유형에 맞는 12개월 월세 계약(`rent_kind = wolse`, 기간은 `rent_stats`의 기간) 중 `보증금 ≤ 최대 보증금`이면서 `월세 ≤ 최대 월세`인 비율. S1b와 같은 대체 규칙(표본 30건 미만이면 구 → 서울)을 쓰고, 중앙값(월세·보증금·환산월세)도 같은 수준에서 낸다. 여러 동에 걸친 법정동의 거래는 각 동에 모두 들어간다(S1b와 같다).
3. **하드 필터**: 예산 안 비율 ≥ 0.2(`MIN_BUDGET_SHARE`)이고 통근 ≤ 최대 통근시간. 경계값은 통과한다.
4. **점수**: 후보 안 백분위(자기 이하인 후보 비율 × 100, S3 `percentile`과 같은 정의).
   - 주거비 = (예산 안 비율 백분위 + 환산월세 중앙값이 낮을수록 높은 백분위) / 2. 전환율이 없으면 예산 안 비율만 쓴다.
   - 통근 = 통근시간이 짧을수록 높은 백분위.
   - 역 접근성 = `dong_score.transit_score`, 생활편의 = `dong_score.amenity_score`. 행이 없으면 0으로 보고 가장 낮게 둔다.
   - 총점 = 중요도를 합 1로 정규화한 가중합. 같은 점수는 행정동 코드 순이다.
5. **환산월세** = 월세 + 보증금 × 전환율 / 1200(만원). 전환율은 `conversion_rate`의 최신 월(서울)이고 면적 구간을 R-ONE 규모 구간에 가장 가깝게 맞춘다(≤33→≤30, 33~60→30~60, >60→>60). 월세 통계 기간 끝보다 3개월 넘게 오래되면 `stale: true`다.
6. **이유 문장**: 계산된 수치(중앙값, 예산 안 비율, 가까운 역·도보 분, 통근 분·환승 수)와 대체 수준·D4 표시만 넣는다. `reason.source = "template"`, `rent.source = "median"`(D5). S7a·S7b가 붙으면 값이 늘어난다.

## 오류 봉투

모든 오류가 `{success: false, data: null, error: {code, message, fields}, meta: null}`이다. FastAPI 기본 `{"detail": …}`는 나오지 않는다.

| 상황 | 상태 | `error.code` |
|---|---|---|
| 입력 검증 실패, 깨진 JSON | 422 | `VALIDATION_ERROR` (`fields`에 `budget.max_rent` 같은 경로) |
| 없는 경로·메서드 | 404·405 | `NOT_FOUND`·`METHOD_NOT_ALLOWED` |
| DB 접속·쿼리 실패 | 503 | `DB_UNAVAILABLE` |
| 통근 그래프 파일 없음·짝이 안 맞음 | 503 | `COMMUTE_DATA_UNAVAILABLE` |
| 그 밖의 예외 | 500 | `INTERNAL_ERROR` |

메시지는 고정 문구이고 입력값·Pydantic 메시지·예외 메시지를 돌려주지 않는다. 로그에는 예외 종류 이름과, 성공 시 `latency_ms`·`results`만 남긴다(목적지 좌표 없음, 데이터 규칙 1).

## 테스트 (먼저 쓰고 실패를 확인한 뒤 구현)

| 수락 기준 | 테스트 |
|---|---|
| 계약 스냅샷 | `test_committed_openapi_matches_code` |
| 페르소나 P1~P3 하드 필터 100% | `test_persona_results_all_satisfy_hard_filters`: 예산 안 비율·표본 수·대체 수준을 계약 목록에서 SQL과 독립적으로 다시 세고, 통근은 S2 계산으로 확인한다. 걸러진 동이 정말 조건을 못 맞추는지(후보 수 일치)도 본다 |
| 속성: 중요도를 올리면 그 항목 상위 5개 평균이 낮아지지 않는다 | 순수 함수 무작위 300회 × 4항목(`test_property_…`), API 3 페르소나 × 4항목 |
| 빈 결과 200 + 사유 코드 | 세 코드 각각, 빈 DB |
| 잘못된 입력 20가지 → 봉투 422, 500 0건 | 22가지 + 깨진 본문 4가지 |
| 읽기 전용 | `sari_api`(sari_read) 사용자로 200, 요청 연결에서 DELETE가 `ReadOnlySqlTransaction` |
| 로그에 목적지 없음 | 성공·422·500 경로의 모든 로그 레코드를 caplog로 검사 |

결과: 전체 271개 통과. 새 모듈 커버리지 `recommend.py` 98%, `api/main.py` 98%, `api/schemas.py` 100%. 합성 DB 로컬 마이크로벤치(TestClient, 50회) p50 약 36ms, p95 약 58ms(배포본 기준 아님).

## 프런트 목업(S5a)과 다른 점 — API가 기준

| 항목 | 목업 `types.ts` | API |
|---|---|---|
| 면적 구간 | `le33` / `33_60` / `gt60` | `le33` / `33to60` / `gt60` (`rent_contract.area_band`와 같다) |
| 역이 먼 동 표시 | 화면에서 `walk_min > 15` | `nearest_station.far_from_station`(가장 가까운 역 직선 1km 초과, S2 `MAX_WALK_KM`). 문장에도 "버스 이용 시 달라질 수 있습니다" |
| `rent` | 5개 필드 | `median_converted_rent`, `source: "median"` 추가 |
| `reason.source` | `template` \| `llm` | 이 경로는 항상 `template`(Bedrock 문장은 `/v1/explanations`, S7b) |
| `meta.sources` | `rent`, `conversion_rate{as_of, stale}` | `conversion_rate.rate_pct`, `scores` 추가. 값이 없으면 `null` |
| `meta.rent_period` | 문자열 | 월세 통계가 없으면 `null` |
| `error.fields` | 선택 | 항상 배열(빈 배열 가능) |
| 요청 | 모든 필드 | `mode`(기본 `subway`), `housing_types`(기본 4종), `limit`(기본 10) 생략 가능. 금액·중요도는 정수 |

## 가정과 남은 일

- 통근 그래프 파일은 로컬 경로에서 읽는다. 배포 때 S3 `derived/`에서 받는 방법은 인프라 단계에서 정한다.
- 요청마다 DB에 새로 연결한다(Lambda 동시 1요청). 콜드·웜 지연은 배포본에서 사람이 잰다(p95 ≤ 800ms, 콜드 ≤ 5초).
- 예산 비율 SQL은 매 요청 계약을 훑는다. 실데이터(약 12개월 서울 월세 계약)에서 느리면 인덱스 → 2차원 히스토그램 순으로 바꾼다.
- 실데이터에서 페르소나 결과(동 목록과 순위의 상식 점검)와 S3 점수 통합 뒤 수락 기준을 다시 잰다.
- 라우트별 스로틀·CORS는 API Gateway 설정(인프라) 몫이다.
