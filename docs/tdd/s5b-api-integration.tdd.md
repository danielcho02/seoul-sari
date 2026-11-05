# S5b 프런트 API 통합 — TDD 근거

브랜치 `feat/s5b-api-integration`(기준 `main` 01149e5). 근거: [개발 계획](../plan.md) 5장 S5b·부록 A·B, [S4 TDD](s4-area-api.tdd.md) 6장 "남은 일", [S5a TDD](s5a-frontend-mock.tdd.md), [화면 방향](../design/s5a-direction.md)(유지). 이슈 #16은 닫지 않는다(배포본 확인·사용자 테스트가 남음).

## 무엇을 바꿨나

| 범위 | 내용 |
|---|---|
| 계약 타입 | `docs/api/openapi.json` → `npm run gen:api` → `src/api/openapi.snapshot.json`(사본)·`src/api/schema.gen.ts`(openapi-typescript 7.13.0, devDependency). `types.ts`는 생성 타입에 이름만 붙인다. 화면이 순회하는 `LINE_IDS`·`ERROR_CODES`는 생성된 유니언과 같은지 컴파일 때 확인한다(`any`도 막음). 생성 타입은 번들에 없다(빌드 산출물에서 `openapi` 문자열 0건) |
| 실제 클라이언트 | `src/api/httpClient.ts` `createHttpClient`. 응답 받기·본문 읽기에서 난 예외만 `network`·`timeout`이고, 봉투 해석 중 예외는 `server`/`BAD_RESPONSE`다. `POST /v1/recommendations/areas`, `REQUEST_TIMEOUT_MS = 16_000`(API Lambda 제한 15초보다 조금 길게), AbortController로 호출자 취소와 시간 제한을 묶고 본문 읽기까지 제한한다. 후보 수(`countCandidates`)는 `limit: 1`로 부른다(`meta.candidates`는 limit와 무관, `areas.py:233`) |
| 결과 타입 | `AreaResult = {ok:true, areas, meta} \| {ok:false, error: ApiError}`. `ApiError.kind`: `validation`(422, 필드 경로) · `server`(그 밖의 HTTP 오류·봉투가 아닌 응답·429) · `timeout` · `network`. 응답 본문·예외 메시지는 화면에 옮기지 않는다. 목업도 같은 `fromEnvelope`를 지난다 |
| 클라이언트 선택 | `src/api/config.ts`. `VITE_API_MODE=live` → 실제, `mock` → 목업, 비어 있으면 `VITE_API_BASE_URL`이 있을 때만 실제. 그 밖의 값(오타)은 `vite.config.ts`가 개발 서버·빌드 시작 때 멈춘다(`src/api/mode.ts`). 아무것도 없으면 목업이라 README 목업 실행법이 그대로 돌고, `docs/deploy.md`처럼 API 주소만 주고 빌드해도 목업이 배포되지 않는다 |
| dev 프록시 | `vite.config.ts`: `/health`에 더해 `/v1`도 8000으로 |
| 화면 | 오류 줄 = 짧은 이름(조건 확인·서버 오류(코드)·응답 지연·연결 실패) + 문장 + 칸 이름, "다시 시도". 422가 폼 칸을 가리키면 "조건 고치기"(조건 시트)와 그 칸의 `aria-invalid`·설명 문장. 빈 결과 사유는 S5a 문구 그대로(`EMPTY_TEXT`) |
| 접근성 | 상태 줄 `role=status aria-live=polite`, 오류 문장만 `role=alert`(버튼은 옆). 결과 화면에 들어오면·다시 시도하면 결과 제목, 오류가 오면 오류 문장으로 초점. 시트는 잘못된 칸에 초점을 주며 열리고, 연 버튼이 사라졌으면 결과 제목으로 돌려준다 |
| 배치 | `.field { align-content: start }` — 같은 줄 두 칸 중 하나에 오류 문장이 붙어도 다른 칸의 입력 상자가 밀리지 않는다(360px 조건 시트에서 보증금 칸이 내려가던 문제. 클라이언트 검사 오류에도 같은 문제가 있었다) |

## 단계별 커밋

| 단계 | 커밋 | 확인한 것(실행한 명령과 결과) |
|---|---|---|
| RED 1 | `aeb17ab` test(frontend): add failing S5b API integration tests | `npx vitest run`: 테스트 파일 5개 실패(App·config·httpClient는 모듈이 없어 수집 오류, `fieldErrorsFromApi` 3개, 훅 1개). `codegen.test.ts`는 생성 파일을 같은 커밋에 넣어 처음부터 통과 |
| GREEN 1 | `8830091` feat(frontend): S5b real API client on the S4 contract | 32개 파일, 358개 통과. lint·build·check:bundle 통과 |
| 리뷰 | react·typescript·a11y 리뷰(아래) | — |
| RED 2 | (작업 트리, 커밋 전 실행) | 리뷰 지적 테스트 8개 실패: 봉투 3개(meta 후보 수 없음·숫자 area·5xx의 성공 봉투), URL만 준 빌드, 초점 3개(오류 문장·가중치 슬라이더·사라진 연 버튼), 고칠 칸 없는 422의 "조건 고치기" |
| GREEN 2 | `524cfc3` fix(frontend): address S5b review findings and field-row alignment | 369개 통과. 서버 오류가 성공 뒤·다시 그린 뒤 사라지는 테스트 2개는 고친 뒤에 썼다(react 리뷰어가 옛 코드에서 실패하는 탐침으로 먼저 확인). 360px 정렬은 Playwright로 잼(아래) |
| RED 3 | (작업 트리, 커밋 전 실행) | PR #54 리뷰 1라운드 LOW 2건. `npx vitest run src/api`: 봉투 해석 중 예외가 `network`로 나와 1개 실패, `config.test.ts`는 `mode` 모듈이 없어 수집 오류 |
| GREEN 3 | 리뷰 1라운드 커밋 | 372개 통과. `VITE_API_MODE=lvie npm run build`가 "알 수 없는 값"으로 멈추고, `live`·빈 값은 빌드된다 |

## 수락 기준 ↔ 테스트

| # | 기준(plan S5b·요청) | 테스트 | 종류 | 결과 |
|---|---|---|---|---|
| 1 | 배포본에서 페르소나 3개의 결과가 실제 API로 표시된다 | — | 사람·배포 | **미검증(배포·사람 필요)** |
| 2 | API 장애(500·422·타임아웃)·네트워크 오류에서 오류 화면이 뜨고 앱이 멈추지 않으며 다시 시도가 동작한다 | `App.test.tsx` `live API client › shows an error screen for %s…`(500·503·422·timeout·network·HTML 502, 6개) — 오류 줄, `is-error`, 조건 시트 열고 닫기, 다시 시도 → 결과 표시, 같은 본문 재전송 | integration | PASS |
| 3 | 팀 밖 2명이 설명 없이 페르소나 과제를 2분 안에 끝낸다 | — | 사람 | **미검증(배포·사람 필요)** |
| 4 | 페르소나 3개 입력이 실제 클라이언트로 계약 요청 본문을 만든다 | `live API client › sends the %s request body…`(P1·P2·P3, 부록 B 값과 본문 전체 일치, POST) | integration | PASS |
| 5 | 정상 응답 렌더링(실제 데이터: 예시 배너 없음, 실거래 문구) | 같은 테스트 + `httpClient.test.ts › returns the areas and meta of a 200 envelope` | integration/unit | PASS |
| 6 | 빈 결과 사유 표시 | `live API client › names the empty-result reason from the API`, `httpClient.test.ts › returns an empty list…`, S5a `names the binding constraint…` | integration | PASS |
| 7 | 422는 해당 입력 필드에 표시 | `puts a 422 field error on the field it names…`(시트·입력 화면, 초점, 설명 연결), `focuses the weight slider…`, `keeps the field error on the open sheet…`, `clears a server field error once…`, `does not bring back a fixed field error…`, `form.test.ts › fieldErrorsFromApi` | integration/unit | PASS |
| 8 | 오류·로딩 상태 접근성 | `announces loading politely, moves focus to the results, then to the error message`, `returns focus to the results heading when the sheet closes…`, 다시 시도 뒤 제목 초점(#2 테스트) | integration | PASS |
| 9 | 결과 타입이 422·서버·타임아웃·네트워크를 가른다. 호출자 취소는 AbortError | `httpClient.test.ts`(32개: 4xx/5xx 봉투, 봉투 아닌 응답 7종, 429 문구, 시간 초과·본문 읽는 중 시간 초과·마감 뒤 응답·사용자 지정 시간, 취소·이미 취소·본문 읽는 중 취소, 타이머 정리, countCandidates) | unit | PASS |
| 10 | 계약 스냅숏 일치 | `codegen.test.ts`(계약 = 사본 바이트 동일, 사본 → 생성 타입 일치), `contract.test.ts`(목업 응답·요청이 사본 스키마에 맞음), `types.ts` 컴파일 단언 | contract | PASS |
| 11 | 기본값은 목업(README runbook 유지), live 선택, URL만 주면 live | `config.test.ts` | unit | PASS |
| 12 | 생성 도구는 devDependency, 런타임 의존성 추가 없음, 번들 비공개 값 없음 | `package.json`(dependencies 변화 없음), `npm run check:bundle` | script | PASS |
| 13 | 목적지가 URL·저장소·콘솔에 남지 않는다 | S5a `privacy.test.tsx`(새 파일 포함 전체 소스 검사) + 브라우저 확인(아래, URL `/` 그대로) | static/manual | PASS |

## 확인한 명령(2026-11-03, 로컬 Node 22 — CI는 Node 24)

- `npm ci` · `npm run lint`(경고 0) · `npm run coverage` → 32개 파일, 369개 통과. 구문 96.98%, 분기 90.89%, 함수 98.01%, 줄 98.33%(기준 80%). 새 파일: `config.ts`·`envelope.ts` 100%, `httpClient.ts` 구문·줄 100%·분기 92.3%, `ConditionForm.tsx` 100%, `Stage.tsx` 줄 100%.
- `npm run build` → JS 329.70kB, gzip 102.95kB(main 100.97kB, +2.0kB). `npm run check:bundle` 통과.
- 실제 요청 경로: 백엔드 `uv run uvicorn sari.api.main:app`(DB 없음) + `VITE_API_MODE=live npm run dev`. `curl localhost:5173/health` → 200 `{"status":"ok"}`. Chromium(Playwright)으로 P1 제출 → `POST http://localhost:5173/v1/recommendations/areas`, 본문은 부록 B P1과 같음 → 백엔드 500 `INTERNAL_ERROR` 봉투(`DATABASE_URL`이 없어 `env.py:12` RuntimeError) → "서버 오류(500) 잠시 후 다시 시도해 주세요." 표시, "다시 시도"가 같은 본문을 다시 보냄. 잘못된 좌표는 프록시를 거쳐 422 `["destination.lat","destination.lng"]`. `frontend/.env.local`에 `VITE_API_MODE=live`만 두어도(README 방법) 예시 배너가 사라지고 "API 정상".
- 360px 조건 시트(422 `budget.max_rent`): 고치기 전에는 보증금 입력이 월세 입력보다 아래로 밀려 있었다(사용자 보고). 고친 뒤 보증금·월세 입력 모두 top 351.6px·높이 48px, 초점은 월세 칸.

## 리뷰(ecc 스킬 대신 같은 관점의 리뷰 에이전트)

이 환경에는 `ecc:*` 스킬이 없어 react·typescript·a11y(오류·로딩 상태만) 관점의 리뷰 에이전트 셋을 돌렸다. CRITICAL은 없었다.

| 관점 | 지적 | 처리 |
|---|---|---|
| a11y HIGH | 오류가 오면 제목으로 초점을 옮겨 경고 읽기가 끊길 수 있다 | 오류 문장으로 초점, `role=alert`는 문장에만 |
| a11y HIGH / react MEDIUM | 가중치 422면 시트 초점이 닫기 버튼으로 간다 | 슬라이더에 `aria-invalid`·`aria-describedby`. 초기 초점 주인은 모드별로 하나(입력 화면=폼, 시트=useDialog) |
| a11y HIGH | "조건 고치기"로 연 시트를 닫을 때 그 버튼이 사라져 초점이 body로 | `Sheet returnFocus`(결과 제목) |
| a11y MEDIUM | 다시 시도·첫 검색에서 초점이 사라지고 첫 "계산 중…"이 읽히지 않을 수 있다 | 결과 화면 진입·다시 시도 때 결과 제목으로 초점 |
| a11y MEDIUM | 고칠 칸 없는 422에도 "조건 고치기", `body` 같은 날 이름 | 고칠 칸이 있을 때만 버튼, `limit`·`body`·`housing_types` 한국어 이름 |
| react MEDIUM | 서버 칸 오류가 성공 뒤에도 남는다(+ 입력 화면을 다시 그리면 고친 칸에 되돌아옴) | 서버 오류를 폼 상태에 복사하지 않고 App에서 "실패한 요청의 값과 지금 값이 같은 칸"만 내려 준다 |
| react LOW | App 테스트가 모든 요청에 50ms 제한 | 시간 초과 경우만 짧게 |
| ts HIGH | `docs/deploy.md`대로 `VITE_API_BASE_URL`만 주고 빌드하면 목업이 배포된다 | URL이 있고 모드가 비면 실제 API. `deploy.md`는 바꾸지 않았다 |
| ts MEDIUM/LOW | 봉투 검사가 느슨하다, 5xx의 성공 봉투를 받는다, `Same<_, any>`, 주석, CRLF, 도구 버전 | 화면이 읽는 칸 검사·2xx만 성공, `IsAny`, 주석 수정, `.gitattributes` LF, openapi-typescript 정확한 버전 고정 |
| 남김 | a11y LOW: 시트가 열릴 때 서버 칸 오류(`role=alert`)와 칸 설명이 두 번 읽힐 수 있다 / ts LOW: `scripts/api-types.d.mts`는 손으로 쓴 선언이라 `.mjs`와 어긋나도 잡히지 않는다 | S5a의 칸 오류 방식 그대로라 이 단계에서 바꾸지 않았다 / 함수 하나라 그대로 둔다 |

## 남은 일

- **배포 때 할 일**(이 PR은 배포·SAM을 바꾸지 않았다)
  - CORS: `infra/template.yaml` HttpApi `CorsConfiguration`은 `AllowOrigins` = 사이트(S3 웹사이트 URL 또는 CloudFront 도메인)(+ `DevOrigin`), `AllowMethods` GET·POST·OPTIONS, `AllowHeaders` `content-type`, `MaxAge` 600. 클라이언트는 `content-type: application/json`(사전 요청 발생)과 `credentials: 'omit'`을 보내므로 지금 설정으로 맞다. 배포본에서 브라우저 콘솔에 CORS 오류가 없는지 본다.
  - 빌드: `VITE_API_BASE_URL=<ApiUrl> npm run build`(deploy.md 그대로)면 실제 API를 쓴다. 명시하려면 `VITE_API_MODE=live`를 함께 준다. 화면 위 "예시 데이터"가 보이면 잘못 빌드한 것이다.
  - 스로틀: 추천 POST는 2 rps(버스트 4)다. 결과가 0~2곳이면 조건 넓히기 칩이 후보 수 요청을 최대 4개 더 보내 첫 요청과 합쳐 버스트를 넘을 수 있다. 넘은 칩은 429로 실패해 숨겨진다(앱은 멈추지 않음). 배포본에서 칩이 자주 빠지면 칩 요청을 차례로 보내거나 스로틀을 다시 정한다.
  - 시간 제한: 클라이언트 16초는 Lambda 15초 기준이다. Lambda 제한을 바꾸면 `REQUEST_TIMEOUT_MS`도 함께 본다. 콜드 스타트 초기화 시간은 Lambda 제한에 들지 않으므로 콜드 + 느린 쿼리는 클라이언트 시간 초과로 끝날 수 있다(오류 화면 + 다시 시도).
- 수락 기준 1·3: 배포본에서 페르소나 3개 실제 API 표시, 팀 밖 2명 2분 과제.
- 백엔드: DB 접속 정보가 없을 때 추천 API가 503이 아니라 500 `INTERNAL_ERROR`를 낸다(`sari/db/env.py` RuntimeError가 `psycopg.Error`가 아니라서). 이 PR 범위 밖(백엔드 동작 변경 금지)이라 기록만 한다.
- Playwright E2E는 넣지 않았다(의존성 추가 금지, S5a와 같음). 실제 화면 확인은 위 로컬 수동 점검이다.
- 실제 스크린 리더(NVDA·VoiceOver)로 오류 읽기 순서 확인은 사람이 한다.
