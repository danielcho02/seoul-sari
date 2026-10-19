# S5a 프런트 화면(목업) — TDD 근거

브랜치 `feat/s5a-frontend-mock`(기준 `feat/s1a-spatial-base` bfaa207). 근거: [개발 계획](../plan.md) 5장 S5a, 부록 A·B, D4=A. 화면 방향: [design/s5a-direction.md](../design/s5a-direction.md).

## 단계별 커밋

| 단계 | 커밋 | 확인한 것 |
|---|---|---|
| RED 1 | `7c2d39a` test: add failing S5a frontend tests | 테스트 파일 11개가 모두 모듈이 없어 실패(구현 전) |
| GREEN 1 | `dcfaf2a` feat: S5a frontend screens on mock API | 82개 통과 |
| RED 2 | `2918bc2` test: cover review findings | 리뷰 지적을 테스트로 옮김. 7개 실패 |
| GREEN 2 | `8e8083d` fix: address S5a review findings | 89개 통과 |
| 재설계 | `db804d4` feat: map-first S5a redesign | 사용자 반려("AI 티") 뒤 지도 중심으로 다시 만듦. `geo`·`rank`·`motion`·`mapFocus`·`SeoulMap`·`Media`는 테스트를 먼저 쓰고 구현했다. 화면 구조가 바뀐 App 테스트는 구현과 같은 커밋에서 다시 썼다(별도 RED 커밋 없음). 127개 통과, 커버리지 구문 95.9%·분기 88.2%·함수 96.0%·줄 97.4% |
| RED 3 | `ebd5146` test: cover redesign review findings | 패널 전환 때 초점, 키보드 초점으로 확대 안 함, 서울 단계 Esc로 닫기, 핀 이름에 월세, 값이 같으면 트윈 생략. 10개 실패 |
| GREEN 3 | (이 표 다음 커밋) fix: address redesign review findings | 131개 통과, 커버리지 구문 95.1%·분기 87.1%·함수 96.0%·줄 96.7% |

## 보장 표

| 수락 기준·요구 | 보장하는 테스트 | 파일 |
|---|---|---|
| 페르소나 P1~P3 결과(순위·월세 중앙값·지도 핀·후보 수) | `renders P1 as a ranked rail …`, `renders P2 … and P3 limited to 10 of 12` | `src/App.test.tsx` |
| 상세: 중앙값·통근·역 도보·항목별 점수·표본 수·기간(근거는 접힘) | `opens the detail panel with four big numbers …` | `App.test.tsx` |
| 목업이 하드 필터를 지키고 실제 2026-07-01 행정동 코드를 쓴다 | `returns ranked areas for P1/P2/P3 …` | `src/api/mockClient.test.ts` |
| 빈 결과 사유 3종 한 줄 + 한 번 누르기 완화 | `explains an empty result (…) and relaxes it in one click` | `App.test.tsx` |
| 오류 봉투·네트워크 실패, 다시 시도 | `shows the envelope error …`, `shows a network failure …` | `App.test.tsx` |
| 로딩(회색 판·흐린 지도·중복 제출 막기), 이전 요청 취소 | `shows a skeleton rail …`, `aborts the previous request …` | `App.test.tsx`, `src/hooks/useRecommendation.test.ts` |
| 일부 데이터: 구 단위 대체, 역 1km 넘음 → 버스 안내 | `marks the gu fallback and the far-from-station note` | `App.test.tsx` |
| 폼 검증·접근 가능한 오류·중요도 합 100 | `ConditionForm` 묶음, `validateForm`, `normalizeWeights` | `src/components/ConditionForm.test.tsx`, `src/lib/form.test.ts`, `src/lib/weights.test.ts` |
| 지하철 고정, 버스 "준비 중"(D4=A) | `fixes the mode to subway …` | `ConditionForm.test.tsx` |
| SVG 지도 427개 경로, 상위 9개 핀, 핀·다각형 선택, hover, 확대·전체 보기 | `SeoulMap` 묶음 | `src/components/SeoulMap.test.tsx` |
| 위치 줄 단계별 확대(구=sgg 합집합, 동, 역), Esc → 서울 전체 | `zooms the map level by level …`, `focusBox` 묶음 | `App.test.tsx`, `src/lib/mapFocus.test.ts` |
| 동작 줄이기면 즉시, rAF 트윈·취소 | `motion` 묶음 | `src/lib/motion.test.ts` |
| 중요도 바꾸면 API 없이 즉시 재정렬, 정렬 3종 | `re-ranks instantly …`, `sorts the rail …`, `rerank`·`sortAreas` | `App.test.tsx`, `src/lib/rank.test.ts` |
| 모바일 필터 시트: 초점 가두기·Esc·초점 복귀, 요약 칩 | `opens the mobile filter sheet …`, `summarises the conditions …` | `App.test.tsx` |
| 키보드만으로 폼 → 결과 → 핀 → 상세 → 복귀 | `goes from the form to the results, a map pin, the detail and back` | `App.test.tsx` |
| 사진·영상 자리(파일 전 회색, 받은 뒤 AVIF/WebP/JPEG·크기 명시·lazy, 영상 muted·playsInline·화면 밖 정지) | `GuMedia`·`SeoulLoop` 묶음 | `src/components/Media.test.tsx` |
| 카카오 키가 없으면 SDK를 부르지 않음, 키가 있으면 장소 검색·카카오 지도(가짜 SDK) | `DestinationField`·`AreaMap` 묶음, `kakao` 묶음 | 해당 `*.test.tsx`, `src/lib/kakao.test.ts` |
| **목적지 좌표·주소가 저장소·URL·쿠키·콘솔에 남지 않음(데이터 규칙 1)** | `never writes storage …`, `keeps a searched address out of … (Kakao path)` | `src/privacy.test.tsx` |
| **소스에 console·storage·history·location·dangerouslySetInnerHTML 없음** | `keeps storage, history, console and raw HTML APIs out of the app source` | `src/privacy.test.tsx` |
| **번들에 REST 키 없음** | `npm run check:bundle`(CI 포함) | `frontend/scripts/check-bundle.mjs` |
| 고정 문구·데이터 출처·GeoJSON attribution | `shows the wordmark, … footer notices, sources …` | `App.test.tsx` |
| 커버리지 80% 이상 | `vite.config.ts`의 `coverage.thresholds` | `npm run coverage` |

## 테스트로 보장하지 못한 것

- 실제 카카오 SDK·지도(키 필요). 사진·영상 파일(아직 받지 않음).
- 배포본 Lighthouse 모바일 접근성 90 이상, 스크린 리더 실사용.
- 배치·움직임: 1440×900, 390×844를 밝은·어두운 테마로 브라우저에서 확인했다. 시각 회귀 테스트는 없다. 좁은 화면에서는 핀이 일부 겹친다.
