# 지도 직접 확대·이동(PR A, #62 후속) — TDD 기록

브랜치 `feat/s6b-map-camera`(기준 `feat/s6b-buildings-screen`, PR #62). #62가 병합되면 main으로 다시 맞춘다. 핀 겹침(QA Q3·Q4·Q5·Q8)은 PR B, 카카오 지도(Q7)는 따로 한다.

## 1. 근거와 범위

- 브라우저 QA(2026-11-05, 목업, 1280×800·375×812)와 dev-team 검토(PM·Arch·Dev·QA). 사용자 요청: "서울 전체 지도가 작아 핀이 겹치고 눌리지 않는다 — 터치·확대·축소·이동".
- 이 PR: Q1(사용자가 지도를 움직일 수 없음), Q2(상세가 열린 서울 단계에서 서울이 지도의 15%), Q6(모바일 시트 밑을 볼 수 없음).
- 사용자 결정: ① #62 위에 쌓기 ② 직접 움직인 보기는 그대로, 위치 줄·"전체 보기"(·새 검색) 때만 다시 맞춤 ③ 건물 핀은 동·역 단계에서만(PR B) ④ 모바일 시트는 그대로, 끌어서 시트 밑을 봄.
- 라이브러리(search-first): d3-zoom은 d3 패키지 5개를 끌고 와 변환을 직접 쥐고, panzoom(702KB)·svg-pan-zoom(1.9MB)은 DOM 변환을 바꿔 viewBox로 계산하는 HTML 핀 배치와 부딪치고, @use-gesture는 2024년 뒤 배포가 없고 계산은 어차피 우리 몫이다 → 새 의존성 없이 Pointer Events로 직접 만들었다.

## 2. 무엇을 바꿨나

| 파일 | 내용 |
|---|---|
| `frontend/src/lib/camera.ts` | 순수 계산: `screenToMap`(meet 여백 포함), `zoomAt`(포인터 아래 지점 고정), `panBy`, `clampCamera`(확대 범위, 덮이지 않은 자리의 가운데가 지도 위) |
| `frontend/src/hooks/useMapCamera.ts` | viewBox 하나를 포커스 트윈과 사용자 조작이 같이 쓴다. 휠(페이지 스크롤 막음)·한 손가락 끌기·두 손가락·더블클릭(버튼 위 제외)·방향키·+/−. 5px 넘게 움직이면 끌기이고 끌기로 끝난 클릭은 캡처 단계에서 막는다. `refocusKey`가 바뀌면 사용자 보기를 버리고 두고 간 자리에서 포커스로 트윈(움직임 줄이기면 바로, 렌더 중에) |
| `frontend/src/lib/mapFocus.ts` | `overlayInsets`를 SeoulMap에서 옮김. `level: 'seoul'`이면 위아래 막대 밑까지 써서 맞춘다(핀 숨김·이동 한계에는 전체 여백) |
| `frontend/src/components/SeoulMap.tsx`, `SeoulMap.css` | 카메라 연결, 지도 칸 `role="region"`(이름 "지도", 조작 안내는 `aria-describedby`)·Tab 한 번, +/− 버튼, 직접 움직였으면 "전체 보기"도 보임, `touch-action: none`, 잡기 커서, 키보드 초점 테두리 |
| `frontend/src/App.tsx`, `components/Stage.tsx` | `refocusKey`: 새 검색·위치 줄·"전체 보기" 때 +1 |
| `frontend/eslint.config.js` | `no-noninteractive-tabindex`에 `region` 역할 허용(기본 `tabpanel`에 더함, 방향키를 받는 영역) |
| `frontend/src/hooks/useMotion.ts` | 쓰는 곳이 없어진 `useViewBoxTween` 삭제 |

## 3. 수락 기준 ↔ 테스트

| # | 기준 | 테스트 | 결과 |
|---|---|---|---|
| 1 | 휠·끌기·두 손가락·더블클릭·방향키·+/−로 지도만 움직인다, 휠이 페이지를 굴리지 않는다 | `useMapCamera.test.ts`(20개), `mapCamera.test.tsx` › 버튼·방향키 | PASS |
| 2 | 끌기 뒤에는 핀·동이 눌리지 않고, 짧은 탭과 그다음 탭은 눌린다 | `useMapCamera.test.ts` › `pans with a one-finger drag and swallows the click…`·`lets a tap through…`·`lets the next tap through when the browser sent no click after a drag` | PASS |
| 3 | 확대 범위·이동 한계(서울을 화면 밖으로 끌어내지 못함, 덮인 가장자리 기준) | `camera.test.ts` › `clampCamera`(4개), `useMapCamera.test.ts` › `never lets the map leave the view` | PASS |
| 4 | 상세가 열린 서울 단계에서 서울이 지도 면적 40% 이상(1280×800) | `mapFocus.test.ts` › `lets the whole city use most of the map at the 서울 level…`(1246×658에서 43%), `mapCamera.test.tsx` › `shows Seoul large at the 서울 level even with the detail open on a wide screen` | PASS(서울 경계 상자 기준 43%) |
| 5 | 직접 움직인 보기는 동을 바꿔도 그대로, 위치 줄·"전체 보기"에서 다시 맞춤(결정 2) | `mapCamera.test.tsx` › `keeps a view the user moved when another dong opens, and refits on 전체 보기`, `refits when a level on the location line is chosen`, `useMapCamera.test.ts` › `keeps the user view…` | PASS |
| 6 | 키보드·끌기 없는 대안(WCAG 2.5.7), 지도가 Tab에 한 번 걸림 | `mapCamera.test.tsx` › `makes the map focusable…`, `App.test.tsx` › 키보드 흐름(정렬 → 지도 → 첫 핀) | PASS |
| 7 | 움직임 줄이기면 애니메이션 없이 바로 | `useMapCamera.test.ts` › `follows the focus target…`(jsdom = 줄이기), SeoulMap 경로 맞춤 테스트 | PASS |
| 8 | 모바일: 시트 밑을 볼 수 있다(Q6). 지도는 페이지 흐름 안(60vh)이라 한 손가락 세로 끌기는 페이지 스크롤, 지도 이동은 가로 끌기·두 손가락·방향키·+/− | 브라우저 375×812: 방향키 아래 → viewBox y 597 → 679, `touch-action: pan-y`(데스크톱 `none`), 페이지 스크롤 됨 | PASS(브라우저 수동) |

## 4. RED → GREEN

| 단계 | 커밋 | 확인 |
|---|---|---|
| RED A1 | `12ed66f` | `camera` 모듈 없음, `overlayInsets` 3개 실패 |
| GREEN A1 | `8902d1b` | 20개 통과 |
| RED A2 | `da1010d` | `useMapCamera` 모듈 없음 |
| GREEN A2 | `32c33e2` | 11개 통과(처음 2개 실패는 테스트가 렌더마다 새 ref 객체를 넘겨 끌기 중 이벤트를 다시 단 탓 — 실제로는 `useRef`라 같다. 테스트를 고침). 이 커밋의 메시지에 적은 실행은 경로 인자가 아무 파일도 고르지 않아 "no tests"였고, 바로 다시 돌려 31개 통과를 확인했다 |
| RED A3·A4 | `386b4c1` | 통합 5개 실패(버튼·지도 영역 없음, 넓은 화면 서울 단계 지도 폭 비율 0.32) |
| GREEN A3·A4 | `f32a34b` | 518개 통과. 중간에 세 테스트가 깨졌다: ① SeoulMap 경로 맞춤·App 키보드 포커스 확대 — 움직임 줄이기에서 포커스 상자를 효과 한 번 뒤에 쓰던 탓(예전 `useViewBoxTween`은 렌더 중에 바로 썼다) → 같게 고침 ② 키보드 흐름 — 지도가 새 Tab 정지라 기대 순서를 바꿈 |
| RED 브라우저 | `e1a48e7` | 실제 끌기 뒤 다음 탭까지 막힘(브라우저 QA에서 찾음) → 1개 실패 |
| GREEN | `a7e34b4` | 12개 통과, 브라우저에서 끌기 뒤 탭으로 행운동이 열림 |
| RED 리뷰 | `eea3af9` | 9개 실패(위 리뷰 표) |
| GREEN 리뷰 | `7c75425` | 41개 파일 527개 통과(이 실행에서는 타이밍 테스트도 통과). `attachPointers`는 `clickGuard`로 나눠 50줄 이하 |
| RED santa 2 | `d739443` | 2개 실패(Ctrl+마우스 휠이 지도 4.5배·브라우저 확대 막음, 펜 오른쪽 버튼으로 끌림) |
| GREEN santa 2 | `80c647c` | 41개 파일 529개 모두 통과. 모바일 `touch-action: pan-y`·초점 outline·`user-select` 는 브라우저 계산된 스타일로 확인 |

## 리뷰

React 리뷰어 1, santa 독립 리뷰어 2(같은 채점표). 셋 다 CRITICAL 없음, santa는 둘 다 FAIL. 먼저 실패 테스트(`eea3af9`)를 쓰고 고쳤다.

| 지적 | 누가 | 처리 |
|---|---|---|
| 방향키·+/−가 Ctrl/⌘/Alt 단축키(브라우저 확대 1.4.4, 뒤로 가기)와 안쪽 핀·버튼의 키를 가로챔 | React HIGH·santa B·C | 고침: 수정 키가 있거나 지도 자체가 아니면 받지 않음 |
| `role="application"`이 범례·핀을 둘러보기 모드에서 숨기고, 긴 사용 안내가 이름에 들어감 | React HIGH·santa B | 고침: `role="region"` 이름 "지도", 안내는 `aria-describedby` |
| 오른쪽·가운데 버튼으로 끌림, pointerup을 놓친 마우스가 그냥 지나가도 끌림 | santa B·C | 고침: 마우스는 왼쪽 버튼만, 버튼 없이 움직이면 그 포인터를 잊음 |
| 끌기 뒤 click이 오지 않으면 키보드 Enter의 click까지 막힘 | React MEDIUM·santa B | 고침: 키보드 click(detail 0)은 막지 않음(`clickGuard`) |
| 두 손가락이 같은 점이면 NaN | React MEDIUM | 고침: 이동만 |
| 휠 deltaY 0이 '움직임'이 됨, 트랙패드 핀치가 너무 느림, deltaMode 2 | React MEDIUM | 고침 |
| 트윈 프레임이 사용자 조작 직후 덮을 수 있음 | santa B·C | 고침: 조작하면 트윈을 바로 멈춤 |
| 트윈 경로·새 검색 다시 맞춤 테스트 없음 | React·santa B·C | 고침: 움직임 허용 + rAF 가짜로 트윈·조작 우선 테스트, 새 검색 테스트(지금 코드로 통과하는 회귀 검사) |
| 문서의 64%가 틀림 | santa C | 고침(위) |
| `refocus` 중복, `_` 키 | React LOW·santa C | 고침 |
| 동을 더블클릭하면 그 동이 열리면서 확대 | santa B | 남김: 연 동을 확대해 보는 것과 같아 해가 없다 |
| 모바일 +/−가 오른쪽 가장자리 핀을 가릴 수 있음 | santa B | 남김: 핀 겹침은 PR B에서 함께 본다 |
| `touch-action: none`이 모바일 지도 칸(60vh, 페이지 흐름 안)에서 페이지 스크롤을 막음 | React LOW·santa 2라운드 B | 1라운드에서 "지도 칸이 화면을 채운다"며 남겼으나 틀린 판단이었다. 고침: 모바일은 `pan-y`(한 손가락 세로는 페이지, 두 손가락·가로 끌기·버튼·방향키는 지도) |
| Ctrl + 마우스 휠 한 칸이 지도를 4.5배 확대하고 브라우저 확대를 막음, 휠 한 번 상한 없음 | santa 2라운드 B·C | 고침: Ctrl + 큰 delta(≥50)는 브라우저에 넘기고, 트랙패드 핀치(작은 delta)만 지도. 휠 한 번 최대 2배 |
| 펜 오른쪽·배럴 버튼으로 끌림 | santa 2라운드 C | 고침: 터치가 아니면 주 버튼만 |
| 초점 테두리(inset box-shadow)가 동 도형에 가림, 끌기·더블클릭으로 글자 선택 | santa 2라운드 B | 고침: `outline`(음수 offset), `user-select: none` |
| 문서의 테스트 수·역할 이름이 오래됨 | santa 2라운드 B·C | 고침 |
| 끌지 않는 이동 버튼(2.5.7), 키 안내를 눈에 보이게 | santa 2라운드 B·C 제안 | 남김: +/−·더블클릭·위치 줄·방향키로 끌기 없이 갈 수 있다. 눈에 보이는 안내는 PR B 디자인 때 |
| 화면 크기가 바뀔 때 사용자 보기를 다시 한계 안으로 | santa B | 남김: 다음 조작 때 맞춰진다 |

## 5. 확인한 것

- `npm ci` · `npm run lint` · `npm run coverage`(1개 실패는 Windows 로컬 타이밍 테스트 `announces loading politely`. 리뷰 1라운드 반영 뒤 그것만 뺀 실행 41개 파일 526개 통과, 구문 97.81%·분기 93.07%·함수 98.57%·줄 98.81%) · `npm run build`(JS 357.37kB, gzip 111.87kB) · `npm run check:bundle` 통과 · `npm run gen:api` 뒤 차이 없음.
- 브라우저(목업, 1280×800): 실제 휠 → viewBox 폭 1899 → 1211, 페이지 스크롤 0, "전체 보기" 나타남 / 실제 끌기 → 이동 / 상세 열림·서울 단계에서 서울이 크게 보임(계산값: 1246×658 지도에서 서울 경계 상자 656×538, 43%. 전에는 15%. 브라우저에서 잰 802×657(64%)은 동 그룹 상자를 잘못 읽은 값이라 쓰지 않는다 — santa C 지적) / `touch-action: none`(계산된 스타일. vitest는 CSS를 빈 문자열로 읽어 자동 테스트하지 못한다). 휠 한 단계 처리 중앙값 13.7ms·p90 23.7ms(개발 빌드, 역 392개·핀 9개). 375×812: 지도 375×374, +/−가 "전체 보기"·범례와 겹치지 않음.
- 브라우저 패널이 숨겨져 있어 rAF가 멈춰 트윈은 끝까지 볼 수 없었다. 제스처 확인 때는 페이지에서 움직임 줄이기를 켰다(트윈 없이 바로).

## 6. 못 한 것·남은 일

- 실기기 손가락(두 손가락 확대 감도, iOS Safari 제스처, 페이지 확대가 정말 막히는지)은 배포본에서 사람이 본다.
- 휠 한 단계 p90 23.7ms(개발 빌드)는 한 프레임(16ms)을 넘는다. 운영 빌드에서 다시 재고, 넘으면 확대 중 `unit` 양자화를 굵게 하거나 역 점을 덜 그린다.
- NVDA·VoiceOver에서 지도 영역(`role="region"` "지도")과 설명, 둘러보기 모드에서 범례·핀이 읽히는지, 초점 모드에서 방향키가 지도로 가는지 사람이 확인한다.
- PR B: 점↔점 겹침(Q3), 건물 핀을 배치에 넣고 동·역 단계에서만(Q4, 결정 3), 이름표와 핀(Q5), 역 점 모양(Q8). 따로: 카카오 지도(Q7).
