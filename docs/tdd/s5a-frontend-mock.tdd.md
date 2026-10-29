# S5a 프런트 화면(목업) — TDD 근거

브랜치 `feat/s5a-frontend-mock`(기준 `feat/s1a-spatial-base` bfaa207, PR #31). 근거: [개발 계획](../plan.md) 5장 S5a·부록 A·B, D4=A, [화면 방향](../design/s5a-direction.md). 별도 `*.plan.md`는 없고, 사용 흐름은 코디네이터가 전한 요구(2026-10-19 협의 결론 포함)에서 뽑았다.

## 사용 흐름

1. 대학생으로서, 목적지·예산·통근·우선순위를 단계별로 넣고 싶다. 그래야 처음 써도 막히지 않는다.
2. 결과에서 후보 2~3곳을 지도와 순위로 비교하고, 조건을 바로 고쳐 다시 보고 싶다.
3. 한 동을 골라 숫자(월세·보증금·통근·역 도보)와 데이터 품질, 이유를 확인하고 싶다.
4. 결과가 없으면 무엇이 막는지 알고, 한 번 눌러 조건을 넓히고 싶다.
5. 목적지가 주소창·저장소·기록에 남지 않기를 바란다.

## 단계별 커밋

| 단계 | 커밋 | 확인한 것(실행한 명령과 결과) |
|---|---|---|
| RED 1 | `7c2d39a` test: add failing S5a frontend tests | `npx vitest run`: 테스트 파일 11개가 모두 모듈이 없어 실패 |
| GREEN 1 | `dcfaf2a` feat: S5a frontend screens on mock API | 82개 통과 |
| RED 2 / GREEN 2 | `2918bc2` / `8e8083d` | 리뷰 지적 7개 실패 → 89개 통과 |
| 지도 재설계 | `db804d4`, `d0836f9` | 사용자가 "AI 티" 디자인을 반려했다. geo·rank·motion·mapFocus·SeoulMap·Media는 테스트를 먼저 썼다. App 테스트는 구현과 같은 커밋에 넣었다(별도 RED 커밋 없음). 127개 통과 |
| RED 3 / GREEN 3 | `ebd5146` / `150c8c2` | 리뷰 지적 10개 실패 → 131개 통과 |
| 구 경계 | `6eb911c` | `projectGu`·`placeLabels`·SeoulMap 구 층 테스트가 실패하는 것을 먼저 확인했다. 135개 통과 |
| 화면 재구성 | `afcd2fe` | 협의 결론(입력 → 결과 → 상세 → 데이터 안내)에 따라 다시 짰다. presets·relax·Media·ConditionForm은 테스트를 먼저 썼고, App·privacy 테스트는 구현과 같은 커밋에 넣었다(별도 RED 커밋 없음). 145개 통과 |
| RED 4 | `d12dbb4` test(frontend): cover a11y and motion skill gaps | 스킬을 다시 읽고 찾은 빈틈. `npx vitest run …`: 8개 실패(aria-required, role=alert, 사진 aria-hidden, 동작 줄이기 실시간 반영, 스크롤 잠금, 퇴장 애니메이션) |
| GREEN 4 | `d3d7e7b` fix(frontend): close a11y and motion skill gaps | 같은 묶음 통과, 전체 153개 통과 |
| 그 밖 | `5c1133a` jsx-a11y-x, `347f25f` OFL 고지(테스트 먼저 실패 확인), `aa2518a` 화면 렌더 점검 수정 | 153개 통과 |
| 지하철·경로 | `6112336`, `0d0b09a`, `48b0c5e`, `dac4a3b` | 노선도·역·선택한 동의 경로·경로 도식·legs 계약. 도우미 두 명이 lines·RouteStrip, subway 그래프·fixtures를 테스트 먼저 썼다. SeoulMap 경로 테스트 7개는 실패를 먼저 확인했고, App·ResultRail·데이터 안내 테스트는 구현과 같은 커밋이다. 233개 통과 |
| 로고·탑승 분 | `2428e79` + 이 커밋 | 로고 테스트와 탑승 속도 테스트(정거장당 약 2분 + 대기)는 실패를 먼저 확인했다. react-reviewer HIGH 2건(역 key 중복, 다시 찾는 동안 목적지 핀이 새 입력을 따라감)과 확대 중 매 프레임 다시 그리기를 고쳤다. 269개 통과 |
| RED 5 / GREEN 5 | `5875591` / `ead6ced` | 렌더 리뷰 5건(실루엣 썸네일·둘째 줄·덮이는 가장자리 밖 핀·핀 겹침 점·회색 API 상태). 점을 덮는 알약 규칙은 옛 구현에서 실패하는 것을 확인했다. 162개 통과(전체 4회 연속) |

마지막 확인(2026-10-19): `npm run coverage` → 27개 파일, 269개 통과. 구문 96.63%, 분기 88.37%, 함수 97.6%, 줄 98.06%(기준 80%). 번들 JS gzip 100.24kB. 이어서 `npm run build`, `npm run lint`, `npm run check:bundle`도 모두 통과했다.

## 보장 표

| # | 보장 | 테스트 | 종류 | 결과 |
|---|---|---|---|---|
| 1 | 첫 화면은 조건 입력이고 지도는 없다. 모바일은 4단계이며, 다음은 지금 단계만 검사하고 이전으로 돌아갈 수 있다 | `ConditionForm.test.tsx: walks the four steps…`, `App.test.tsx: starts on the condition input…` | component | PASS |
| 2 | Enter로 어느 단계에서든 제출하고, 처음 막힌 단계로 이동해 초점을 준다 | `ConditionForm.test.tsx: submits from any step with Enter…` | component | PASS |
| 3 | 성향 칩이 중요도로 바뀐다(P1 가격, P2 통근, P3 균형). 직접 조절하면 칩이 풀리고 합 100으로 맞춘다 | `presets.test.ts`, `ConditionForm.test.tsx: maps priority presets…`, `…hand-tuning…` | unit/component | PASS |
| 4 | 필수 칸은 aria-required, 오류는 role=alert이고 aria-describedby로 이어진다 | `ConditionForm.test.tsx: marks required fields…` | component | PASS |
| 5 | 결과: P1~P3 순위·월세·요약 줄·핀 9개. 뒤로 가도 값이 남는다 | `App.test.tsx: renders P1…`, `renders P2 … then P3 after going back` | integration | PASS |
| 6 | 요약 줄 시트에서 고치면 다시 찾고, 중요도만 바꾸면 API 없이 다시 매긴다 | `App.test.tsx: re-runs the search…`, `re-ranks instantly…` | integration | PASS |
| 7 | 결과 없음: 막힌 조건 한 줄과 완화 제안(늘어나는 곳 수)을 보여 주고 누르면 적용한다. 1~2곳일 때도 제안한다 | `relax.test.ts`, `App.test.tsx: names the binding constraint…`, `offers 조건 바꾸기…`, `shows the same suggestions under a short list` | unit/integration | PASS |
| 8 | 상세: 구 사진과 출처, 큰 숫자 4개, 항목 막대, 데이터 품질 줄, 접힌 근거, 건물 후보(준비 중) | `App.test.tsx: opens the detail…` | integration | PASS |
| 9 | 위치 줄 단계별 확대(구=sgg 합집합, 동, 역), Esc는 서울 전체로, 서울 단계에서 Esc는 닫기 | `mapFocus.test.ts`, `App.test.tsx: zooms level by level…` | unit/integration | PASS |
| 10 | SVG 지도: 427동, 25구 경계, 서울 전체일 때만 구 이름(겹치면 뺌), 상위 9개 핀, 결과가 있을 때만 범례 | `geo.test.ts`, `SeoulMap.test.tsx` | unit/component | PASS |
| 11 | 데이터 안내 모달: 기준·대체 규칙·치안 없음·출처·사진 출처·Pretendard OFL. Esc로 닫고 초점을 돌려준다 | `App.test.tsx: keeps legal copy … opens the data guide` | integration | PASS |
| 12 | 모달 시트는 스크롤을 잠그고 짧게 퇴장한다(동작 줄이기면 바로 닫는다) | `Sheet.test.tsx`, `useMotion.test.ts` | component/hook | PASS |
| 13 | 동작 줄이기: 트윈·슬라이드쇼·퇴장을 즉시 끝내고 OS 설정을 실시간으로 따른다 | `motion.test.ts`, `useMotion.test.ts`, `Media.test.tsx` | unit/hook | PASS |
| 14 | 구 사진: webp·크기 명시·lazy·aria-hidden, 실패하면 회색 자리, 구로구는 자리만. 슬라이드쇼는 앞·지금·다음 세 장만 두고 숨으면 멈춘다 | `Media.test.tsx` | component | PASS |
| 15 | 브라우저 뒤로 가기: 상세 → 결과 → 입력. history에는 단계 이름만 넣고 URL은 바뀌지 않는다. 새로고침하면 입력부터 시작하고 한 번 알린다 | `App.test.tsx: uses browser back…`, `returns to the input after a reload…` | integration | PASS |
| 16 | 목적지가 저장소·쿠키·URL·콘솔에 남지 않는다. history 호출은 App.tsx에서만, `{seoulSari: 단계}`만 담고 URL 인자는 없다 | `privacy.test.tsx` 4개 | integration/static | PASS |
| 17 | 키보드만으로 입력 → 결과 → 핀 → 상세 → 복귀 | `App.test.tsx: keyboard flow` | integration | PASS |
| 18 | 로딩 뼈대·오류 한 줄과 다시 시도·네트워크 실패 | `App.test.tsx: request states` | integration | PASS |
| 19 | 번들에 REST 키·비공개 값이 없다 | `npm run check:bundle`(CI) | script | PASS |
| 20 | 커버리지 80% 이상 | `vite.config.ts` thresholds, `npm run coverage` | gate | PASS |
| 21 | 목록 썸네일은 동 실루엣(사진 없음)이고, 둘째 줄에 통근·역 도보, 역 1km 넘으면 표시와 접근 이름에 남긴다 | `ResultRail.test.tsx` | component | PASS |
| 22 | 핀은 지도 위에 뜬 것들이 덮는 가장자리 밖에만 놓고, 겹치면 순위 낮은 쪽을 점으로 접되 알약이 점을 덮지 않는다. 점은 누르면 펼치고 다시 누르면 고른다 | `mapFocus.test.ts: fitToSafeArea`, `pins.test.ts`, `SeoulMap.test.tsx: collapses overlapping…` | unit/component | PASS |
| 24 | 지하철: 16개 노선을 서울 경계로 잘라 얇게, 서울 전체는 환승역만·확대하면 모든 역 | `SeoulMap.test.tsx: draws every subway line…`, `shows only transfer stations…` | component | PASS |
| 25 | 선택한 동 경로: 점선 도보·노선색 탑승(테두리·배지)·환승·역 이름·목적지 핀, 걷기만 경로, 경로 전체 맞춤, 동작 줄이기면 그리기 애니메이션 없음 | `SeoulMap.test.tsx: draws the selected route…`, `walk-only…`, `fits the whole route…`, `animates…` | component | PASS |
| 26 | 노선 그래프: 역 인접(2호선 순환 짧은 쪽·지선), 탑승 좌표가 선로를 따라감 | `subway.test.ts` | unit | PASS |
| 27 | 목업 경로: 구간 합 = 통근 분, 환승 수·연결·실제 역/노선, 탑승 속도 그럴듯함 | `fixtures.test.ts`, `mockClient.test.ts` | unit | PASS |
| 28 | 경로 도식(상세)·짧은 도식(목록 hover), 배지는 글자+색, walk_only는 "걸어서 N분" | `RouteStrip.test.tsx`, `lines.test.ts`, `ResultRail.test.tsx`, `App.test.tsx: shows the subway route…` | component/integration | PASS |
| 29 | 로고 A는 aria-hidden, 이름은 sr-only 한 번. 데이터 안내에 OSM(ODbL) 출처 | `App.test.tsx` | integration | PASS |
| 23 | API 상태는 회색 점과 "API 오프라인", HTTP 내용은 툴팁·화면 낭독기용 글자에만 두고 경고 역할을 쓰지 않는다 | `HealthStatus.test.tsx` | component | PASS |

## 빈틈

- 실제 카카오 SDK·지도는 키가 있어야 확인할 수 있다. Playwright E2E는 의존성 추가 금지로 넣지 않았다(브라우저 점검은 수동, `frontend/.design-evidence`).
- 배포본 Lighthouse 모바일 접근성 90 이상과 실제 스크린 리더 사용은 사람이 확인해야 한다.
- 핀 알약 크기는 글자 수로 가늠한다(`pins.ts` shortcut). 실제 글꼴 폭과 어긋나면 겹침 판정이 몇 px 틀릴 수 있다.
- `db804d4`·`afcd2fe`는 App 테스트를 구현과 같은 커밋에 넣었다. 따로 RED 커밋을 남기지 않은 단계로 기록해 둔다.
