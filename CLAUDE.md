# seoul-sari

서울 대학생·직장인에게 예산(보증금·월세), 직장·학교까지 대중교통 통근시간, 생활편의시설 선호를 반영해 행정동과 후보 건물·단지를 추천하고 그 이유를 설명하는 AWS 기반 웹 서비스다.

## 문서

- PRD: `docs/PRD.md` · 사전 조사: `docs/research/2026-09-23-feasibility.md`
- 개발 계획: `docs/plan.md`. 한 단계 = PR 하나. 결정 대기 항목이 걸린 단계는 결정 전에 구현하지 않는다.

## 확정 기술 스택 (다시 논의하지 않는다)

- 백엔드 API: Python 3.12 + FastAPI → AWS Lambda(Mangum) + API Gateway HTTP API
- 데이터 파이프라인: Python 3.12(httpx, lxml, pandas, geopandas, pyproj). EventBridge 규칙(SAM `Schedule`, IAM 역할 불필요 — `docs/plan.md` D7) → 수집 Lambda → S3 원본 스냅샷(`raw/<출처>/<수집일>/`) → 정제 → DB. 단, data.go.kr 자료는 해외·클라우드 IP 차단 보고가 있어 국내 PC에서 같은 수집 코드로 받아 같은 `raw/` 경로로 올린다(S0 점검 ③ 결과로 확정, `docs/plan.md` 3장)
- 통근시간: 지하철 그래프 + 표준 라이브러리 `heapq` 다익스트라(MVP). 버스는 2단계(KTDB GTFS + r5py)
- DB: Amazon RDS for PostgreSQL + PostGIS
- AI: scikit-learn(예상 월세 추정), Amazon Bedrock의 Claude 경량 모델(추천 이유 문장 — 계산된 수치만 입력하고, 실패하면 템플릿 문장)
- 프런트: TypeScript + React + Vite, 카카오맵 JS SDK → S3 정적 배포. S3 웹사이트(HTTP)가 기본이고 CloudFront는 S0 점검 ①이 통과하면 켠다(`docs/plan.md` D7)
- IaC·CI: AWS SAM, GitHub Actions(PR마다 ruff·pytest·vitest)
- 도구: uv, ruff, pytest / npm, ESLint, Vitest
- 구조: `backend/`(API와 배치 잡이 공통 코드를 공유하는 Python 프로젝트 하나), `frontend/`, `infra/`, `docs/`
- 비용: NAT 게이트웨이를 만들지 않는다. 외부 API를 부르는 수집 Lambda와 Bedrock 호출 Lambda는 VPC 밖에 두고, RDS를 쓰는 Lambda만 VPC 안에 둔다(S3는 게이트웨이 엔드포인트). 사용자 목적지 주소 검색은 브라우저에서 카카오 JS SDK로 한다.
- AWS 환경: AWS Academy Learner Lab

## 데이터 규칙 (반드시 지킨다)

1. 카카오·ODsay·TMAP 경로 결과, 카카오 로컬 결과, VWorld 지오코더 결과는 DB나 파일에 저장하지 않는다(약관). 요청 중에 실시간으로 호출하고 표시만 한다.
2. 통근시간은 직접 계산한다. 원천: data.go.kr 서울교통공사 역 좌표(15099316)·역간 소요시간(15057802), 서울 열린데이터광장 역사마스터(OA-21232)·역별 열차시간표(OA-22750). 역간 소요시간은 1~8호선 위주이므로 다른 노선은 시간표로 보완한다.
3. 행정동은 2026-07-01 기준 코드(427개)로 고정한다. 행정동↔법정동 매핑은 행정안전부 jscode20260701(KIKmix), 경계는 SGIS(data.go.kr 15129688) 또는 vuski/admdongkor를 쓴다. 경계·코드·인구 통계의 기준일을 맞춘다.
4. 월세 원천은 서울시 OA-21276(`tbLnOpendataRentV` — 법정동코드 제공, 1회 최대 1,000건) 또는 국토부 전월세 API(data.go.kr 15126472~15126475, XML)다.
   - 신규 계약만 쓰고, 기간은 계약일로 거르고, 중복 행을 제거한다.
   - 12개월 롤링 중앙값을 쓰고, 표본이 부족하면 구 단위 값으로 대체한다.
   - 2025-09-30 계약분부터 공개 건수가 전년의 45~60%로 줄었으므로 거래 건수를 인기 지표로 쓰지 않는다.
   - 단독·다가구는 지번이 없어 법정동 단위까지만 쓴다.
5. 편의시설: 소상공인 상가(상권)정보(15083033·15012005, WGS84), 행정안전부 인허가 API(EPSG:5174 — 변환할 때 towgs84 파라미터를 확인하고, 영업상태로 거른다), 심평원 병원·약국(15001698·15001673), 공원·도서관 표준데이터.
6. 치안은 행정동 단위 공공 통계가 없다. 쓴다면 CCTV·비상벨 같은 대리지표이고, 화면에 그렇게 밝힌다.
7. API 키는 `.env`에만 둔다. 사용자 요청을 처리하는 중에는 data.go.kr을 호출하지 않는다. data.go.kr 인증키 이중 인코딩 오류(`SERVICE_KEY_IS_NOT_REGISTERED_ERROR`)에 주의한다.

## 명령어

CI(`.github/workflows/ci.yml`)가 PR마다 돌리는 것: 백엔드 `uv sync --locked --group model`·ruff check·ruff format --check·`uv run pyright sari`·pytest(PostGIS 서비스로 DB 테스트 포함, `--cov-fail-under=80`)·requirements.txt 일치, 프런트 `npm ci`·lint·`npm run coverage`(vitest 임계값 80%)·build·`npm run check:bundle`, 인프라 `sam validate --lint`·`python infra/build_lambda.py`·API 패키지 크기(240MB 미만). 아래 목록 중 개발 서버·`sam deploy`는 CI가 돌리지 않는다. 배포는 `docs/deploy.md`.

- 백엔드(`backend/`): `uv sync --group model`(CI와 같다. 빼면 `sari.model` 테스트가 import 오류) · `uv run ruff check .` · `uv run ruff format --check .` · `uv run pytest` · 로컬 서버 `uv run uvicorn sari.api.main:app --reload`
- DB(로컬): `docker compose up -d db` · `uv run python -m sari.db.migrate` · 행정동 `uv run python -m sari.data.adm_dong fetch|load <스냅샷 폴더>|export-map`, 행정동↔법정동 `uv run python -m sari.data.kikmix fetch|load <스냅샷 폴더>`(adm_dong 다음에). DB 테스트는 `TEST_DATABASE_URL`이 있어야 돈다(`.env.example`). 마이그레이션 파일은 `backend/sari/db/migrations/YYYYMMDDHHMM_설명.sql`(적용기가 모든 파일을 한 트랜잭션에서 돌리므로 `CREATE INDEX CONCURRENTLY`는 쓸 수 없고, `ALTER TYPE ... ADD VALUE`로 더한 값은 같은 실행 안에서 쓸 수 없다)
- 예상 월세 모델(S7a, 로컬 배치 전용): `uv sync --group model` · `uv run python -m sari.model.rent_model train|evaluate|export --as-of <원본 수집일>`(DB는 `DATABASE_URL`, `--synthetic <seed>`면 합성 데이터). 결과는 `data/derived/rent-model/<수집일>/`. scikit-learn·pandas는 `model` 그룹에만 있고 `requirements.txt`(API Lambda)에는 넣지 않는다. 모델 카드 `docs/eval/rent-model.md`
- KPI 평가(S8a·S8b): 시뮬레이션 `uv run python -m sari.eval.run --split tuning|heldout --seed <시드> --out <폴더>` · 참가자 원자료 `participants-template --out ../data/participants/<csv>`·`check-participants <csv>`(원자료는 `.gitignore`가 막는 `data/participants/` 아래에만 둔다) · 보고서 `report --sim <폴더> [--participants <csv>] [--changes <md>] --out <md>`(합성 예시는 `report --synthetic <시드>`, `docs/eval/kpi-report.example.md`). 계획서 `docs/eval/kpi-protocol.md`, 사전 등록 값 `sari/eval/protocol.py`
- 의존성을 바꾸면: `uv export --no-dev --no-hashes --no-emit-project -o requirements.txt`(SAM 빌드용, CI가 일치를 검사한다)
- 프런트(`frontend/`): `npm ci` · `npm run lint` · `npm test` · `npm run coverage` · `npm run build` · 개발 서버 `npm run dev`(`/health`·`/v1`을 8000으로 프록시. 실제 API는 `frontend/.env.local`에 `VITE_API_MODE=live`, 기본은 목업) · API 계약 타입 `npm run gen:api`(`docs/api/openapi.json` → `src/api/openapi.snapshot.json`·`schema.gen.ts`)
- 인프라(저장소 루트): `sam validate --lint --template infra/template.yaml` · `python infra/build_lambda.py`
- 인프라 배포(`infra/`): `sam deploy` (전체 빌드 성공 후)