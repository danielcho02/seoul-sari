# seoul-sari

서울에서 자취하거나 출퇴근할 곳을 찾는 대학생·직장인을 위한 주거 추천 웹 서비스다.
예산(보증금·월세), 직장·학교까지 대중교통 통근시간, 생활편의시설 선호를 반영해 행정동과 후보 건물·단지를 추천하고 그 이유를 설명한다.
공공데이터와 AWS 서버리스로 만드는 클라우드 과목 팀 프로젝트다. 이 저장소는 서비스 개발·배포와 기술 검증을 관리한다. 추천 동·순위·빈 결과를 같은 데이터에서 다시 확인하는 방법은 [추천 엔진 회귀 실행](docs/eval/recommendation-checks.md)에 있다.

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

기본 결과 지도는 SVG다. 카카오 JavaScript 키를 등록하면 SVG 지도를 쓰면서 장소 검색과 건물 주소 지오코딩을 사용할 수 있다. 결과 지도까지 카카오 지도로 바꾸려면 다음과 같이 설정한다.

1. [Kakao Developers](https://developers.kakao.com/)에서 앱을 만들고 **JavaScript 키**를 복사한다.
2. 앱 설정 → 플랫폼 → Web에 `http://localhost:5173`을 등록한다(안 하면 지도가 뜨지 않는다).
3. `frontend/.env.local`에 아래 두 줄을 넣는다. 이 파일은 커밋하지 않는다.
   ```
   KAKAO_JS_KEY=복사한_키
   VITE_MAP_PROVIDER=kakao
   ```
4. `npm run dev`를 다시 띄운다.

JavaScript 키만 쓴다. REST 키는 브라우저 번들에 들어가지 않도록 Vite가 읽지 않는다.

### (선택) 실제 API로 보기

목업 대신 우리 백엔드(추천 API)에 요청을 보내 본다. 터미널 두 개를 쓴다. [uv](https://docs.astral.sh/uv/getting-started/installation/)가 필요하다.

1. 터미널 1 — 백엔드를 8000번으로 띄운다.
   ```bash
   cd seoul-sari/backend
   uv sync
   uv run uvicorn sari.api.main:app --reload
   ```
2. 터미널 2 — `frontend/.env.local`에 한 줄을 넣고(카카오 키 줄이 있으면 그 아래에) 개발 서버를 다시 띄운다. 이 파일은 커밋하지 않는다.
   ```
   VITE_API_MODE=live
   ```
   ```bash
   cd seoul-sari/frontend
   npm run dev
   ```
   개발 서버가 `/health`와 `/v1`을 8000번으로 넘기므로 `VITE_API_BASE_URL`은 비워 둔다(CORS 설정 필요 없음).
3. 화면 위 "예시 데이터" 표시가 사라지고 화면 아래가 "API 정상"이면 연결된 것이다.

DB를 띄우고 데이터를 넣기 전에는 동네 찾기가 "서버 오류(500)" 또는 "서버 오류(503) 잠시 후 다시 시도해 주세요."로 끝난다. 정상이다(오류 화면과 "다시 시도"를 확인할 수 있다).
DB와 데이터 적재는 [CLAUDE.md](CLAUDE.md)의 "명령어"를 따른다. 목업으로 돌아가려면 `.env.local`에서 그 줄을 지우고 `npm run dev`를 다시 띄운다.

| 증상 | 원인과 해결 |
|---|---|
| "연결 실패 서버에 연결하지 못했어요" | 터미널 1의 백엔드가 꺼져 있거나 8000번이 아니다 |
| "예시 데이터" 표시가 그대로 | `.env.local`이 `frontend/` 안에 없거나, 저장한 뒤 `npm run dev`를 다시 띄우지 않았다 |

## 개발자용

- 테스트: `frontend/`에서 `npm test`, `npm run lint`. 백엔드는 `backend/`에서 [uv](https://docs.astral.sh/uv/)로 `uv sync` 다음 `uv run pytest`.
- 백엔드 로컬 서버: `backend/`에서 `uv run uvicorn sari.api.main:app --reload`(8000번). 프런트 개발 서버가 `/health`와 `/v1`을 여기로 넘긴다(위 "실제 API로 보기").
- API 계약이 바뀌면 `frontend/`에서 `npm run gen:api`로 `docs/api/openapi.json`의 사본과 타입(`src/api/schema.gen.ts`)을 다시 만들어 함께 커밋한다. 어긋나면 테스트가 실패한다.
- DB(PostGIS)와 데이터 적재 명령, 전체 CI 검사 목록은 [CLAUDE.md](CLAUDE.md)의 "명령어"에 있다. 키는 루트 `.env.example`을 `.env`로 복사해 채운다.

## 문서

- [PRD](docs/PRD.md)
- [개발 계획](docs/plan.md) — 단계별 PR, 수락 기준, 결정 대기 항목
- [사전 조사 보고서 (2026-09-23)](docs/research/2026-09-23-feasibility.md)
- [CLAUDE.md](CLAUDE.md) — 확정 기술 스택, 데이터 규칙, 개발 명령어
- [배포](docs/deploy.md) · [Learner Lab 환경 점검](docs/env-check.md)
