# S6b 건물·단지 추천 화면 — TDD 기록

브랜치 `feat/s6b-buildings-screen`(기준 `main` e4dfaa9). 이 PR로 이슈 #18(S6b)을 닫는다. API 절반은 PR #53([S6b API TDD](s6b-buildings-api.tdd.md))에서 병합됐다.

## 1. 근거와 범위

- 계획: [개발 계획](../plan.md) 1장 진행 규칙, 5장 S6b(목표·산출물·수락 기준·위험), 6장 D1(좌표는 OA-15818 아파트만 저장, 나머지는 브라우저 지오코딩으로 표시만)·D2(아파트·오피스텔·연립다세대), 부록 A(`POST /v1/recommendations/buildings` 계약).
- [S6b API TDD](s6b-buildings-api.tdd.md) 4장 9(지도 핀)·10장 남은 일(화면이 할 일), [S5b TDD](s5b-api-integration.tdd.md)(목업/실제 클라이언트 분리, 봉투, 오류 줄, 스로틀 메모), [PRD](../PRD.md) 5.3(건물 항목)·5.5(근거, 추정값 구분).
- 범위: 프런트만. 동 상세의 건물 후보 목록, 지도 핀(저장 좌표 + 브라우저 지오코딩), 선호 건축연도 입력, 목업 건물 데이터, 계약 검사.
- 범위 밖: 백엔드·SQL·마이그레이션·인프라, S7b(Bedrock), #56·#57(KPI), #58·#59, 새 npm 의존성, 서버·빌드 때 지오코딩.

## 2. 사용자 여정

1. 지역 추천에서 동을 열면, 그 동 안에서 조건(예산·통근·면적·건축연도)에 맞는 건물·단지를 적합도 순으로 본다.
2. 건물마다 최근 실거래 수준, 예상 월세·보증금과 그 출처(학습 모델·기준선·최근 중앙값), 전용면적, 건축연도, 역까지 거리, 통근시간, 주변 편의시설, 적합도, 이유 문장을 본다.
3. 통근·역·편의시설이 건물 위치가 아니라 동 대표점 값이면 "동 기준"이라는 글로 안다.
4. 표본이 적으면 표본 수와 동 시세를 나란히 보고, 후보가 5개 미만이면 왜 적은지와 어느 단계에서 줄었는지 본다.
5. 지도에서 건물 핀을 누르면 목록의 그 행이, 목록에서 고르면 그 핀이 강조된다. 키보드는 목록으로 같은 일을 한다.
6. 조건 시트에서 건축연도 하한만 바꾸면 지역은 그대로 두고 건물 후보만 다시 받는다.

## 3. 산출물

| 파일 | 내용 |
|---|---|
| `frontend/src/api/types.ts` | 건물 계약 별칭(생성 타입 `schema.gen.ts`에 이름만 붙임), `FUNNEL_STEPS`·`SHORTAGE_REASONS`·`EXPECTED_SOURCES`(계약 유니언과 컴파일 단언), `BuildingResult`, `AreaClient.recommendBuildings` |
| `frontend/src/api/envelope.ts` | 두 엔드포인트가 같이 쓰는 봉투 읽기(`readEnvelope`), 건물 성공 봉투 모양 검사(`fromBuildingEnvelope`) |
| `frontend/src/api/httpClient.ts` | 같은 POST(시간 제한·취소·429)로 `POST /v1/recommendations/buildings` |
| `frontend/src/api/mockBuildings.ts`, `mockClient.ts` | 동 목업마다 템플릿 7개로 건물 생성, 하드 필터 퍼널·부족 사유, S4 검증 재사용 + 대상 동·건축연도 422 |
| `frontend/src/lib/form.ts`, `components/ConditionForm.tsx` | `minBuildYear`(선택, 1900~올해), `parseBuildYear`, `toBuildingRequest`(값이 있을 때만 `min_build_year`), 422 `min_build_year` → 칸 |
| `frontend/src/hooks/useBuildings.ts` | 동 상세가 처음 열릴 때 결과 동 전체를 한 요청으로, 같은 내용이면 다시 안 부름, 바뀌면 취소, 다시 시도 |
| `frontend/src/hooks/useBuildingPins.ts` | 저장 좌표 → 핀, 없으면 지번 주소를 카카오 Geocoder로 하나씩(메모리에만), 실패·키 없음 → 핀 없이 목록에만 |
| `frontend/src/components/BuildingList.tsx`, `BuildingList.css`, `lib/buildings.ts`, `lib/apiErrors.ts` | 목록·상태·문구와 모양(건물 핀 모양 포함, 이미 큰 `app.css`에 넣지 않았다). 오류 문구 표는 Stage와 같이 쓴다 |
| `frontend/src/components/SeoulMap.tsx`, `AreaMap.tsx`, `hooks/useBuildingOverlays.ts`, `lib/kakao.ts` | SVG 지도의 건물 핀 버튼, 카카오 지도의 DOM 버튼 오버레이(바뀐 핀만 갈아 끼움·동의 핀에 맞춤·고른 핀으로 이동), `Geocoder`·`CustomOverlay`·`LatLngBounds` 타입 |
| `frontend/src/lib/seoul.ts` | 서울 경계 상자(목업 검증과 핀 좌표 검사가 같이 쓴다) |
| `frontend/src/App.tsx`, `components/Stage.tsx`, `components/DetailPanel.tsx` | 연결: 결과를 낸 지역 요청 + 건축연도 + 결과 동 → 건물 요청, 고른 건물은 지도·목록이 함께 쓴다 |

계약(`docs/api/openapi.json`)·생성 파일은 바꾸지 않았다(`npm run gen:api` 뒤 차이 없음).

## 4. 요청 설계(스로틀)

- 건물 API 스로틀은 2 rps·버스트 4이고 지역 추천과 같은 값이다. 사용자 동작 하나에 요청 하나를 보낸다.
- 동 상세를 처음 열 때 결과 동 전체(순위 순, 최대 10개)를 `adm_cd10s`에 묶어 한 번 부른다. 다른 동을 열거나 상세를 닫았다 열어도 같은 요청이라 다시 부르지 않는다(`useBuildings`는 요청 내용을 열쇠로 쓴다).
- 결과가 오자마자 미리 부르지 않는다: 결과가 0~2곳이면 조건 넓히기 칩이 후보 수 요청을 최대 4개 보내 이미 버스트에 가깝다. 상세 열기는 그 뒤의 사용자 동작이다.
- 건축연도만 바꾸면 지역 요청은 다시 보내지 않고 건물 요청만 바뀐다(300ms 뒤, 입력 중 연도는 검사를 통과할 때만).

## 5. 수락 기준 ↔ 테스트

| # | 기준(plan S6b·요청) | 테스트 | 종류 | 결과 |
|---|---|---|---|---|
| 1 | 동 상세에 건물 후보: 이름·주소, 최근 실거래, 예상 월세·보증금(출처 표시), 전용면적, 건축연도, 역 거리, 통근, 편의시설, 적합도, 이유 문장 | `BuildingList.test.tsx` › `shows every PRD 5.3 field for a building`, `labels each expected-rent source in words`; `App.test.tsx` › `opens the detail … building slot`(자리표시 대신 목록) | component/integration | PASS |
| 2 | `basis = dong`이면 통근·역·편의시설에 "동 기준"(글로) | `BuildingList.test.tsx` › `marks dong-basis commute, station and amenities as "동 기준" in text, and building-basis ones not` | component | PASS |
| 3 | `small_sample`이면 표본 수와 동 시세를 나란히 | `BuildingList.test.tsx` › `puts the sample count next to the dong rent when the sample is small` | component | PASS |
| 4 | 후보 5개 미만이면 `shortage_reason`과 퍼널에서 모자라진 단계 | `BuildingList.test.tsx` › `says why a dong has fewer than 5 candidates and where the funnel dropped below`, `shows the empty case with its reason when no building is left` | component | PASS |
| 5 | 지도 핀: `location`이면 그 자리, 없으면 브라우저 Geocoder, 실패·SDK 없음이면 핀 없이 목록에. 핀 ↔ 행 선택 연동, 키보드는 목록 | `useBuildingPins.test.ts`(10개), `buildingsFlow.test.tsx` › `pins stored coordinates with accessible names and syncs the selection with the list both ways`, `keeps address-only buildings in the list and says they have no pin`, `geocodes address-only buildings, pins them as named buttons and drops the ones that fail` | unit/integration | PASS |
| 6 | 데이터 규칙 1: 지오코더 결과는 메모리에만(저장소·URL·history·로그·요청 본문 없음) | `privacy.test.tsx` › `keeps geocoder results in memory for pins only: never in storage, the URL, logs or any request (data rule 1)` + 정적 소스 검사(`keeps storage, console, URL and raw HTML APIs out of the app source`) | integration/static | PASS |
| 7 | 선호 건축연도: 조건 폼에, 클라이언트 검사, 값이 있을 때만 전송, 422 `fields` → 칸 | `form.test.ts` › `minBuildYear`(10개), `ConditionForm.test.tsx` › 건축연도 3개, `buildingsFlow.test.tsx` › `asks for buildings again with min_build_year when only the build year changes…`, `puts a building 422 on min_build_year back on the field…`, `sends one request …`(`min_build_year` 없음) | unit/component/integration | PASS |
| 8 | 목업: basis 건물·동, small_sample, 부족, `expected.source` 셋, 좌표 없는 건물 | `mockBuildings.test.ts`(16개), `contract.test.ts` › `mock building responses against the S6b openapi snapshot`(요청·200·422 계약 일치, nullable 칸마다 null 한 번 이상) | unit/contract | PASS |
| 9 | 로딩·빈 결과·오류(봉투 + 다시 시도)·429, 동작 하나에 요청 하나 | `useBuildings.test.ts`(7개), `httpClient.test.ts` › `createHttpClient — buildings`(24개), `BuildingList.test.tsx` › loading·error·429·422 이름, `buildingsFlow.test.tsx` › `sends one request for every result dong when a detail opens, and none when switching dongs`, `shows a building error in the panel and retries the same request` | unit/integration | PASS |
| 10 | 접근성: 진짜 목록 + 제목, 핀 이름, "동 기준"이 색만이 아님, 움직임 줄이기 | `BuildingList.test.tsx` › `is a real list of headed items, one per candidate`, `selects a building from its row button…`(aria-pressed), `scrolls the chosen row into view (reduced motion %s → %s)`(smooth/auto), 2번 행, `buildingsFlow.test.tsx` 핀 이름(`^\d+위 `), `useBuildingOverlays.test.ts`(7개) › `pans to the chosen pin, or jumps there with reduced motion`·`names each pin…` | component/integration/unit | PASS |
| S6b-1 | 페르소나 3개 × 상위 3개 동(9곳) 중 7곳 이상에서 예산 안 후보 5개 이상, 모자란 곳은 이유 표시 | 이유 표시는 4번. 9곳 측정은 실데이터 필요 | — | **미검증(실데이터)** |
| S6b-2 | 모든 후보가 하드 필터를 만족 | 서버: PR #53. 목업: `mockBuildings.test.ts` › `keeps only candidates inside every filter for %s`(3개) | unit | PASS(목업) |
| S6b-3 | 좌표 없는 건물은 동 대표점 값 + 화면에 "동 기준" | 2번 | component | PASS |
| S6b-4 | 목록 상한을 넘는 입력 등 잘못된 입력 → 봉투 422 | 서버: PR #53. 화면: 422 필드 이름·칸 연결(7·9번) | — | PASS(화면 쪽) |
| S6b-5 | 따뜻한 상태 API p95 ≤ 1초 | 서버 벤치는 PR #53 | — | **미검증(배포본)** |

## 6. RED → GREEN 기록

모든 RED는 구현 전에 돌려 실패를 확인했다(로컬 Windows, Node 24.21.0). 커밋은 RED·GREEN을 따로 남겼다. 표의 테스트 수는 그 시점 전체 실행 기준이다.

| 단계 | 커밋 | 확인한 것(실행한 명령과 결과) |
|---|---|---|
| RED A | `af36ef3` test: 건물 클라이언트·목업·계약 | `npx vitest run src/api` → 3개 파일 수집 실패(`toBuildingRequest is not a function`), 기존 104개 통과 |
| GREEN A | `43c6a59` feat: 클라이언트와 목업 | `npx vitest run` → 33개 파일 412개 통과. 첫 실행에서 `gt60` 테스트 1개 실패: 건물이 원래 3개인 동은 그 앞 단계(`FEW_BUILDINGS`)에서 이미 모자라므로 기대값을 고쳤다(구현이 아니라 테스트가 틀렸다) |
| RED B | `3082182` test: 선호 건축연도 | `npx vitest run src/lib/form.test.ts src/components/ConditionForm.test.tsx` → 11개 실패(`minBuildYear`·`parseBuildYear` 없음, 칸 없음, 1800이 그대로 제출됨) |
| GREEN B | `cce1e14` feat: 선호 건축연도 | 33개 파일 425개 통과 |
| RED C | `185a64d` test: 건물 목록·요청 묶음 | 훅·목록 모듈 없음 2개 파일, 통합 5개 실패(`건물 후보 목록` 없음, 자리표시 "준비 중" 남음) |
| GREEN C | `39b5bc3` feat: 동 상세 건물 후보 목록 | 36개 파일 447개 통과 + 1개 실패(아래 "Windows 타이밍") |
| RED D | `7a93269` test: 지도 핀·지오코딩·규칙 1 | 훅 모듈 없음, 통합 4개 실패(`건물 핀` 목록 없음, Geocoder 호출 0회, 지오코딩 핀 없음) |
| GREEN D | `97e5800` feat: 지도 핀과 브라우저 지오코딩 | 37개 파일 457개 통과 + 1개 실패(같은 테스트). 첫 실행에서 정적 소스 검사가 `AreaMap.tsx`를 잡았다: 주석의 "innerHTML" 글자. 주석을 고쳤다 |
| 모양 | `53d9992` style: 목록·핀 | 브라우저 확인(아래) |
| RED R1 | `a98f714` test: 리뷰 지적(TS·보안) | 14개 실패(안쪽 칸이 빠진 건물 응답 10가지를 받아들임, 응답에 없는 동이 빈 화면, Geocoder `ERROR`를 세션 내내 기억, 응답 없는 지오코더에서 멈춤, 서울 밖 저장 좌표에 핀). privacy 보강 3개(정적 검사 이름 추가·`fetch` 허용 파일·건물 본문에 장소 이름 없음)는 지금 코드로 통과하는 회귀 방지 검사다 |
| GREEN R1 | `400d59c` fix: 리뷰 반영(TS·보안) | 37개 파일 473개 통과(이 실행에서는 타이밍 테스트도 통과). 응답 없는 지오코더 테스트는 처음에 가짜 타이머가 SDK 불러오기보다 먼저 흘러 실패해서, 테스트에서 마이크로태스크를 먼저 비우게 고쳤다 |
| RED R2 | `b8385f8` test: 리뷰 지적(React) | 4개 실패(다른 동을 열고 돌아와도 고른 건물이 남음, 지오코딩 핀이 올 때마다 오버레이를 다시 만듦(6개 대신 8개)·`clickable` 없음·지도 맞춤 없음, 동을 바꾸는 사이 끝난 지오코딩을 버림, 대기 상태에 "찾는 중") |
| GREEN R2 | `08837b4` fix: 리뷰 반영(React) | 37개 파일 475개 통과 + 타이밍 테스트 1개 실패 |
| 증명 보강 | `5a07006` test: 움직임 줄이기·오버레이 수명 | santa 리뷰 C 지적(요구 10의 움직임 줄이기에 테스트 없음). 지금 코드로 통과하는 테스트라서, 두 분기(`prefersReducedMotion()`)를 지운 변형을 돌려 2개가 실패함을 확인하고 되돌렸다 |
| santa 1라운드 반영 | `26b3221` fix: 함수 크기·CSS 분리·동 모양 검사·지도 맞춤 | 새 봉투 테스트 3개(모르는 부족 사유·표본 수 없는 동 시세·후보 수 없음)는 고치기 전 `envelope.ts`로 돌려 실패를 확인했다. 지도 맞춤 테스트는 잇달아 오는 핀에 `setBounds`가 한 번만. 38개 파일 485개 통과 + 타이밍 테스트 1개 실패 |
| RED santa 2 | `c467143` test: santa 2라운드 제안 | 4개 실패(건물을 고른 뒤 지도 맞춤이 그 핀을 덮고 다른 핀이 올 때마다 다시 이동, 역·통근·편의시설 `basis`가 계약 밖이어도 받음). privacy 테스트는 지오코딩 뒤 건축연도를 바꿔 건물 요청을 한 번 더 보내도록 늘렸다(지금 코드로 통과하는 회귀 방지 검사) |
| GREEN santa 2 | `c0c73c7` fix: 고른 핀 시야·basis 검사 | 38개 파일 490개 모두 통과(이 실행에서는 타이밍 테스트도 통과). lint·tsc 통과 |
| RED santa 3 | `6a1bd72` test: santa 3라운드 지적 | 1개 실패(고른 건물의 지오코딩 핀이 나중에 오면 지도가 그 핀으로 가지 않음). 목록 테스트에 주소·통근 분 값 단언을 더했다(주소를 지운 변형에서 실패 확인 뒤 되돌림). privacy 테스트는 지역 추천 요청 본문도 본다 |
| GREEN santa 3 | `d5665b1` refactor: 이동을 `usePanToChosen`으로 | `useBuildingOverlays`가 다시 50줄 이하(52 → 42). 38개 파일 491개 통과, `eslint --rule max-lines-per-function:50`으로 이 브랜치가 더한 파일에 50줄 넘는 함수 없음 |

**Windows 타이밍**: `App.test.tsx` › `announces loading politely, moves focus to the results, then to the error message`는 이 PC에서 첫 단언(`계산 중…`, 756행)에서 실패한다. 이 변경을 뺀(stash) 코드로 단독 실행해도 같은 줄에서 실패했다. 50ms 시간 초과가 단언보다 먼저 지나가는 타이밍 문제이고, CI(Linux)에서 판정한다.

## 7. 리뷰

TypeScript·React·보안 리뷰 에이전트 셋을 따로 돌렸다(각자 코드와 규칙만 받고 내 결론은 받지 않았다). 셋 다 CRITICAL·HIGH는 없었다. 그 뒤 같은 채점표(R1 완성도·R2 테스트 증명·R3 규칙 1·R4 정확성·R5 제약·R6 문서 정확성)를 받은 독립 리뷰어 둘로 santa-method 확인을 했다(아래 표 끝).

| 리뷰 | 등급 | 내용 | 처리 |
|---|---|---|---|
| TS | MEDIUM 1 | 건물 성공 봉투를 바깥 모양만 보고 받아, 안쪽 칸이 빠지면 그리다 멈춘다(오류 경계 없음) | 고침: 화면이 읽는 칸을 모두 확인(`envelope.ts`), 테스트 10가지 |
| TS | MEDIUM 2 | 건물 422의 지역 칸은 결과를 낸 요청 값과 비교한다 | 남김: 건물 요청은 그 지역 요청으로 만들고 검증기도 같아, 지역 칸 422는 지역 요청이 먼저 받는다. 건축연도는 그 요청의 값과 비교한다 |
| TS·React | MEDIUM 3·7 | 응답에 이 동이 없으면 패널이 빈다 | 고침: 문장 + 다시 시도 |
| TS·React | MEDIUM 4·4 | 일시 오류(`ERROR`·SDK 실패)를 세션 내내 "핀 없음"으로 기억 | 고침: `ZERO_RESULT`만 기억, 나머지는 다음에 다시 묻는다 |
| TS | LOW | 응답 없는 지오코더에서 차례 묻기가 멈춤 / 실제 경로가 목업 모듈의 상자를 가져옴 | 고침: 5초 제한 / `lib/seoul.ts` |
| 보안 | MEDIUM 1 | privacy 테스트는 가짜 SDK라 실제 SDK의 저장·요청은 못 잡는다 | 남김: 배포본에서 확인할 일(9장, PR "배포본 미측정") |
| 보안 | MEDIUM 2 | 지오코딩 핀이 SVG 지도로 가는 길은 시험하지 않는다 | 남김: 키가 있으면 늘 카카오 지도라 지금은 그 길이 없다. 정적 검사가 모든 소스를 본다 |
| 보안 | LOW 1·2 | 정적 검사가 `XMLHttpRequest`·`WebSocket`·`postMessage` 등을 모른다, 건물 본문에 장소 이름 검사가 없다 | 고침: 이름 추가, `fetch` 허용 파일 고정, 건물 본문 검사 |
| 보안 | LOW 3 | 저장 좌표 형식·범위를 보지 않는다 | 고침: 숫자 쌍 확인(봉투), 서울 밖이면 핀 없음 |
| 보안 | LOW 4·5 | 서버 `error.message`를 그대로 보인다 / SDK에 SRI·CSP 없음 | 남김: 계약상 고정 문구이고 S4부터 같은 동작 / S0·배포 범위 |
| React | MEDIUM 1 | 지오코딩 핀이 하나씩 올 때마다 오버레이를 모두 다시 만들어 핀의 키보드 초점이 날아간다 | 고침: 바뀐 핀만 지우고 더함(`useBuildingOverlays`) |
| React | MEDIUM 2·3 | 카카오 지도가 핀을 담지 않는다(서울 전체 확대), `clickable` 없음 | 고침: `setBounds`, 고른 핀으로 `panTo`(움직임 줄이기면 `setCenter`), `clickable: true` |
| React | MEDIUM 5 | 동을 바꾸는 사이 끝난 지오코딩 결과를 버린다 | 고침: 먼저 기억하고 멈춘다 |
| React | MEDIUM 6 | 다른 동을 열거나 새 검색 뒤 돌아오면 예전 선택이 남는다 | 고침: `selected`가 바뀌면 렌더 중에 선택을 비운다 |
| React | LOW | 대기 상태에 "찾는 중", 고른 핀이 색으로만 구분 | 고침: 대기는 빈 문장, 고른 핀에 바깥 고리 |
| React | LOW | 지오코딩 결과가 세션 동안 메모리에 남는다 | 남김: 저장이 아니라 메모리이고(규칙 1과 맞다) 같은 주소를 다시 묻지 않으려는 것이다. 새로고침하면 사라진다 |
| santa 1라운드 B·C | FAIL | R5: 함수 50줄 넘음(`Facts` 67, `draft` 52, `useBuildingPins`·`useBuildingOverlays` 51), 이미 큰 `app.css`에 255줄 추가. R6: 문서 표가 오래됨(C는 커밋 전 문서를 봤다). C의 R2: 움직임 줄이기에 테스트 없음 | 고침: 함수 나눔(`RentFacts`·`PlaceFacts`·`recentOf`·`placePins`·`syncOverlays`·`paintDongs`), 스타일을 `BuildingList.css`로(app.css는 원래보다 짧아짐), 테스트 추가(`5a07006`), 문서 갱신. 이 브랜치 전부터 50줄을 넘던 컴포넌트 본문(`App`·`Stage`·`MapCanvas`·`ConditionForm`)은 그대로 뒀다 |
| santa 1라운드 B·C | 제안 | 모르는 `shortage_reason`이면 그리다 멈춘다, 지오코딩 핀이 올 때마다 지도가 다시 맞춰진다, 테스트의 'm'·'예상' 같은 느슨한 문자열 | 고침: 동의 부족 사유·시세·후보 수까지 봉투에서 확인, 지도 맞춤은 핀이 300ms 잠잠해진 뒤 한 번, 값까지 보는 단언 |
| santa 1라운드 C | 제안 | 동을 바꾸는 사이 묻던 주소를 다음 실행이 한 번 더 물을 수 있다 / SVG 지도에서 안전 영역 밖이라 안 보이는 핀은 "핀 없음"이 아니다 | 남김: 카카오 호출 한 번이 겹칠 뿐이다 / 지도를 옮기면 보이는 핀이라 "없음"이 아니다 |
| santa 1라운드 B | 제안 | `indexedDB.open` 실행 중 감시 | 남김: jsdom에 `indexedDB`가 없다. 정적 검사가 소스 전체에서 `indexedDB`를 막는다 |
| santa 2라운드 B·C | FAIL | R1~R5 통과, R6만 실패: 이 표의 `createHttpClient — buildings` 수가 18(실제 21) | 고침(지금은 basis 테스트 3개를 더해 24) |
| santa 2라운드 B·C | 제안 | 고른 핀으로 옮긴 뒤 지도 맞춤이 덮어씀·핀이 올 때마다 다시 이동 / 계약 밖 `basis`면 '동 기준'이 빠짐 / 지오코딩 뒤 건물 요청이 한 번 더 나가는 경우 | 고침: 고르면 맞춤 건너뜀·고른 건물이 바뀔 때만 이동, `basis` 계약 값만, privacy 테스트 확장 |
| santa 3라운드 B·C | FAIL | R5: 2라운드 반영으로 `useBuildingOverlays`가 52줄(B·C). C의 R2: 주소·통근 분을 값으로 보는 테스트가 없음 | 고침: 이동을 `usePanToChosen`으로 빼며 나중에 온 핀으로도 이동, 값 단언 추가. santa 최대 3라운드를 다 써서 4라운드는 돌리지 않았다 — 이 반영은 PR 리뷰어가 확인한다 |
| santa 3라운드 B·C | 제안 | 상세를 닫아도 카카오 지도가 마지막 동 핀에 맞춰진 채, 핀 하나면 최대 확대 / 카카오 지도 불러오기가 실패하면 저장 좌표 건물에 '핀 없음'이 없음(지도 전체 안내만) / 건축연도만 바꿔 고른 건물이 목록에서 빠져도 선택이 남음 / `adm_cd10s` 422에는 다시 시도뿐 | 남김: 배포본에서 실제 SDK로 모양을 보고 정한다(9장) / 지도 자리에 "지도를 불러오지 못했습니다"가 뜬다 / 목록·핀에 없는 건물이라 강조될 것이 없다 / 결과 동 코드가 서버에 없는 것이라 조건으로 고칠 수 없다(재검색 필요) |
| santa 2라운드 B·C | 제안 | 그 밖의 enum(유형·출처·대체 수준)이 계약 밖이면 'undefined' 글자, `BuildingsError`와 Stage `ErrorLine`이 비슷, 오류로 펼친 '더 보기'를 눌러도 닫히지 않음, `createHttpClient`가 61→66줄 | 남김: 멈추지 않고 글자만 틀린다(계약 검사가 목업을 막는다) / 오류 줄 자리가 달라(지도 가운데·목록 안) 따로 둔다 / 오류를 고치면 닫힌다 / `post`를 안으로 넣어 늘었다(원래 50줄 넘던 함수) |

## 8. 확인한 것과 못 한 것

- **최종(santa 3라운드 반영 뒤)**: `npm ci` · `npm run lint` · `npm run coverage` → 38개 파일 491개 모두 통과(이 실행에서는 타이밍 테스트도 통과), 구문 97.58%·분기 92.26%·함수 98.47%·줄 98.68% · `npm run build`(JS 352.55kB, gzip 109.91kB) · `npm run check:bundle` 통과 · `npm run gen:api` 뒤 차이 없음.
- 확인(2026-11-05, 로컬 Windows·Node 24.21.0, CI는 Linux·Node 24, 리뷰 반영 뒤 `08837b4`. santa 1라운드 반영 뒤에는 38개 파일 486개 중 485개 통과(타이밍 테스트 1개 실패), lint·tsc 통과, JS 352.29kB·gzip 109.83kB): `npm ci` · `npm run lint`(경고 0) · `npx tsc -b` · `npm run coverage`(위 타이밍 테스트 1개 실패. 그 테스트 하나만 뺀 `npx vitest run --coverage -t …`은 37개 파일 475개 통과·1개 제외, 구문 97.5%·분기 91.93%·함수 98.44%·줄 98.6%, 기준 80%) · `npm run build`(JS 351.92kB, gzip 109.61kB) · `npm run check:bundle` 통과 · `npm run gen:api` 뒤 `git status` 차이 없음.
- 브라우저(목업, Vite 개발 서버): P1으로 낙성대동 상세 → 건물 6곳, 연립다세대 "114-3"에 "지도 핀 없음"·표본 6건과 동 시세(월세 48만·보증금 700만)·"동 기준" 꼬리표 셋·예상 월세 "최근 중앙값". 375px에서 `scrollWidth = 375`(가로 넘침 없음). 스타일을 `BuildingList.css`로 옮긴 뒤 넓은 예산으로 다시 열어 SVG 지도에 건물 핀 2개, 핀을 누르면 그 행이 강조되고 꼬리표·행 모양이 그대로인지 확인했다.
- 미검증(배포본): 실제 카카오 키로 지오코딩 핀이 제자리에 찍히는지, 카카오 오버레이 모양·겹침, 실제 API로 건물 요청(CORS·스로틀 429 빈도), 따뜻한 상태 p95.
- 미검증(실데이터): S6b 수락 기준 1(9곳 중 7곳 이상 5개 이상).
- 미검증(사람): 스크린 리더로 목록·핀 읽기 순서, 움직임 줄이기 설정에서 스크롤.

## 9. 남은 일

- 배포 때: `KAKAO_JS_KEY`가 있는 빌드에서 지오코딩 핀 위치를 눈으로 확인한다(좌표는 확인만, 저장하지 않는다 — 규칙 1). 카카오 호출 한도를 넘으면 핀이 빠지고 목록만 남는다.
- 실데이터 적재 뒤 수락 기준 1(9곳)을 재고 PR #18 체크리스트에 적는다.
- 헤더의 "건물 추천 준비 중" 세그먼트는 그대로다(건물 후보는 동 상세 안에 있다). 별도 건물 추천 화면이 필요하면 계획에 먼저 적는다.
- 동 상세 안에서만 조건을 바꾸는 필터(PRD 5.3 "그 동 안에서 재검색")는 지금은 조건 시트의 건축연도·면적으로 한다. 패널 안 필터가 필요하면 따로 정한다.
