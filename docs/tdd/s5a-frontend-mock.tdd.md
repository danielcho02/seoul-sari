# S5a 프런트 화면(목업) — TDD 근거

브랜치 `feat/s5a-frontend-mock`(기준 `feat/s1a-spatial-base` bfaa207). 근거: [개발 계획](../plan.md) 5장 S5a, 부록 A·B, D4=A.

## 단계별 커밋

| 단계 | 커밋 | 확인한 것 |
|---|---|---|
| RED 1 | `7c2d39a` test: add failing S5a frontend tests | 테스트 파일 11개가 모두 모듈이 없어 실패(구현 전) |
| GREEN 1 | `dcfaf2a` feat: S5a frontend screens on mock API | 82개 통과, 커버리지 구문 98.9%·분기 92.1% |
| RED 2 | `2918bc2` test: cover review findings | 리뷰(react-reviewer) 지적을 테스트로 옮김. 7개 실패 |
| GREEN 2 | `8e8083d` fix: address S5a review findings | 89개 통과, 커버리지 구문 98.7%·분기 92.2%·함수 100%·줄 100% |

## 보장 표

| 수락 기준·요구 | 보장하는 테스트 | 파일 |
|---|---|---|
| 페르소나 P1~P3 결과 화면 렌더(중앙값·표본 수·대체 수준·통근·환승·역·항목별 점수·이유) | `renders P1 …`, `renders P2 …`, `renders P3 …` | `src/App.test.tsx` |
| 목업이 하드 필터를 지키고 실제 2026-07-01 행정동 코드·이름을 쓴다 | `returns ranked areas for P1/P2/P3 …` | `src/api/mockClient.test.ts` |
| 빈 결과 사유 3종(NO_AREA_IN_BUDGET·COMMUTE·BOTH)과 한국어 설명 | `returns an empty list with …`, `explains an empty result (…)` | `mockClient.test.ts`, `App.test.tsx` |
| 오류 봉투(VALIDATION_ERROR, fields) 표시와 다시 시도, 네트워크 실패에도 멈추지 않음 | `shows the envelope error …`, `shows a network failure …` | `App.test.tsx` |
| 로딩 상태, 중복 제출 막기, 이전 요청 취소 | `shows loading …`, `aborts the previous request …`, `ignores the result of an aborted request` | `App.test.tsx`, `src/hooks/useRecommendation.test.ts` |
| 폼 검증과 접근 가능한 오류(aria-invalid·aria-describedby·첫 오류로 초점) | `shows accessible errors …`, `clears an error …`, `validateForm` 묶음 | `src/components/ConditionForm.test.tsx`, `src/lib/form.test.ts` |
| 중요도 4개를 합 100으로 정규화해 표시 | `normalizes the four importance sliders …`, `normalizeWeights` 묶음 | `ConditionForm.test.tsx`, `src/lib/weights.test.ts` |
| 교통수단: 지하철 고정, 버스 "준비 중" 비활성(D4=A) | `fixes the mode to subway …` | `ConditionForm.test.tsx` |
| 역에서 1km 넘게 먼 동에 "버스 이용 시 달라질 수 있음" | `flags the gu fallback and the far-from-station note in P1` | `App.test.tsx` |
| 키보드만으로 조건 입력 → 결과 → 상세 | `reaches results and the detail panel with the keyboard only`, `submits the P2 request from keyboard input alone` | `App.test.tsx`, `ConditionForm.test.tsx` |
| 고정 문구·데이터 출처·GeoJSON attribution 표시 | `shows the brand, the fixed notices, data sources …`(attribution을 GeoJSON 파일 값과 비교) | `App.test.tsx` |
| 카카오 키가 없으면 SDK를 부르지 않고 대체 화면·주요 역 선택 | `shows an accessible fallback …`, `uses the preset select and never loads the SDK` | `src/components/AreaMap.test.tsx`, `src/components/DestinationField.test.tsx` |
| 키가 있으면 장소 검색·지도 폴리곤 점수 색·클릭 선택(가짜 SDK) | `DestinationField with a Kakao JS key` 묶음, `colors result dongs …`, `selects a dong …` | `DestinationField.test.tsx`, `AreaMap.test.tsx` |
| SDK 실패·멈춤 시 목록·주요 역으로 계속 쓸 수 있음 | `falls back to the preset stations …`, `gives up after a timeout …`, `keeps the list usable when the map fails to load` | `DestinationField.test.tsx`, `src/lib/kakao.test.ts`, `AreaMap.test.tsx` |
| **목적지 좌표·주소가 저장소·URL·쿠키·콘솔에 남지 않음(데이터 규칙 1)** | `never writes storage, history or the console …`, `keeps a searched address out of … (Kakao path)` | `src/privacy.test.tsx` |
| **소스에 console·storage·history·location·dangerouslySetInnerHTML 없음** | `keeps storage, history, console and raw HTML APIs out of the app source` | `src/privacy.test.tsx` |
| **번들에 REST 키 없음** | `npm run check:bundle`(빌드 뒤 dist에서 `KAKAO_REST`·`REST_API_KEY` 문자열과 .env·환경변수의 비공개 값 검색, CI에 추가) | `frontend/scripts/check-bundle.mjs` |
| 커버리지 80% 이상 | `vite.config.ts`의 `coverage.thresholds`(구문·분기·함수·줄 80) | `npm run coverage` |

## 테스트로 보장하지 못한 것

- 실제 카카오 SDK·지도 동작(키 필요). 가짜 SDK로 호출 순서와 결과 처리만 확인했다.
- 배포본 Lighthouse 모바일 접근성 90 이상(사람이 확인).
- 화면 배치: 360px·1440px, 밝은·어두운 테마를 브라우저에서 한 번 봤다(가로 넘침 없음, 누르는 곳 44px 이상). 시각 회귀 테스트는 없다.
