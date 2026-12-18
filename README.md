# 서울살이 | Seoul Sari

**학교나 직장까지 다니기 편하면서 월세가 예산 안에 드는 서울 동네를 찾습니다.**

서울살이는 서울에서 집을 구하는 대학생과 직장인을 위한 주거 추천 웹 서비스입니다. 보증금과 월세 한도, 목적지, 최대 통근시간을 입력하면 지도에서 추천 동네를 비교하고 관심 있는 동네의 건물·단지 후보까지 살펴볼 수 있습니다.

## 예시 데이터로 시작하기

[Git](https://git-scm.com/downloads)과 [Node.js 24](https://nodejs.org/)가 있으면 백엔드, 데이터베이스, API 키 없이 실행할 수 있습니다.

```bash
git clone https://github.com/danielcho02/seoul-sari.git
cd seoul-sari/frontend
npm ci
npm run dev
```

터미널에 표시된 주소(기본값 [http://localhost:5173](http://localhost:5173))를 엽니다. 화면에 **예시 데이터 — 실제 시세 아님**이 표시되면 준비가 끝났습니다.

### 같은 예산으로 가격과 통근 비교하기

1. 목적지로 **서울대입구역**을 선택합니다. 강남역과 광화문역도 선택할 수 있습니다.
2. 기본값인 보증금 **1,000만 원**, 월세 **60만 원**, 통근 **40분**을 유지하고 **동네 찾기**를 누릅니다.
3. 지도나 목록에서 동네를 선택해 월세, 통근 경로, 주변 편의시설과 추천 이유를 확인합니다.
4. 예산과 목적지는 그대로 두고 **가격 우선**에서 **통근 우선**으로 바꿔 추천 순위를 비교합니다. 네 가지 항목의 비중을 직접 조절할 수도 있습니다.

<details>
<summary>실행 중 문제가 생겼을 때</summary>

| 증상 | 확인할 사항 |
| --- | --- |
| 설치 또는 실행 중 문법 오류 | `node -v`로 Node.js 24를 사용 중인지 확인합니다. |
| Windows에서 `npm ci` 중 `EPERM` 발생 | 해당 폴더를 사용하는 개발 서버와 편집기를 닫고 다시 설치합니다. |
| 5173 포트 사용 중 | `npm run dev -- --port 5174`로 다른 포트에서 실행합니다. |
| 지도가 비어 있음 | 브라우저를 강력 새로고침하고 [지도 데이터](frontend/public/data/)가 내려받아졌는지 확인합니다. |

</details>

## 추천 결과 읽는 법

실제 API는 예산과 통근 조건에 맞는 행정동을 찾고 **가격, 통근시간, 역 접근성, 생활편의시설**에 부여한 비중에 따라 순위를 매깁니다.

- **월세**는 과거 12개월간 신규 계약의 중앙값을 기준으로 추정합니다. 관리비는 별도입니다. 동의 표본이 30건 미만이면 구 통계를, 구의 표본도 부족하면 서울 전체 통계를 사용합니다.
- **통근시간**은 도보와 지하철 이동을 합산합니다. 버스 이동은 포함하지 않습니다.
- **건물·단지 후보**는 관심 지역을 좁히기 위한 참고 자료입니다. 현재 계약할 수 있는 매물인지는 확인할 수 없습니다.

[데이터 안내](frontend/src/components/DataGuide.tsx)에서 통계 기준과 지도 출처를, [사진 출처 목록](frontend/src/media/credits.json)에서 사진별 저작자와 이용 조건을 확인할 수 있습니다.

## 로컬 API 연결하기

프런트엔드는 React와 TypeScript, 백엔드는 Python 3.12와 FastAPI로 구성했습니다. 실제 추천에는 **PostgreSQL과 PostGIS, 추천 데이터**가 필요합니다. [개발 명령어](CLAUDE.md)와 [환경 변수 예시](.env.example)를 참고해 DB를 준비하고 데이터를 적재합니다. API 서버만 실행하면 상태 확인은 가능해도 추천 요청은 실패할 수 있습니다.

저장소 루트에서 [uv](https://docs.astral.sh/uv/getting-started/installation/)로 백엔드를 실행합니다.

```bash
cd backend
uv sync --locked --group model
uv run uvicorn sari.api.main:app --reload
```

`frontend/.env.local`에 다음 설정을 저장하고 프런트엔드 개발 서버를 다시 시작합니다.

```dotenv
VITE_API_MODE=live
```

`VITE_API_BASE_URL`을 비워 두면 Vite가 `/health`와 `/v1` 요청을 `http://localhost:8000`으로 전달합니다. 예시 데이터로 돌아가려면 `VITE_API_MODE=mock`으로 바꾸고 다시 시작합니다.

### 카카오 지도와 장소 검색 사용하기

기본 지도는 SVG로 표시합니다. [Kakao Developers](https://developers.kakao.com/)에서 앱에 로컬 개발 주소를 등록하고 `frontend/.env.local`에 아래 설정을 추가한 뒤 개발 서버를 다시 시작합니다.

```dotenv
KAKAO_JS_KEY=발급받은_JavaScript_키
VITE_MAP_PROVIDER=kakao
```

장소 검색과 건물 주소 좌표 변환만 필요하면 첫 줄만 추가합니다. 브라우저에는 JavaScript 키만 사용하고 `.env`와 `.env.local`은 커밋하지 않습니다.

## 개발과 검증

| 작업 | 실행 위치 | 명령 |
| --- | --- | --- |
| 프런트엔드 테스트와 빌드 | `frontend/` | `npm test` · `npm run lint` · `npm run build` |
| 백엔드 테스트와 코드 검사 | `backend/` | `uv run pytest` · `uv run ruff check .` |
| API 명세 사본과 TypeScript 타입 갱신 | `frontend/` | `npm run gen:api` |

[API 명세](docs/api/openapi.json)를 변경하면 생성된 사본과 타입도 함께 커밋합니다.

- [서비스 요구사항](docs/PRD.md) · [개발 계획](docs/plan.md)
- [추천 순위와 빈 결과 재현 방법](docs/eval/recommendation-checks.md) · [예상 월세 모델](docs/eval/rent-model.md)
- [AWS 배포 가이드](docs/deploy.md) · [개발 환경과 데이터 적재](CLAUDE.md)
