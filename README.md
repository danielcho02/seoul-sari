# seoul-sari

서울에서 자취하거나 출퇴근할 곳을 찾는 대학생·직장인을 위한 주거 추천 웹 서비스다.
예산(보증금·월세), 직장·학교까지 대중교통 통근시간, 생활편의시설 선호를 반영해 행정동과 후보 건물·단지를 추천하고 그 이유를 설명한다.
공공데이터와 AWS 서버리스로 만드는 클라우드 과목 팀 프로젝트다.

## 목업 화면 실행하기 (처음 보는 팀원용)

지금 화면은 **목업**이다. 추천 결과는 프런트 안에 들어 있는 예시 숫자로 만들고, 서버·DB·API 키 없이 돈다.
화면 위 "예시 데이터 — 실제 시세 아님" 표시가 그 뜻이다. 10분이면 띄운다.

### 1. 한 번만 설치

| 도구 | 버전 | 확인 명령 |
|---|---|---|
| [Git](https://git-scm.com/downloads) | 아무 최신 | `git --version` |
| [Node.js](https://nodejs.org/) | **24** (CI와 같은 버전) | `node -v` → `v24.x` |

Node는 설치 화면의 LTS가 24가 아니면 "Other downloads"에서 24를 고른다. 설치 뒤 터미널을 새로 연다.

### 2. 받아서 띄우기

저장소는 비공개다. GitHub 초대 메일을 수락해야 `git clone`이 된다(안 되면 저장소 주인에게 초대를 요청한다).

```bash
git clone https://github.com/danielcho02/seoul-sari.git
cd seoul-sari/frontend
npm ci
npm run dev
```

터미널에 `Local: http://localhost:5173/`이 뜨면 브라우저로 연다. 끄려면 터미널에서 `Ctrl+C`.
이미 받아 둔 적이 있으면 `git pull` 다음 `npm ci`부터 다시 한다(의존성이 바뀌었을 수 있다).

### 3. 화면에서 해 볼 것

1. **목적지**에서 역을 고른다(서울대입구역, 강남역, 광화문역).
2. 보증금·월세·통근시간을 바꾸고 **동네 찾기**를 누른다.
3. 지도에 추천 동네가 칠해지고 왼쪽에 목록이 뜬다. 동네를 누르면 월세·통근·편의시설과 추천 이유가 나온다.
4. 우선순위(가격·통근·균형·역세권)를 바꿔 순위가 어떻게 달라지는지 본다.

화면 아래 "API 오프라인"은 정상이다. 목업은 백엔드를 쓰지 않는다.

### 안 될 때

| 증상 | 원인과 해결 |
|---|---|
| `npm ci`나 `npm run dev`가 문법·모듈 오류로 실패 | Node가 오래됐다. `node -v`로 확인하고 24를 설치한다 |
| `npm ci`가 `EPERM`(Windows) | 실행 중인 `npm run dev`나 VS Code가 `node_modules`를 잡고 있다. 모두 닫고 다시 한다 |
| `Port 5173 is in use` | 이미 띄워 둔 서버가 있다. 그 터미널을 쓰거나 `npm run dev -- --port 5174` |
| 지도가 비어 있다 | 브라우저 강력 새로고침(`Ctrl+Shift+R`). 그래도 비면 `frontend/public/data/`에 `.geojson` 3개가 있는지 본다 |

### (선택) 카카오 지도로 보기

기본 지도는 우리가 그린 SVG 지도다. 카카오 지도와 장소 검색을 보려면:

1. [Kakao Developers](https://developers.kakao.com/)에서 앱을 만들고 **JavaScript 키**를 복사한다.
2. 앱 설정 → 플랫폼 → Web에 `http://localhost:5173`을 등록한다(안 하면 지도가 뜨지 않는다).
3. `frontend/.env.local` 파일을 만들고 한 줄을 넣는다. 이 파일은 커밋하지 않는다.
   ```
   KAKAO_JS_KEY=복사한_키
   ```
4. `npm run dev`를 다시 띄운다.

JavaScript 키만 쓴다. REST 키는 브라우저 번들에 들어가지 않도록 Vite가 읽지 않는다.

## 개발자용

- 테스트: `frontend/`에서 `npm test`, `npm run lint`. 백엔드는 `backend/`에서 [uv](https://docs.astral.sh/uv/)로 `uv sync` 다음 `uv run pytest`.
- 백엔드 로컬 서버: `backend/`에서 `uv run uvicorn sari.api.main:app --reload`(8000번). 프런트 개발 서버가 `/health`를 여기로 넘긴다.
- DB(PostGIS)와 데이터 적재 명령, 전체 CI 검사 목록은 [CLAUDE.md](CLAUDE.md)의 "명령어"에 있다. 키는 루트 `.env.example`을 `.env`로 복사해 채운다.

## 문서

- [PRD](docs/PRD.md)
- [개발 계획](docs/plan.md) — 단계별 PR, 수락 기준, 결정 대기 항목
- [사전 조사 보고서 (2026-09-23)](docs/research/2026-09-23-feasibility.md)
- [CLAUDE.md](CLAUDE.md) — 확정 기술 스택, 데이터 규칙, 개발 명령어
- [배포](docs/deploy.md) · [Learner Lab 환경 점검](docs/env-check.md)
