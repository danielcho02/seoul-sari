# 배포

## 현재 운영 환경: 서울 리전 (2026-12-07)

기존 Learner Lab의 미국 리전에서 개인 AWS 계정의 서울 리전으로
시연 환경을 이전했다. GIS건물통합정보는 현재 운영 데이터에서 제외한다.

아래 서울 리전 절차를 우선 적용한다.
이후의 기존 Learner Lab 절차와 명령은 과거 검증 기록 및 공통 운영
절차 참고용이며, 이전 계정과 리전에 그대로 실행하지 않는다.

### 운영 구성

| 항목 | 설정 |
|---|---|
| 리전 | ap-northeast-2 |
| 스택 | seoul-sari-kr |
| API | HTTP API Gateway + Lambda |
| DB | RDS PostgreSQL / PostGIS, db.t3.micro |
| 프런트 | S3 정적 웹사이트 |
| CloudFront | 비활성 |
| 자동 수집 일정 | 전월세·R-ONE 모두 비활성 |
| NAT Gateway | 사용하지 않음 |
| 적재 Lambda 예약 동시성 | off |
| R-ONE 승인 원천 | rone-a_2024_00160 |
| Lambda 런타임 | Python 3.12 |

### 설명 API를 켜는 방법 (#20)

기본 배포는 추천 템플릿을 표시한다. `EnableExplanations=false`이면 설명 함수와
호출 권한을 생성하지 않는다. 기본 프런트 빌드도 설명 API를 호출하지 않는다.
이 상태로 시연할 때는 Anthropic 키 등록과 Secrets Manager 비밀 생성도 생략한다.

1. 유료 통합 검증을 시작할 때 Anthropic Console의 검증용 워크스페이스에서 전용 API 키를 생성한다.
   AWS **서울(ap-northeast-2) → Secrets Manager → 새 보안 암호 저장 → 기타 유형의 보안 암호**에서
   키/값에 `ANTHROPIC_API_KEY`와 발급받은 값을 입력한다. 비밀 이름은 `seoul-sari/anthropic`,
   암호화 키는 `aws/secretsmanager`로 저장한다. 상세 화면에서 전체 ARN(끝의 임의 여섯 문자 포함)을 복사한다.
   이 비밀은 스택 밖에서 관리하며 활성 기간에 Secrets Manager 요금이 발생할 수 있다.
   [서울 Secrets Manager](https://ap-northeast-2.console.aws.amazon.com/secretsmanager/listsecrets?region=ap-northeast-2) · [보안 암호 생성](https://docs.aws.amazon.com/secretsmanager/latest/userguide/create_secret.html)
2. 기존 서울 스택 배포의 파라미터와 비밀번호를 유지하면서 `EnableExplanations=true`와
   `AnthropicSecretArn=<전체 ARN>`을 추가한다. 실행 역할과 `SeoulSariLambdaBoundary`가 **해당 ARN의**
   `secretsmanager:GetSecretValue`를 허용하는지 확인한다. 변경 세트에서 설명 함수·호출 권한·HTTP API
   경로를 확인한 뒤 적용한다. `ExplanationFunction`은 VPC 밖에서 HTTPS로 Claude Messages API를
   호출하며 DB 비밀번호와 통근 좌표 파일을 받지 않는다. `POST /v1/explanations`에는 초당 1요청,
   순간 최대 2요청의 라우트 스로틀을 적용한다.
3. 같은 API를 사용하는 프런트를 `VITE_API_MODE=live`, `VITE_API_EXPLANATIONS_ENABLED=true`로 다시 빌드·배포한다.
   API 키는 서버의 비밀 값으로만 입력한다. 브라우저에서 템플릿이 먼저 보이고, 요청 성공 후 설명이
   바뀌며, HTTP 429나 제공자 오류에서는 템플릿이 유지되는지 확인한다. 월세 통계가 구·서울 전체
   표본이거나 역이 멀어 버스 이용 안내가 있는 카드, 교통·생활편의 점수 자료가 없어 중간값을 쓴 카드는
   안내를 담은 기존 근거를 표시한다. 이런 카드들만 추천되면 설명 요청은 발생하지 않는다.
   설명 함수는 동의 월세 중앙값·예산 내 거래 비율을 담은 한 문장과 역 도보·목적지 통근 소요시간을
   담은 한 문장만 채택한다. 모델이 통계 범위나 수치의 뜻을 바꾸거나 다른 내용을 덧붙이면 해당 카드는 템플릿을 반환한다.

**일일 1달러 확인과 수동 중단.** 검증 담당자는 서울 스택 출력 `ExplanationFunctionName`으로
CloudWatch Logs의 `/aws/lambda/<함수 이름>`을 찾는다. 검증 중에는 한국 시간 당일 00:00부터
현재까지를 절대 시간 범위로 선택해 아래 Logs Insights 쿼리로 수신한 사용량을 합산한다.

```text
fields @message
| parse @message /explanation_tokens input_tokens=(?<inputTokens>\d+) output_tokens=(?<outputTokens>\d+)/
| filter ispresent(inputTokens)
| stats sum(inputTokens) as inputTotal, sum(outputTokens) as outputTotal
```

설명 모델은 `claude-haiku-5-5`이며 Thinking을 비활성화하고 출력 상한을 256토큰으로 설정한다.
영어 시스템 프롬프트와 한국어 출력 예시 두 개를 사용한다.
일반 Messages API의 Haiku 5.5 입력·출력 단가가 100만 토큰당 각각 0.10달러·0.50달러일 때
추정액은 `(0.10 × inputTotal + 0.50 × outputTotal) / 1,000,000`달러다. 가격이 바뀌면 검증일 단가로 계산한다.
응답이 끊기면 과금된 사용량이 Lambda 로그에 빠질 수 있으므로 전용 워크스페이스의 Anthropic
Console 사용량·비용과 함께 확인한다. [Anthropic 공식 가격](https://platform.claude.com/docs/en/about-claude/pricing)

당일 사용액이 **1달러에 도달하면** 검증을 중단하고 Anthropic Console에서 전용 키를 비활성화한다.
이어서 서울 스택을 `EnableExplanations=false`로 갱신하고 live 프런트를 설명 플래그 기본값으로
다시 빌드·배포한다. 브라우저에서 지역·건물 추천과 템플릿이 표시되고 설명 POST가 발생하지
않는지 확인한다. 일일 중단은 담당자가 수행하며 라우트 스로틀은 개별 요청 빈도를 제한한다.

### 계정 및 권한

개인 AWS 계정에서는 Learner Lab의 LabRole 대신 SAM이 생성하는
Lambda 실행 역할을 사용한다.

운영 계정에는 배포 관리용 IAM 사용자·그룹·정책과
SeoulSariLambdaBoundary 권한 경계가 사전에 구성되어 있어야 한다.

현재 운영 계정의 권한 구성:

- SeoulSariDeveloperIAM
- SeoulSariDeveloperInfra
- SeoulSariDeveloperStorage
- SeoulSariLambdaBoundary

실제 배포 권한은 계정 관리자가 부여한다.
AWS 인증 정보와 DB 비밀번호는 저장소에 포함하지 않는다.
별도 계정에서 IAM 정책부터 새로 구성하는 절차는 추가 검증이 필요하다.

모든 AWS 명령은 사용할 프로필, 계정 및 리전을 확인한 뒤 실행한다.

### 통근 운영 파일 복구

운영 데이터 버킷에서 다음 경로의 스냅샷을 복구한다.

```
derived/revisions/d1c32dc81b54e3a77a6df1a1e5eb3fa09926aab6dedc55c69bd199f92291421d/commute-v1/2026-12-07/
```

운영 파일 SHA-256:

- commute_graph_v1.json: d485e9b800a7980c724e80f4dacb67055db7cb938405fd1558864572f70dc3ef
- dong_station_walk_v1.json: d1c32dc81b54e3a77a6df1a1e5eb3fa09926aab6dedc55c69bd199f92291421d

2026-12-01 최초 통근 스냅샷에는 대표점 보정 전 도보 파일이 있다.
운영 복구에는 위의 최신 리비전을 사용한다.

### Windows Docker 기반 SAM 빌드

Docker Desktop을 실행한 상태에서 저장소 루트에서 수행한다.

```powershell
python infra/prepare_lambda_source.py
if ($LASTEXITCODE -ne 0) { throw "Lambda preparation failed" }

Push-Location infra
sam build --template-file template.yaml --no-cached --use-container
if ($LASTEXITCODE -ne 0) { throw "SAM build failed" }
Pop-Location
```

Python 3.11만 PATH에 있는 Windows 환경에서 일반 SAM 빌드는
PythonPipBuilder Validation 오류로 실패할 수 있다.
Docker 기반 Python 3.12 환경에서 전체 빌드에 성공했다.

### 운영 스택 갱신

배포 대상 계정과 ap-northeast-2/seoul-sari-kr 스택을 확인한다.
기존 DB 비밀번호와 API 키는 의도하지 않게 변경하지 않는다.

SAM 변경 세트에서 기존 RDS, VPC, 데이터 버킷의 교체 여부를 확인한다.
새로운 유료 상시 인프라는 별도 승인 없이 생성하지 않는다.

서울 시연에는 12월 7일 서울 RDS·API·지도로 대조한 방범시설 발행본을 포함한다.
시연 배포의 기존 SAM 파라미터에 다음 공개 승인을 명시한다. `ApprovedSafetyReleaseSha256`은 적재용이며,
이미 적재한 발행본을 공개하기 위해 데이터를 다시 적재할 필요는 없다. [팀의 시연 결정](https://github.com/danielcho02/seoul-sari/pull/135#issuecomment-7483250621)

```text
PublicSafetyReleaseSha256=cf1091064f1dad3912ca57af91e4979c30e7252feb4c9ae4c6cd042f49118073
```

화면과 시연 설명에 CCTV·비상벨 분포를 반영한 대리지표이며, 같은 시설 5곳의 실제 위치를
독립 자료로 대조하는 검증은 아직 완료되지 않았다고 밝힌다. [#88 후속 검증](https://github.com/danielcho02/seoul-sari/issues/88)
공개 설정에서 지도 핀·동별 집계·좌표가 있는 건물의 반경 600m 집계·안심 순위의 대표 사례를 같은 발행본과 대조한다.
지역·건물 API별로 워밍업을 제외한 50회, 동시 요청 5개 이하로 측정하고 각각 p95 800ms·1,000ms 이하인지
후보 Git SHA, 발행 해시와 함께 #135에 기록한다.

공개 해시의 기본값은 빈 문자열이다. 미설정이거나 최신 발행본과 다르면 API는 안심 정보를 결측으로
반환한다. 안심 중요도만 100인 추천은 `fallback_unavailable`과 기본 순위를 제공하며 시설 지도는
`cctv`와 `bell`을 모두 `null`로 반환한다.

기존 마이그레이션 순서와 파일 해시를 유지한다.

이번 통합 배포에서는 권한 마이그레이션을
202612071950_safety_release_read.sql로 정렬한 뒤 적용했다.
기존 202612051930_rent_model_release.sql보다 뒤에 위치한다.

이전 이름의 권한 마이그레이션을 이미 적용한 환경에서는
마이그레이션 이력을 임의로 변경하지 말고 별도로 전환 방안을 검토한다.

배포 후 MigrateFunction을 호출하고 FunctionError가 없는지 확인한다.
권한 적용과 /health, /health/db 검증이 완료된 뒤 데이터를 발행한다.
새 배포에서는 가능하면 아래 기존 스택 절차처럼 마이그레이션을
API 전환보다 먼저 적용한다.

### 운영 데이터 발행 및 복구 순서

1. 행정동 및 법정동 매핑
2. 전월세 계약 원본, 전환율, 생활시설 및 버스정류소
3. 시세 통계와 동 접근성 점수
4. GIS 제외 건물 발행본
5. 예상 월세 모델 발행본
6. 안전시설 원천과 승인본
7. 추천 API 및 프런트 검증

주요 운영 발행본:

| 대상 | S3 경로 |
|---|---|
| 건물 | derived/building-v1/2026-12-07 |
| 월세 모델 | derived/rent-model/2026-12-05 |
| CCTV | raw/safety-cctv/2026-12-01 |
| 안전비상벨 | raw/safety-bell/2026-12-01 |
| 안전 승인본 | raw/safety-release/2026-12-07 |

건물 발행본 SHA-256:
fbeb9bc6087961253aeedcdea32829defdf118a48e18ab8a893a69b27300f7cb

월세 모델 발행본 SHA-256:
ecc1bf51e0f22ffa5057134739c27b1a58395bc103e8724c1d2a595259b90d4a

건물·모델 발행에는 기존 LoadFunction의 IAM 직접 호출 경로를
사용한다. 건물 적재의 동 점수 수치 오차 허용은 검증용 참조 파일과
기존 허용 조건이 충족될 때만 사용한다.

안전 승인본은 manifest와 참조 파일 전체를 보관한다.
모든 원본 파일을 먼저 업로드하고 manifest를 마지막에 발행한다.

### 2026-12-07 통합 검증 결과

- 전월세 계약 858,942건, 계약월별 로컬/AWS 대조 26/26 일치.
- 건물 11,066건, 아파트 좌표 1,859/3,130건(59.39%).
- 예상 월세 모델 예측 61,870행.
- CCTV 32,683개, 안전비상벨 21,065개, 동별 안전 점수 427행.
- P1~P3 반환 건물 112/112건 학습 모델 적용.
- 동별 안전시설 표본 10/10, 건물 기준 표본 1/1 일치.
- 행정동 경계 내 지도 시설 개소 수 DB/API 일치.
- 지역 추천 p95 279.64ms, 건물 추천 p95 296.82ms.
- 성능 측정은 API별 50회, 동시 요청 1개, 안전 가중치 100,
  워밍업 제외이며 건물 좌표 기준 집계 성능은 별도 미측정.
- 백엔드 pytest 1,522 passed, 2 skipped.
- Ruff, Ruff Format, CI 범위 Pyright 통과.
- 프런트 전체 테스트 최초 실패 1건, 해당 파일 재검증 통과.
- SAM 빌드·배포 및 프런트 빌드 성공.

GIS 제외에 따른 좌표 매칭률 감소는 팀원 동의를 받았다.
다만 기존 실제 건물 기준 50m 이내 95/100 정확도 기준은 미확정이다.
좌표가 없는 건물은 동 기준 정보를 제공한다.

안전시설은 범죄 발생 통계가 아닌 방범시설 분포 대리지표다.
원천 간 일치 검증과 실제 시설 위치의 독립 검증은 구분한다.

### 데이터 공유 및 재구축 검증

최종 공유본은 팀 비공개 공유 폴더에 전달한다.

- 스냅샷 21개 및 별도 예상 월세 모델 발행본
- 개별 스냅샷 파일 4,833개 SHA-256 검증 통과
- 별도 로컬 DB에 전체 덤프 복원 성공
- 23개 테이블 행 수 및 주요 메타데이터 일치
- load_unit 43개, schema_migrations 18개

공유 ZIP에 보관된 초기 통근 스냅샷과 최상위 운영 JSON의
버전 차이에 주의한다. 실제 운영 복구에는 최신 S3 리비전을 사용한다.

서울 리전에서 신규 AWS 환경 구축 및 실데이터 적재를 수행했다.
최종 통합본에 대한 두 번째 신규 AWS 스택 구축과 S3 원본만을
이용한 전체 재적재 리허설은 별도로 수행하지 않았다.

#97의 수락 범위를 기존 AWS 구축 증거와 독립 DB 복원 검증으로
대체할지는 팀 합의가 필요하다.

### 비용 관리

시연에 사용하지 않는 동안 RDS를 정지한다.
RDS 정지 중에는 DB 기반 추천 API를 사용할 수 없다.
자동 수집 일정은 검증 및 승인 전까지 활성화하지 않는다.

기존 미국 리전 Learner Lab의 정리와 현재 서울 리전 운영 계정의
관리를 구분한다. 서로 다른 계정의 자원을 삭제하지 않도록 확인한다.

---

## 기존 Learner Lab 및 공통 배포 절차 (참고)


CI는 배포하지 않는다. Learner Lab 자격 증명이 세션마다 바뀌기 때문이다. 아래 순서를 로컬에서 실행한다. 목표: 처음 하는 팀원이 30분 안에 끝낸다.

명령은 bash(Git Bash) 기준이다. PowerShell에서 다른 곳은 따로 적었다.

## 0. 한 번만: 도구 설치

| 도구 | 확인 명령 |
|---|---|
| AWS CLI v2 | `aws --version` |
| AWS SAM CLI | `sam --version` |
| uv | `uv --version` |
| Node 24 | `node --version` |

## 1. 자격 증명 (랩을 시작할 때마다)

1. Learner Lab에서 **Start Lab** → 불이 초록색이 되면 **AWS Details** → **AWS CLI: Show**.
2. 보이는 세 줄(`aws_access_key_id`, `aws_secret_access_key`, `aws_session_token`)을 `~/.aws/credentials`의 `[default]`에 붙여 넣는다. 저장소에는 절대 넣지 않는다.
3. 확인:

```bash
aws sts get-caller-identity
```

## 2. API·DB·버킷 배포

기존 스택은 아래 [기존 스택 재배포](#기존-스택-재배포) 절차를 따른다.
대표점 불일치가 나오면 8장의 분리된 환경 전환 절차를 따른다.

새로 clone한 환경에는 Git 관리 대상이 아닌 다음 통근 가공 파일이 없다.

- `backend/data/derived/commute_graph_v1.json`
- `backend/data/derived/dong_station_walk_v1.json`

최초 전체 빌드 전에 8장 "운영용 통근 데이터 스냅샷 복구" 절차에 따라
기존 데이터 버킷에서 두 파일과 manifest를 내려받아 복구한다.

새 스택을 생성하는 경우에는 복구 후 전체 빌드를 진행하고,
DB 대표점 검증은 마이그레이션과 실데이터 적재 이후 수행한다.
기존 스택을 갱신하는 경우에는 배포 전에 대상 DB와 대표점 일치 여부를 확인한다.

전체 빌드는 `python infra/build_lambda.py`를 사용한다.
이 명령은 Lambda 소스를 새로 준비한 뒤 `sam build --no-cached`를 실행한다.
준비 단계 없이 `sam build`만 실행하지 않는다.

`.env`에 `DB_MASTER_PASSWORD`, `SARI_API_DB_PASSWORD`, `SARI_LOADER_DB_PASSWORD`(영문·숫자 12자 이상)를 채운 뒤:

```bash
cd infra
env_get() { grep -m1 "^$1=" ../.env | cut -d= -f2- | tr -d '\r'; }
python build_lambda.py &&
sam deploy --parameter-overrides "DbMasterPassword=$(env_get DB_MASTER_PASSWORD)" "ApiDbPassword=$(env_get SARI_API_DB_PASSWORD)" "LoaderDbPassword=$(env_get SARI_LOADER_DB_PASSWORD)"
```

- `.env` 전체를 셸에 불러오지 않고 비밀번호 세 줄만 읽는다(CRLF 줄 끝의 `\r`도 지운다).
- 한국어 Windows에서 SAM이 `UnicodeDecodeError: 'cp949'`로 멈추면 `export PYTHONUTF8=1` 후 다시 실행한다.

- RDS 생성 때문에 첫 배포는 10~15분 걸린다. RDS는 켜져 있는 동안 과금된다(`docs/plan.md` 8장). 안 쓰는 주에는 `aws rds stop-db-instance --db-instance-identifier <id>`로 멈춘다(7일 뒤 자동으로 켜진다).
- 첫 배포 뒤에는 **스냅샷 업로드와 수집 일정 활성화 전에** 마이그레이션 Lambda를 부른다. 기존 스택에서 DB 비밀번호를 바꿨다면 스택 갱신 뒤 이 Lambda를 다시 호출해 DB 사용자에게 새 비밀번호를 적용한다. RDS는 밖에서 접속할 수 없다.

```bash
aws lambda invoke --function-name <MigrateFunctionName> out.json && cat out.json
```

`{"applied": [...], "login_roles": ["sari_api", "sari_loader"]}`가 나오면 `curl -s <ApiUrl>/health/db`가 PostGIS 버전을 돌려준다.

- 기본 스택 이름 `seoul-sari`와 리전 `us-east-1`은 `infra/samconfig.toml`에 있다. 배포 대상은 `--stack-name`과 `--region`으로 지정하고, 템플릿 파라미터는 `--parameter-overrides`로 전달한다. 같은 계정에 검증용 스택을 만들 때는 10장의 배포 명령을 사용한다.
- 기본값은 S3 정적 웹사이트(HTTP)다(D7). CloudFront(HTTPS)는 `docs/env-check.md` ①이 통과한 뒤 `sam deploy --parameter-overrides EnableCloudFront=true`로 켠다. 한 번 켰으면 이후 배포에도 같은 값을 준다.
- 적재 Lambda 동시 실행 예약은 기본 꺼짐(`LoaderReservedConcurrency=off`)이다. 계정 한도가 10이면 AWS가 함수별 예약을 하나도 받지 않아(`decreases account's UnreservedConcurrentExecution below its minimum value of [10]`) 예약을 걸면 배포가 롤백되기 때문이다. 그래서 기본 배포에서 적재 직렬은 **사람이 지키는 통제**다. 순서와 방법은 5장. `aws lambda get-account-settings --query "AccountLimit.ConcurrentExecutions"`가 10보다 크면 `LoaderReservedConcurrency=1`을 덧붙여 AWS가 직렬을 보장하게 할 수 있다.
- 알람을 메일로 받으려면 `AlarmEmail=<주소>`를 덧붙이고, 배포 뒤 온 구독 확인 메일의 링크를 누른다. 비우면 알람은 콘솔 전용이다(5장).
- 데이터 버킷 이름은 `<스택 이름>-data-<계정 ID>`로 고정이다(적재 Lambda가 이 이름의 이벤트만 받는다). 버킷 이름은 63자까지라 **스택 이름은 `^[a-z0-9-]{1,45}$`**(소문자·숫자·하이픈 45자 이내)여야 한다. CloudFormation `Rules`는 스택 이름을 정규식·길이로 검사할 수 없어 템플릿에서 막지 못한다. 어기면 버킷 생성에서 실패한다.
- 버킷은 `Retain`이라 스택을 지워도 남고 이름을 계속 쥔다. 그래서 스택을 지운 뒤 다시 만들 때는(아래 `ROLLBACK_COMPLETE`, 4장의 시점 복원·전부 지우기) 반드시 "남은 데이터 버킷으로 다시 배포"(4장)를 따른다. 그냥 배포하면 `already exists`로 실패한다. 원본의 기준이므로 버킷을 지우지 않는다.
- 로컬 프런트(5173)에서 배포된 API를 부르려면 개발 스택에만 `DevOrigin=http://localhost:5173`을 준다.
- 실패하면 `aws cloudformation describe-stack-events --stack-name seoul-sari --max-items 10`으로 원인을 본다. `ROLLBACK_COMPLETE` 상태면 스택을 지우고 다시 배포한다. 첫 생성이 롤백돼도 데이터 버킷은 남으므로, `aws s3api head-bucket --bucket seoul-sari-data-<계정 ID>`가 성공하면 4장 "남은 데이터 버킷으로 다시 배포"로 배포한다.

출력값 `ApiUrl`, `SiteUrl`, `SiteBucketName`, `DataBucketName`, `LoadFunctionName`, `LoadDlqUrl`, `CollectFunctionName`(CloudFront를 켰으면 `DistributionId`도)을 메모한다. 다시 보려면:

```bash
aws cloudformation describe-stacks --stack-name seoul-sari --query "Stacks[0].Outputs" --output table
```

확인:

```bash
curl -s <ApiUrl>/health
```

`{"status":"ok"}`가 나와야 한다. PowerShell 5.1에서 `curl`은 `Invoke-WebRequest`의 별칭이므로 `curl.exe -s <ApiUrl>/health`로 쓴다.

### 기존 스택 재배포

기존 스택을 갱신할 때는 새로 생성하는 배포와 구분한다.
DB 비밀번호, 서울 열린데이터 API 키, CloudFront 사용 여부, 수집 일정 등
기존 파라미터가 의도하지 않게 바뀌지 않도록 한다.

- 배포할 통근 스냅샷에 대해 8장의 `snapshot verify`를 실행한다.
- 기존 스택의 선행 릴리스까지 마이그레이션을 적용한 상태에서 진행한다.
  이번 릴리스의 테이블과 열 추가는 아래 절차로 **마이그레이션을 먼저 적용한 뒤**
  API·적재 Lambda가 포함된 변경 세트를 실행한다. 기존 전월세·생활시설
  적재기는 추가 열을 무시하고 계속 실행된다. 새 적재기는 이 열을 사용한다.
- 수집 일정 실행과 겹치지 않는 시간을 잡고 그동안 수동 수집과 manifest
  업로드, 적재 Lambda 직접 호출을 멈춘다. 이미 받은 적재는 완료 로그나
  DLQ를 확인한 뒤 전환한다. 배포 검증 후 업로드를 재개한다.

#### 기존 DB에 마이그레이션 먼저 적용

저장소 루트에서 실행한다. 같은 릴리스의 코드를 기존 스택의 수동
마이그레이션 Lambda에 먼저 넣는다. 스택 변경 세트는 이 호출이 성공한
뒤 실행한다. 사용 중인 AWS 계정과 스택 이름을 확인하고, 다른 스택은
`stack`과 `region`을 해당 값으로 바꾼다.

```bash
(
  set -euo pipefail
  stack=seoul-sari
  region=us-east-1
  export AWS_PAGER=""
  fn=$(aws cloudformation describe-stack-resource --region "$region" \
    --stack-name "$stack" --logical-resource-id MigrateFunction \
    --query StackResourceDetail.PhysicalResourceId --output text)
  test -n "$fn"
  test "$fn" != None

  python infra/build_lambda.py --common-function MigrateFunction
  partial=infra/.aws-sam/partial/MigrateFunction
  python -c 'import shutil, sys; shutil.make_archive(sys.argv[1] + "/migration", "zip", sys.argv[1] + "/MigrateFunction")' "$partial"
  revision=$(aws lambda get-function-configuration --region "$region" \
    --function-name "$fn" --query RevisionId --output text)
  code_sha=$(aws lambda update-function-code --region "$region" \
    --function-name "$fn" --revision-id "$revision" \
    --zip-file "fileb://$partial/migration.zip" --query CodeSha256 --output text)
  test -n "$code_sha"
  test "$code_sha" != None
  aws lambda wait function-updated --region "$region" --function-name "$fn"
  test "$code_sha" = "$(aws lambda get-function-configuration --region "$region" \
    --function-name "$fn" --query CodeSha256 --output text)"
  outcome=$(aws lambda invoke --region "$region" --function-name "$fn" \
    --cli-read-timeout 150 --query '[StatusCode, FunctionError]' --output text \
    "$partial/migration-result.json")
  cat "$partial/migration-result.json"
  test "$outcome" = "$(printf '200\tNone')"
  python -c 'import json, sys; r=json.load(open(sys.argv[1], encoding="utf-8")); sys.exit(not (isinstance(r.get("applied"), list) and r.get("login_roles") == ["sari_api", "sari_loader"]))' "$partial/migration-result.json"
)
```

종료 코드가 0일 때만 스택 갱신을 진행한다. `applied`가 빈 배열이면
이 릴리스의 SQL 파일이 이미 적용되고 파일 해시도 기존 기록과 일치한
상태다. 마이그레이션이나 Lambda 갱신이 실패하면 현재 API·적재기를
사용하면서 오류를 해결하고 위 단계를 재실행한다. DB가 갱신된 뒤
스택 배포가 롤백되면 롤백된 Lambda에서 마이그레이션을 호출하기 전에
이 릴리스의 마이그레이션 패키지를 다시 설치한다.

명령 동작은 [Lambda 코드 갱신](https://docs.aws.amazon.com/cli/latest/reference/lambda/update-function-code.html)과
[동기 호출](https://docs.aws.amazon.com/lambda/latest/dg/invocation-sync.html)을 참조한다.

#### 변경 세트 생성 및 적용

- 저장소 루트에서 `python infra/build_lambda.py`로 전체 패키지를 새로 빌드한다.
- 배포 전에 현재 스택 상태와 파라미터 이름을 확인한다.
- `infra` 폴더에서 `sam deploy --no-execute-changeset`으로 변경 세트를 먼저 생성한다.
- 변경 세트의 리소스 변경 내용과 파라미터 변경 여부를 확인한다.
- 기존 파라미터를 유지하는 갱신이면 CloudFormation 변경 세트에서
  기존 파라미터에 `UsePreviousValue=true`를 명시한다.
- NoEcho 파라미터의 마스킹된 표시값만으로 기존 값이 유지되는지
  판단하지 않는다. 마스킹된 문자열을 실제 파라미터 값으로 전달하지 않는다.
- 의도하지 않은 RDS, VPC, 데이터 버킷 교체가 없는지 확인한 뒤
  변경 세트를 실행한다.

변경 세트 확인:

```bash
aws cloudformation describe-change-set \
    --stack-name seoul-sari \
    --change-set-name <ChangeSetName>
```

검토한 변경 세트만 실행한다.

```bash
aws cloudformation execute-change-set \
    --stack-name seoul-sari \
    --change-set-name <ChangeSetName>

aws cloudformation wait stack-update-complete \
    --stack-name seoul-sari
```

배포 후 다음 항목을 확인한다.

- 스택 상태가 `UPDATE_COMPLETE`인지 확인한다.
- 갱신 대상 Lambda의 상태가 `Active`이고 마지막 갱신이
  `Successful`인지 확인한다.
- `/health`와 `/health/db`가 HTTP 200을 반환하는지 확인한다.
- 기존 RDS 인스턴스와 데이터 버킷이 유지되는지 확인한다.
- S3의 `raw/` 및 `/manifest.json` 이벤트 필터와
  적재 Lambda 연결이 유지되는지 확인한다.

실제 갱신 및 검증 결과는
`docs/eval/aws-integration-check.md`를 참조한다.

## 3. 프런트 배포

```bash
cd frontend
npm ci
VITE_API_BASE_URL=<ApiUrl> npm run build
aws s3 sync dist s3://<SiteBucketName> --delete
```

PowerShell에서는 `VITE_API_BASE_URL=… npm run build`가 동작하지 않는다(API 주소가 빈 채로 빌드되어 "API 연결 실패"가 난다). 환경변수를 먼저 설정한다.

```powershell
cd frontend
npm ci
$env:VITE_API_BASE_URL = "<ApiUrl>"; npm run build; Remove-Item Env:VITE_API_BASE_URL
aws s3 sync dist s3://<SiteBucketName> --delete
```

`VITE_API_BASE_URL`을 주면 실제 API로 빌드된다(`frontend/src/api/config.ts`). `VITE_API_MODE`는 비우거나 `live`로 둔다. 다른 값(오타)이면 빌드가 멈춘다. 배포본 화면 위에 "예시 데이터"가 보이면 목업으로 빌드된 것이니 다시 빌드한다.

### 결과 지도와 카카오 SDK 설정

결과 지도는 기본적으로 자체 SVG 지도를 사용한다.
SVG 지도는 지하철 노선, 추천 통근 경로, 목적지 및 건물 핀을 표시한다.

`KAKAO_JS_KEY`를 설정하면 결과 지도 종류와 관계없이 카카오 장소 검색과
건물 주소 지오코딩을 사용할 수 있다.

- `VITE_MAP_PROVIDER=svg` 또는 미설정: 자체 SVG 결과 지도
- `VITE_MAP_PROVIDER=kakao`: 카카오 결과 지도(JS 키 필요)

카카오 결과 지도는 자체 SVG 지도의 통근 경로 강조 및 단계별 확대 기능을
제공하지 않는다. 현재 배포 환경에서는 `svg`를 사용한다.
일부 통근 경로가 표시되지 않는 현상이 확인되었으며,
최종 시연 환경의 지도 종류는 팀 협의를 통해 결정한다.

카카오 지오코딩 결과는 기존 데이터 규칙에 따라 브라우저 메모리에서
지도 표시에만 사용하고 DB, 브라우저 저장소, 로그에 저장하지 않는다.
JavaScript 키만 프런트에 포함하며 REST API 키는 포함하지 않는다.

CloudFront를 켰으면 캐시를 비운다.

```bash
aws cloudfront create-invalidation --distribution-id <DistributionId> --paths "/*"
```

`<SiteUrl>`을 열어 "API 정상"이 보이고 브라우저 콘솔에 CORS 오류가 없으면 끝이다.

## 4. 되돌리기

- 코드: 이전 패키지의 통근 파일과 DB 대표점이 같고 스키마가 이전 코드와 호환되면 기존 스택에서 아래 절차대로 API·적재기·프런트를 함께 되돌린다. 대표점이 바뀌었거나 스키마가 호환되지 않으면 8장 절차대로 이전 사이트·API·DB가 함께 있는 환경으로 연결을 되돌린다.
- DB 스키마: 마이그레이션은 **전진 전용**이다(되돌림 파일이 없고, 적용한 파일은 고치지 않는다 — 고치면 적용기가 sha256 불일치로 멈춘다). 되돌릴 때는 반대 작업을 하는 새 마이그레이션 파일을 추가하고 마이그레이션 Lambda를 다시 부른다.
- DB 데이터: 원본은 S3 `raw/`에 남는다. 같은 원본으로 실패한 적재를 재시도할 수 있다. 최신 수집일을 확인하는 전월세·심평원 데이터는 오래된 원본을 바로 올려도 최신 데이터를 대체할 수 없다. 원천을 다시 수집해 정정하거나 이전 DB를 별도 환경에 복원하고 검증한 뒤 전환한다.
- 최후 수단(스키마·데이터가 함께 망가진 경우): RDS 자동 백업(보존 1일)으로 시점 복원한다. 새 인스턴스로 복원되므로 `aws rds restore-db-instance-to-point-in-time --source-db-instance-identifier <DB 식별자> --target-db-instance-identifier <DB 식별자>-restore --restore-time <UTC 시각>` 뒤 스택을 지우고 새로 배포하는 편이 단순하다(새 배포는 아래 "남은 데이터 버킷으로 다시 배포"를 따른다). 복원은 수십 분 걸리고 그동안 과금된다.
- 마이그레이션 순서: 병렬 PR 때문에 "이미 적용한 최신 파일보다 앞 순서" 파일이 생기면 적용기가 거부한다. 공유 DB에서는 병합 순서를 맞춰 다시 적용하고, 로컬 개발 DB에서만 `SARI_ALLOW_UNORDERED_MIGRATIONS=1`로 허용한다.
- 전부 지우기: `aws s3 rm s3://<SiteBucketName> --recursive` 후 `sam delete --stack-name seoul-sari`. 버킷이 비어 있지 않으면 스택 삭제가 실패한다. 데이터 버킷(`DataBucketName`)은 원본 보관용이라 `Retain`이다. 스택을 지워도 남는다. 다시 만들 때는 아래 절을 따른다.

### 기존 스택에서 코드 되돌리기

현재 DB에 적용한 SQL과 현재 릴리스의 생활편의 점수 계산 모듈을 보존한다.
마이그레이션은 적용했던 파일의 이름과 내용을 검사한다. 생활편의 점수
모듈은 같은 DB에서 심평원 시설과 기존 상가 시설이 중복 집계되지 않게
하며, 동과 건물 재계산에 같은 기준을 적용한다.

```bash
rollback_commit='<이전코드커밋>'
deployed_commit='<현재DB에적용한활성릴리스커밋>'
git worktree add --detach ../seoul-sari-rollback "$rollback_commit"
cd ../seoul-sari-rollback
git restore --source "$deployed_commit" -- backend/sari/db/migrations backend/sari/scores.py
```

이 작업 트리의 이전 API·적재 코드에 복원한 SQL과 점수 계산 모듈을 포함해 패키징한다.
배포 뒤 건물 재적재나 동 점수 갱신에도 이 작업 트리를 사용한다.
통근 파일 검증에는 현재 릴리스 작업 트리의 `snapshot --root <데이터루트> verify`를
사용한다. `<데이터루트>`는 롤백 패키지에 넣을 통근 파일 쌍의 `derived/` 상위 경로다.
2장의 마이그레이션 선행 절차에서 현재 DB에 적용한 SQL 목록이 그대로
포함된 마이그레이션 패키지를 사용한다. 이전 릴리스에 단독 빌드 도구가
없으면 그 패키지는 현재 릴리스 작업 트리에서 만들고, 전체 API·적재
패키지는 위 롤백 작업 트리에서 그 릴리스의 빌드 명령으로 만든다.
`applied: []`와 두 로그인 역할이 확인되면 기존 파라미터를 점검하고
변경 세트를 실행한다. 전체 빌드의 마이그레이션 패키지에도 복원한 SQL
디렉터리가 포함됐는지 확인한 뒤 API 및 프런트 검증을 마친다.

### 남은 데이터 버킷으로 다시 배포

스택이 없어진 뒤(삭제·`ROLLBACK_COMPLETE`) 다시 만들 때 쓴다. 남은 버킷을 `ExistingDataBucket`으로 주면 스택은 버킷을 만들지 않고 그 이름을 적재 Lambda·버킷 정책·호출 권한·출력값에 쓴다.

```bash
sam deploy --parameter-overrides <2장의 비밀번호 세 개> ExistingDataBucket=seoul-sari-data-<계정 ID>
aws lambda invoke --function-name <MigrateFunctionName> out.json && cat out.json
# 호출에 FunctionError가 없고 성공 응답을 확인한 뒤 아래에서 S3 알림을 연결한다.
FN_ARN=$(aws lambda get-function --function-name <LoadFunctionName> --query Configuration.FunctionArn --output text)
aws s3api put-bucket-notification-configuration --bucket seoul-sari-data-<계정 ID> --notification-configuration "{\"LambdaFunctionConfigurations\":[{\"LambdaFunctionArn\":\"$FN_ARN\",\"Events\":[\"s3:ObjectCreated:*\"],\"Filter\":{\"Key\":{\"FilterRules\":[{\"Name\":\"prefix\",\"Value\":\"raw/\"},{\"Name\":\"suffix\",\"Value\":\"/manifest.json\"}]}}}]}"
aws s3api get-bucket-notification-configuration --bucket seoul-sari-data-<계정 ID>
```

- CloudFormation은 자기가 만들지 않은 버킷에 S3 알림을 붙이지 못한다(알림은 `AWS::S3::Bucket`의 속성이다). 커스텀 리소스는 Lambda 코드가 더 들고, 리소스 가져오기(`create-change-set --change-set-type IMPORT`)는 SAM CLI가 지원하지 않아 변환한 템플릿으로 따로 돌려야 하고 알림도 다음 배포에서야 붙는다. 그래서 알림 한 번을 손으로 붙인다.
- 위 명령은 버킷의 알림 설정 전체를 바꾼다. 남은 버킷의 알림은 지워진 옛 함수를 가리키므로 덮어써야 한다. 호출 권한(`LoadBucketPermission`)은 스택이 이미 만들었으므로 S3가 받아들인다.
- 이후 배포에도 `ExistingDataBucket`을 **매번 같은 값으로** 준다. 빼면 스택이 같은 이름의 버킷을 새로 만들려다 실패한다. 적재 Lambda를 바꾼 배포(함수가 교체돼 ARN이 바뀌면) 뒤에는 위 알림 명령을 다시 돌린다.

## 5. 원본 스냅샷 적재 (국내 PC → S3 → 적재 Lambda)

data.go.kr 자료와 손으로 받은 파일은 국내 PC에서 스냅샷(`data/raw/<출처>/<수집일>/`, 원본 + `manifest.json`)으로 만든 뒤 데이터 버킷의 같은 경로로 올린다. `raw/…/manifest.json`이 올라오는 순간 적재 Lambda(VPC 안, DB 사용자 `sari_loader`)가 그 폴더를 RDS에 넣는다. 로컬 배치 결과는 `derived/`에 두는데, 아직 적재기가 없어 이벤트도 걸지 않았다.

**`manifest.json`은 마지막에 올린다.** 먼저 올라가면 아직 없는 파일을 받으려다 실패한다.

Git Bash에서 `STACK`과 `REGION`에 적재 대상 스택 이름과 리전을 설정한다. 10장의 검증 환경이면 `STACK=seoul-sari-m1-verify`, `REGION=us-east-1`이다. 아래 명령은 같은 스택에서 데이터 버킷과 적재 Lambda 이름을 조회한다.

```bash
(
  set -euo pipefail
  : "${STACK:?적재 대상 스택 이름을 설정하세요}" "${REGION:?리전을 설정하세요}"
  SNAP=raw/seoul-rent/2026-10-19      # data/ 아래 실제 스냅샷 경로로 변경
  stack_output() {
    aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
      --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
  }
  BUCKET=$(stack_output DataBucketName)
  LOAD_FN=$(stack_output LoadFunctionName)
  if [[ -z "$BUCKET" || "$BUCKET" == None || -z "$LOAD_FN" || "$LOAD_FN" == None ]]; then
    exit 1
  fi
  aws s3 cp --region "$REGION" --recursive "data/$SNAP" "s3://$BUCKET/$SNAP" --exclude manifest.json
  aws s3 cp --region "$REGION" "data/$SNAP/manifest.json" "s3://$BUCKET/$SNAP/manifest.json"
  MSYS2_ARG_CONV_EXCL='/aws/lambda/' aws logs tail "/aws/lambda/$LOAD_FN" --region "$REGION" --follow
)
```

- 로그에 `받음: 파일 N개, …바이트, manifest 행 N` → 적재기 결과(행 수·교체·보류 단위) → `적재 끝`이 차례로 남는다.
- `ExistingDataBucket`으로 배포했다면 트리거(버킷 알림)가 CloudFormation 밖에 있다. 알림이 옛 함수를 가리키면 **조용히 실패한다**(Lambda 호출·알람·DLQ 모두 없음). 그래서 manifest를 올릴 때마다 몇 분 안에 `aws logs tail`에 `적재 끝`이 남는지 본다. 안 남으면 `aws s3api get-bucket-notification-configuration --bucket <DataBucketName>`의 `LambdaFunctionArn`과 `aws lambda get-function --function-name <LoadFunctionName> --query Configuration.FunctionArn`을 비교하고, 다르면 4장의 알림 명령을 다시 돌린다.
- 순서: `admdongkor` → `kikmix` → 나머지(`seoul-rent`, `sbiz_store`, `seoul_bus_stop`). S3 이벤트는 순서를 보장하지 않으므로 앞 적재의 `적재 끝`을 본 뒤 다음을 올린다. 스냅샷은 하나씩 올린다. 기본 배포(`LoaderReservedConcurrency=off`)에서는 이 순서가 유일한 직렬 통제다. 둘을 한꺼번에 올리면 `kikmix`가 `admdongkor`보다 먼저 돌 수 있다.
- **건물 후보(S6a)는 마지막이다.** 순서는 `admdongkor` → `kikmix` → `seoul-rent`·`sbiz_store`·`seoul_bus_stop` → 동 점수(`compute_dong_scores`, S3) → `python -m sari.data.buildings load`(단지 → 건물 → 역 도보·점수)다. `buildings load`는 `dong_score`가 모든 행정동에 없으면 아무것도 쓰기 전에 멈춘다. 행정동이나 `kikmix`를 다시 적재한 뒤에는 건물도 다시 적재한다(건물의 행정동·후보 동이 새 매핑을 따르게).
  - 행정동 코드는 2026-07-01 기준으로 고정이라(데이터 규칙 3) 같은 기준일 스냅샷을 다시 넣으면 지워지는 동이 없고 건물은 막히지 않는다.
  - 기준일을 바꿔 동이 사라지는 경우에는 `adm_dong` 적재가 먼저 `ValueError("사라지는 행정동이 adm_beop_map에 남아 있다")`로 멈춘다. `adm_beop_map`·`rent_contract`·`rent_stats`·`building`·`building_dong`이 모두 `ON DELETE` 없이(NO ACTION) `adm_dong`을 가리키므로, 이 표들을 비우거나 새 기준으로 다시 만드는 작업이 필요하다. 이것은 일상 재적재가 아니라 기준일 변경 작업이므로 따로 계획한다(PR로 절차를 정한다).
  - 단지 목록(`apartments`)만 따로 적재하지 않는다. 아파트 건물이 있으면 `load_apartments`가 `stale_buildings`로 거부한다(건물 좌표가 예전 단지 기준으로 남는다). 늘 `buildings load`로 돌린다. 그 안에서 단지를 바꾼 뒤 건물 적재가 실패하거나 아파트가 보류되면 보고서의 `apartments_stale`이 `true`가 되고 `load`가 실패로 끝난다. 원인을 고친 뒤 `load`를 다시 돌린다.
  - 큰 실행(예: `--min-contracts 1`) 뒤 보통 적재가 유형별 급감 가드에 계속 보류되면, 원인을 확인한 뒤 한 번만 `--reset-high-water`를 붙여 최고 후보 수를 이번 값으로 다시 잡는다. 그 실행은 모든 건물 유형의 가드를 건너뛰므로 입력을 먼저 확인한다.
  - 마이그레이션 `202611031200`(역 도보의 `graph_sha256`을 `building_score`로 옮김)은 새 코드와 함께 적용한다. 예전 코드의 점수 계산은 이 스키마에서 실패한다. 잠금은 5초까지만 기다리고(`lock_timeout`), 넘으면 롤백되니 다시 실행한다.
  - **이 마이그레이션 직후 `buildings load`를 돌린다.** 그래프 버전을 알 수 없는 점수 행과 점수가 없는 건물의 역 도보 행을 지우므로, 다음 적재까지 그 건물들은 동 기준 값으로만 보인다.
  - 그 전에 적재한 아파트 건물 단위에는 단지 체크섬이 없어 `buildings report`의 `apartments_stale`이 `null`(알 수 없음)이다. 첫 `buildings load` 뒤 `false`가 된다. `true`만 낡은 것이다.
- 지하철 그래프 원천 4개(`seoul-station-master` 등)도 같은 규칙으로 보관한다. 적재 Lambda는 받지 않고 건너뛴다(그래프 파일은 로컬 `python -m sari.commute.build`).
- 적재는 멱등이다. 같은 스냅샷을 다시 넣으려면 `manifest.json`만 다시 올린다.
- 크기: 메모리 3008MB(`LoaderMemorySize`), `/tmp` 2048MB, 시간 제한 900초. 적재기마다 근거가 다르다.
  - 월세: S1b 측정(`docs/tdd/s1b-rent.tdd.md`). 계약월별 스트리밍 뒤 합성 96만 행 스냅샷 적재 최대 메모리 0.17GiB(약 174MB, 123.5초, 전에는 2.84GiB). 로컬 Windows의 peak working set이고 Lambda에서는 측정하지 않았다.
  - 상가(`sbiz_store`): **측정하지 않은 추정이다.** 파일을 통째로 읽어(`read_snapshot` → 디코드 → `StringIO`) 파일 크기의 약 4.6배를 한꺼번에 쓴다. 서울 상가 CSV가 250~300MB면 약 1.2~1.4GB에 런타임 부담이 더해진다. 3008MB는 이것을 덮으려는 값이다.
  - 첫 `sbiz_store` 적재 뒤 CloudWatch 로그의 `REPORT … Max Memory Used`를 보고 여기 적는다. 그 값이 확인되기 전에는 낮추지 않는다. 스냅샷은 `/tmp`를 444MB 넘게 쓴다. Learner Lab 안내서에는 Lambda 메모리·`/tmp` 한도가 없다(미확인). AWS 기본 한도는 메모리 128~10,240MB·`/tmp` 512~10,240MB·900초이고, 새 계정은 메모리 한도가 낮게 잡혀 있을 수 있다.
- 적재 Lambda는 버킷 이름이 스택의 데이터 버킷(`SARI_DATA_BUCKET`)이 아닌 이벤트를 받지 않고 실패한다. 트리거는 `raw/`로 시작하고 `/manifest.json`으로 끝나는 키뿐이다(`old_manifest.json`은 트리거되지 않는다).

### 로컬 전월세 API 수집

`sari.data.rent_collect`와 `sari.data.rent_backfill`이 사용하는 전월세 API의 공식 요청 주소는 `http://openapi.seoul.go.kr:8088`이다. 인증키가 URL 경로에 들어가고 응답도 평문이어서 전송 경로에서 키를 읽거나 거래 내용을 바꿀 수 있다. 두 수집기는 HTTP 요청을 기본 차단한다. [서울시 전월세 API 명세](https://data.seoul.go.kr/dataList/OA-21276/S/1/datasetView.do?tab=A)

수집 전용 키를 준비하고, 운영자가 관리하는 PC와 신뢰할 수 있는 네트워크에서만 실행한다. 공용 Wi-Fi나 전체 URL을 기록하는 프록시를 거치는 환경에서는 수집을 중단한다. 키는 `SEOUL_OPEN_API_KEY` 환경 변수로 주입한다. HTTP 전송을 허용하기로 했다면 해당 실행에만 `SARI_ALLOW_INSECURE_SEOUL_API=1`을 설정한다. CI·Lambda 설정이나 공유 `.env`에 이 허용값을 저장하지 않는다. 키가 로그에 남거나 노출되면 폐기하고 재발급한다.

백필은 모든 페이지를 한 번 더 조회해 최초 원문의 SHA-256과 비교한다. manifest의 `source_consistency=two_pass_checked_not_atomic`은 각 페이지의 두 응답이 일치했다는 뜻이다. 전체 페이지가 같은 시점의 원본인지 또는 전송 중 두 응답이 함께 변조됐는지는 이 검사로 판별할 수 없다.

페이지 한도에 도달했다면 같은 `--root`와 계약월 범위에서 `--max-pages`만 늘려 재개한다. API 페이지 변경으로 중단됐다면 같은 명령에 `--restart`를 붙인다. 기존 작업 폴더 전체가 `<root>/raw/.rent-backfill-abandoned/<출처>/<고유 ID>/`에 보관되고 첫 페이지부터 다시 수집한다. 해당 수집일에 이미 확정된 스냅샷이 있으면 명령이 종료된다.

`stage-contracts`에는 `<root>/raw/<manifest의 source>/<manifest의 collected>` 폴더를 전달한다. 건물 적재기는 여기에 기록된 경로로 원본을 다시 읽는다.

백필 수집에서는 `--workers`로 페이지 수집의 병렬 작업 수를 지정할 수
있다. 허용 범위는 1~4이며, 원본 페이지 순서 및 두 번째 조회를 통한
원문 비교 검사는 유지한다.

`seoul-rent-backfill-YYYY-MM-YYYY-MM` 스냅샷은 수집 원본과 manifest를
그대로 보관한다. API 페이지 경계에서 계약월의 완전성을 판별하므로
대상 계약월의 행만 임의로 추출하여 원본 페이지를 재구성하지 않는다.

일반 백필 스냅샷이 S3 이벤트로 적재되면 계약 데이터(`rent_contract`)를
교체하지만 시세 통계(`rent_stats`)는 갱신하지 않는다.

`collection_mode=monthly_refresh`인 스냅샷은 월간 갱신용이다.
수집일 기준 직전 3개 계약월을 다시 수집하고, 계약 데이터 교체와
시세 통계 갱신을 하나의 트랜잭션에서 수행한다.

계약월 검증, 행 수 급감 검사 또는 시세 통계 갱신에 실패하면
월간 갱신 트랜잭션 전체를 롤백한다.

일반 백필의 수집 경계 및 두 번째 조회 검사는 유지한다.
월간 갱신은 API 첫 페이지부터 확인한 종료된 최신 계약월을 허용하지만,
과거 방향의 계약월 경계와 전체 페이지 재조회 검사는 유지한다.

월간 스냅샷을 늦게 재처리하면 더 최근 수집본이 있는 계약월을 건너뛴다.
유효한 계약월 보정은 같은 트랜잭션의 통계에 반영하며, 기존 운영 통계 종료일을
하한으로 삼는다.

백필 적재 및 검증 순서:

1. manifest의 파일 목록, 행 수, SHA-256을 확인한다.
2. 원본 파일을 먼저 S3에 올린다.
3. S3 파일 목록 및 크기를 확인한 뒤 manifest를 마지막에 올린다.
4. CloudWatch에서 다운로드 및 계약 데이터 적재 결과를 확인한다.
5. 9장의 `verify_rent_contracts` 명령으로 계약월별 RDS 행 수와
   체크섬을 확인한다.
6. 통계 산출 기간에 필요한 모든 계약월을 적재한 뒤 9장의
   `refresh_rent_stats` 명령을 실행한다.
7. 추천 API 응답의 `meta.rent_period`와 추천 결과를 확인한다.

manifest의 행 수는 원본 페이지에 포함된 행 수다. 갱신 계약,
신규·갱신 빈 값, 중복 및 대상 계약월 밖의 행을 제외하므로
RDS의 정제된 계약 행 수와 반드시 같아야 하는 값은 아니다.

각 단계의 완료를 확인한 뒤 다음 단계로 넘어간다.
계약 적재와 시세 통계 갱신을 동시에 실행하지 않는다.

### 심평원 병원·약국 적재

전국 또는 서울 전체를 조회한 페이지 세트를 병원과 약국 각각 하나의 스냅샷으로 올린다.
유효한 서울 외 시설은 서울 집계와 정제 오류율에서 제외한다.
병·의원 집계에는 한방종합병원을 포함하고, 요양병원·조산원·보건기관·약국·한약방은 제외한다.
[심평원 요양종별 코드체계](https://www.hl7korea.or.kr/fhir/krcore/CodeSystem-hira-healthcare-organization-types.html)
페이지 번호와 시설 ID를 확인하고, 서울 25개 구마다 유효한 시설이 있는
스냅샷만 기존 생활시설 집계를 대체한다. 일부 구만 수집한 스냅샷은
적재에 실패한다. 같은 수집일의 이전 배포본으로 다시 확인하려면 원본
manifest를 재처리해 범위 검증 결과를 기록한다. 범위가 확인될 때까지
생활편의 점수는 기존 상가 원천을 사용한다.

### R-ONE 전월세전환율 적재 및 운영 반영

`rone-a_2024_00160`과 `rone-a_2024_00161`은
`rone_conversion_rate`에 통계표별 후보로 저장한다.

같은 통계표·계약월·면적 구간에는 더 최근 수집일의 값만 반영한다.

추천·평가·학습은 `conversion_rate`를 읽는다.
운영 원천은 팀 합의 후 `ApprovedRoneSource` 배포 파라미터로 지정한다.
기본값은 빈 문자열이며, 승인 전에는 후보 테이블에만 적재한다.

운영 반영 시 다음을 검사한다.

- 서울의 규모별 전환율 3개 구간이 모두 존재한다.
- 동일 기준월의 규모별 값은 같은 수집일의 자료다.
- 다른 통계표의 운영 값과 혼합하지 않는다.
- 기존 운영 값보다 오래된 수집본으로 교체하지 않는다.
- 신규 수집본에 포함되지 않은 기존 기준월은 유지한다.
- 동일한 값을 다시 반영해도 운영 결과가 변경되지 않는다.

이미 적재된 후보 전환율은 LoadFunction의 내부 명령
`publish_rone_rates`로 운영에 반영할 수 있다.
승인된 원천과 요청 원천이 일치해야 실행된다.
9장의 LoadFunction 호출 예시에서 페이로드를
`{"action":"publish_rone_rates","source":"rone-a_2024_00160"}`으로 바꾼다.
대상 스택의 `ApprovedRoneSource`와 일치하는지 먼저 확인한다.
호출 응답에 `FunctionError`가 없고 본문의 `status`가 `published`인지 확인한다.

수집 실패 시 기존 운영 전환율을 유지한다.
전환율의 기준월 및 오래된 값 사용 여부는 기존 API meta 정책을 따른다.

서로 다른 통계표로 운영 원천을 변경하는 절차는 별도 검토한다.
현재는 기존 운영 값을 자동으로 삭제하거나 다른 원천으로 덮어쓰지 않는다.

### 실패했을 때: DLQ와 알람

- 실패한 적재는 **재시도 없이** `LoadDlq`로 간다. 메시지에 원래 S3 이벤트(키)와 오류(`errorType`, `errorMessage`)가 들어 있다.

```bash
aws sqs receive-message --queue-url <LoadDlqUrl> --max-number-of-messages 10
```

- `LoadHeldError`·`RentHeldError`는 행 수가 직전보다 절반 넘게 줄어 **그 단위만** 교체하지 않은 것이다. 나머지 단위는 들어갔다. 원천을 확인하고 다시 수집한다.
- 원인을 고친 뒤 `manifest.json`을 다시 올려 재적재한다. 남은 실패를 모두 확인했으면 `aws sqs purge-queue --queue-url <LoadDlqUrl>`로 큐를 비운다(메시지가 영구히 지워진다).
- 알람은 셋이다. `LoadErrorsAlarm`·`CollectErrorsAlarm`은 Lambda 오류가 1건이라도 나면 울리고, `LoadDlqAlarm`은 큐에 메시지가 남아 있는 동안 계속 울린다. 수집이 실패하면 manifest가 없어 적재 알람은 울리지 않는다.
- **`AlarmEmail`을 비우고 배포하면(기본값) 알람은 콘솔 전용이다.** 상태만 `ALARM`으로 바뀌고 아무에게도 알리지 않는다. 그때는 적재·수집을 돌린 뒤 사람이 아래 명령이나 CloudWatch 콘솔로 직접 확인해야 한다.

```bash
aws cloudwatch describe-alarms --alarm-name-prefix seoul-sari --query "MetricAlarms[].[AlarmName,StateValue]" --output table
```

## 6. 수집 스케줄 (D7)

D7(A)에 따라 EventBridge Scheduler(ScheduleV2) 대신
EventBridge 규칙(SAM Type: Schedule)을 사용한다.

수집 Lambda는 VPC 밖에서 실행하며 기존 데이터 버킷에 원본을 저장한다.
별도의 IAM Role이나 NAT Gateway를 추가하지 않는다.

### 수집 일정

| 출처 | 한국 기준 실행 시각 | UTC cron | 활성화 파라미터 |
|---|---|---|---|
| 서울 전월세 | 매월 1일 06:00 | `cron(0 21 L * ? *)` | EnableSchedules |
| R-ONE | 매월 1일 06:30 | `cron(30 21 L * ? *)` | EnableRoneSchedule |

두 일정 모두 기본 비활성화 상태다.

### 수동 수집

일정을 활성화하기 전에 대상 스택 출력의 `CollectFunctionName`과 리전을
`COLLECT_FN`, `REGION`에 설정한다. Git Bash에서 아래 명령으로 수집 Lambda를
직접 호출한다. R-ONE을 수집하려면 페이로드의 `source`를 `rone`으로 바꾼다.

```bash
aws lambda invoke --region "${REGION:?리전을 설정하세요}" \
  --function-name "${COLLECT_FN:?대상 스택의 CollectFunctionName을 설정하세요}" \
  --cli-read-timeout 930 --cli-binary-format raw-in-base64-out \
  --payload '{"source":"seoul-rent"}' collect-result.json
```

호출 응답에 `FunctionError`가 없고 결과 파일의 `status`가 `collected`인지
확인한다. `manifest_key`의 적재 완료를 5장의 CloudWatch 로그에서 확인한다.

### 서울 전월세 수집

- 수집일 기준 직전 3개 종료된 계약월을 다시 수집한다.
- 기존 백필 수집기의 페이지 순서, 경계 및 원문 재조회 검사를 사용한다.
- 수집된 원본은 기존 백필 스냅샷 경로에 보관한다.
- manifest에 collection_mode=monthly_refresh를 기록한다.
- 적재 Lambda는 계약 데이터와 시세 통계를 함께 갱신한다.

자동 수집 활성화 전 확인 조건:

1. 수집 코드 및 관련 테스트 통과.
2. 서울시 API의 HTTPS 요청 성공 확인.
3. 수집 Lambda에 인증키 주입.
4. 수동 호출로 수집부터 적재까지 정상 실행 확인.
5. 실행시간, 메모리, 임시 저장공간 및 호출 한도 확인.

HTTPS를 쓸 수 없으면 5장의 HTTP 예외 조건을 충족하는 국내 관리 PC에서
월간 스냅샷을 만든다. 저장소의 `backend/`에서 아래 Git Bash 명령을 실행한다.
`SEOUL_OPEN_API_KEY`를 먼저 설정하고, `BUCKET`과 `REGION`에는 적재 대상
스택의 `DataBucketName` 출력과 리전을 지정한다.

```bash
(
  set -euo pipefail
  : "${BUCKET:?대상 스택의 DataBucketName을 설정하세요}" "${REGION:?리전을 설정하세요}"
  SARI_ALLOW_INSECURE_SEOUL_API=1 uv run --locked python -m sari.data.rent_backfill --monthly --root data
  read -r -p '수집 결과에 표시된 스냅샷 경로: ' SNAPSHOT
  AWS_DEFAULT_REGION="$REGION" uv run --locked python -m sari.jobs.collect_handler --bucket "$BUCKET" "$SNAPSHOT"
)
```

발행 명령은 원본을 먼저 올리고 월간 모드가 기록된 manifest를 마지막에
올린다. 5장의 적재 로그와 9장의 계약월 검증·추천 API에서 계약 및 시세
통계 갱신을 확인한다. 업로드 중 끊겼다면 수집부터 다시 시작할 필요 없이
같은 로컬 스냅샷으로 발행 명령만 다시 실행한다.
`EnableSchedules`는 비활성으로 유지하고, HTTP 허용값은 위 로컬 수집 명령에만 준다.

### R-ONE 전월세전환율 수집

- 승인된 단일 통계표의 월별 전환율을 수집한다.
- 최근 종료월을 포함해 총 27개 계약월 범위를 조회한다.
- 공표되지 않은 최근 월이 있다면 실제 반환된 마지막 기준월을 기록한다.
- 원본 행 수, 응답 상태 및 서울 규모별 전환율을 검증한다.
- 후보 적재 후 승인된 원천만 운영 테이블에 반영한다.

자동 수집 활성화 조건:

1. R-ONE 운영 원천 및 적용 범위에 대한 팀 합의.
2. ApprovedRoneSource 및 RoneApiKey 설정.
3. 수동 수집과 적재 성공 확인.
4. 기존 전환율 대체 및 API meta 동작 확인.

### S3 스냅샷 발행 및 실패 처리

원본의 SHA-256을 검증한 뒤 원본 파일을 먼저 올리고
manifest.json을 마지막에 발행한다.

이 발행 경로의 manifest에는 `s3_file_layout=sha256`이 기록된다. S3 원본은
같은 날짜 폴더의 `<SHA-256>-<원래 파일명>` 객체다. 적재기는 manifest에서
이 키를 찾고 원래 파일명으로 읽는다. 일반 백필과 기존 스냅샷의 원본 키도 읽을 수 있다.

manifest가 발행되기 전에 일부 PUT이 실패하면 같은 날 다시 수집해도 된다.
같은 원본 객체는 재사용하고 바뀐 원본은 다른 객체 키에 쓴다.
재시도 중에는 어느 실행의 기존 객체도 삭제하거나 덮어쓰지 않는다.
같은 날짜에 다른 manifest가 먼저 발행됐으면 조건부 PUT이 실패한다.
이때 이미 발행된 스냅샷이 그 날짜의 적재 대상이다.

수집 Lambda의 함수 오류 재시도 횟수는 0이다.
CollectErrorsAlarm, LoadErrorsAlarm 및 LoadDlq를 확인한다.

manifest가 이미 존재하면 재수집으로는 적재 이벤트가 다시 발생하지 않는다.
적재 실패 원인을 해결한 뒤 대상 스택의 `BUCKET`, `REGION`을 설정하고,
반환된 `manifest_key`를 입력해 S3에 게시된 manifest의 동일한 바이트를
다시 올린다. 로컬 manifest로 대체하면 원본 키가 달라질 수 있다.

```bash
(
  set -euo pipefail
  : "${BUCKET:?대상 스택의 DataBucketName을 설정하세요}" "${REGION:?리전을 설정하세요}"
  read -r -p '게시된 manifest_key: ' MANIFEST_KEY
  [[ "$MANIFEST_KEY" == raw/*/manifest.json ]] || exit 1
  tmp_manifest=$(mktemp)
  trap 'rm -f -- "$tmp_manifest"' EXIT
  aws s3 cp --region "$REGION" "s3://$BUCKET/$MANIFEST_KEY" "$tmp_manifest"
  aws s3 cp --region "$REGION" "$tmp_manifest" "s3://$BUCKET/$MANIFEST_KEY"
)
```

### 초기 실행 설정

- 수집 Lambda 메모리: 1024MB
- 임시 저장공간: 2048MB
- 최대 실행시간: 900초
- 전월세 페이지 동시 수집: 최대 4개
- 전월세 월간 수집 페이지 상한: 350개

위 값은 초기 설정이다.
실환경 수집 결과를 확인한 뒤 필요한 경우 조정한다.

### 실환경 검증 상태

- 서울시 API AWS 접근: 2026-12-02 환경 점검에서 타임아웃
- 서울시 API HTTPS 연결: 후속 접속 시도에서 정상 응답 미확보
- 서울 전월세 Lambda 자동 수집: 미검증, 비활성화 유지
- 국내 PC 수집 및 S3 이벤트 기반 적재: 기존 실환경 검증 완료
- R-ONE AWS API 접근: 정상 응답 확인
- R-ONE Lambda 자동 수집: 미검증
- AWS S3 조건부 쓰기 및 권한: 월간 수집 경로 기준 미검증
- 월간 자동 수집 전체 실행시간: 미측정

서울시 전월세 API는 현재 AWS 직접 수집에 사용할 수 있는
HTTPS 경로가 확보되지 않았으므로 국내 관리 PC에서 수집하고
S3를 통해 적재하는 기존 대체 경로를 유지한다.

이는 HTTPS 미지원 자체를 확정한 결과는 아니다.
HTTP 예외 허용 조건과 키 관리 정책은 5장을 따른다.

2026-12-05 EventBridge 설정 조회 결과 두 자동 수집
스케줄 모두 비활성 상태였다.

검증 및 승인 전까지 두 자동 수집 스케줄을 비활성화한다.

관련 검증 결과는 `eval/data-quality-followup.md`를 참조한다.

## 비용 메모

S0 스택은 요청이 없으면 거의 0원이다(Lambda·HTTP API·S3·CloudFront 모두 사용량 과금). RDS가 들어오는 S1a부터 상시 과금이 생긴다(`docs/plan.md` 8장). 수집·적재 부분은 CloudWatch 알람 3개(개당 월 약 $0.10)와 S3 보관 용량 정도다.


## 7. Windows PowerShell에서 SAM 빌드

프로젝트 루트에서 Python 3.12 가상환경을 만든다.

```powershell
uv venv --python 3.12 --seed .\infra\.venv
```

아래 블록으로 빌드한다. 기존 `.aws-sam/build.toml`을 읽는 중
`UnicodeDecodeError`가 발생하면 `$retryUnicodeDecodeError`를 `$true`로
바꾸고 같은 블록을 다시 실행한다. 재시도에서는 파일을 백업한 뒤 가상환경
경로를 적용한 상태로 빌드한다.

```powershell
$retryUnicodeDecodeError = $false
$originalPath = $env:Path
$venvScripts = (Resolve-Path .\infra\.venv\Scripts -ErrorAction Stop).Path

try {
    $env:Path = "$venvScripts;$originalPath"
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"

    if ($retryUnicodeDecodeError) {
        $buildMetadata = '.\infra\.aws-sam\build.toml'
        if (Test-Path -LiteralPath $buildMetadata -PathType Leaf) {
            $backupName = "build.toml.backup-$(Get-Date -Format 'yyyyMMdd-HHmmss-fff')"
            Rename-Item -LiteralPath $buildMetadata -NewName $backupName -ErrorAction Stop
        }
    }

    python --version
    python .\infra\build_lambda.py

    if ($LASTEXITCODE -ne 0) {
        throw "SAM 빌드 실패"
    }
} finally {
    $env:Path = $originalPath
}
```

SAM 빌드에는 원본 데이터, 인증 정보 및 로컬 검증 산출물이
포함되지 않아야 한다. 다만 8장에서 설명하는 통근 가공 JSON
두 개는 Lambda 실행에 필요하므로 포함한다.

`.lambda-src/api/`와 SAM의 ApiFunction·LoadFunction 빌드 결과에서
`data/derived/commute_graph_v1.json`과
`data/derived/dong_station_walk_v1.json`의 포함 여부와
원본 파일 대비 SHA-256 일치 여부를 확인한다.

`.lambda-src/common/`과 MigrateFunction·CollectFunction의 빌드 결과에는
위 두 파일이 포함되지 않아야 한다.
`data/raw/`, 원천 CSV·XLSX, `.env`, 로컬 가상환경은 포함하지 않는다.


## 8. 통근 데이터 Lambda 패키징

추천 API와 LoadFunction의 `refresh_dong_scores` 명령이 사용하는 통근 데이터는
로컬에서 생성한 다음 두 파일이다.

- `backend/data/derived/commute_graph_v1.json`
- `backend/data/derived/dong_station_walk_v1.json`

`infra/prepare_lambda_source.py`는 백엔드 코드와 requirements.txt를
통근 데이터가 필요한 Lambda용 패키지와 공통 패키지로 분리한다.

| 패키지 경로 | 대상 Lambda | 통근 데이터 |
|---|---|---|
| `.lambda-src/api/` | ApiFunction, LoadFunction | 포함 |
| `.lambda-src/common/` | MigrateFunction, CollectFunction | 미포함 |

통근 데이터는 `.lambda-src/api/data/derived/`에 복사한다.
복사 전 통근 그래프의 SHA-256과 도보 데이터에 기록된 그래프
SHA-256의 일치 여부를 검사하며, 복사 후 원본과 패키지 파일의
동일성을 검사한다.

전체 빌드는 저장소 루트에서 `python infra/build_lambda.py`로 실행한다.

개별 빌드는 `python infra/build_lambda.py --common-function MigrateFunction`과
같이 대상 Lambda의 논리 ID를 지정한다. MigrateFunction과 CollectFunction은
통근 데이터 없이 빌드할 수 있다. LoadFunction은 개별 빌드에도 두 파일이 필요하다.

개별 빌드 결과물은 `infra/.aws-sam/partial/`에 별도로 저장하며
전체 스택 배포에는 사용하지 않는다.
배포 전에는 반드시 전체 빌드를 다시 실행한다.

전체 빌드에서는 두 파일 중 하나라도 없으면 패키지 준비 단계에서 실패한다.
통근 데이터가 없는 환경에서는 공통 Lambda만 개별 빌드할 수 있다.
최초 전체 빌드 전에는 운영용 통근 가공 파일을 복구하거나 생성해야 한다.

### 운영용 통근 데이터 스냅샷 복구

운영용 통근 그래프와 행정동별 역 도보 데이터는 기존 데이터 버킷에 보관한다.
같은 날짜에 도보 데이터를 정정한 경우 `derived/revisions/<도보 SHA-256>/commute-v1/<스냅샷 날짜>/`를 사용한다.

스냅샷은 다음 세 파일로 구성한다.

- `commute_graph_v1.json`
- `dong_station_walk_v1.json`
- `manifest.json`

manifest에는 각 파일의 SHA-256, 가공 파일 생성일(base_date),
스냅샷 보관일(collected), 행정동 수(row_count)를 기록한다.

2026-12-01에 업로드한 운영용 리비전은 대표점 6개 보정이 반영된
`derived/revisions/d1c32dc81b54e3a77a6df1a1e5eb3fa09926aab6dedc55c69bd199f92291421d/commute-v1/2026-12-01/`이다.

[AWS 실환경 통합 검증](eval/aws-integration-check.md)은 11월 27~28일에 사용한 배포와 데이터의 기록이다.
새 패키지를 배포할 때는 배포 커밋, 통근 파일 해시, 적용한 마이그레이션과 실데이터 추천 확인 시각을 함께 기록한다.

저장소를 새로 clone한 환경에서는 AWS 자격 증명을 설정하고
DataBucketName 스택 출력값으로 데이터 버킷을 확인한 뒤,
운영 스냅샷을 다운로드한다.

다음은 Windows PowerShell 기준 복구 절차다.
저장소 루트에서 실행하며, AWS 프로필은 본인 환경에 맞게 지정한다.

```powershell
$profile = "cloudproject"

$bucket = aws cloudformation describe-stacks `
    --stack-name seoul-sari `
    --profile $profile `
    --region us-east-1 `
    --query "Stacks[0].Outputs[?OutputKey=='DataBucketName'].OutputValue | [0]" `
    --output text

$walkSha = "d1c32dc81b54e3a77a6df1a1e5eb3fa09926aab6dedc55c69bd199f92291421d"
$snap = "derived/revisions/$walkSha/commute-v1/2026-12-01"

aws s3 cp "s3://$bucket/$snap/" "backend/data/$snap/" `
    --recursive --profile $profile --region us-east-1
if ($LASTEXITCODE -ne 0) { throw "통근 스냅샷 다운로드 실패" }
if ((Get-FileHash "backend/data/$snap/dong_station_walk_v1.json" -Algorithm SHA256).Hash -ine $walkSha) {
    throw "운영 통근 리비전의 도보 파일 SHA-256 불일치"
}
```

다운로드가 성공하면 backend 폴더에서 통근 파일을 복구한다.

```powershell
cd backend
uv sync --locked
uv run --locked python -m sari.commute.snapshot restore "data/$snap"
if ($LASTEXITCODE -ne 0) { throw "통근 스냅샷 복구 실패" }
cd ..
```

기존 스택을 갱신하는 경우에는 전체 빌드 전에 `DATABASE_URL`에
배포 대상 DB의 읽기 전용 연결을 설정하고, 해당 DB에 접근할 수 있는
승인된 환경에서 다음 검증을 실행한다.

```powershell
cd backend
uv run --locked python -m sari.commute.snapshot --root data verify
if ($LASTEXITCODE -ne 0) { throw "배포 대상 DB의 대표점 검증 실패" }
cd ..
```

신규 스택은 통근 파일 복구 후 전체 빌드와 배포를 진행한다.
마이그레이션 및 실데이터 적재 이후 대상 DB의 대표점 일치 여부를
검증하고, 검증이 완료된 뒤 추천 API를 사용한다.

복구 시 manifest에 기록된 파일 해시와 그래프·도보 데이터의
해시 관계를 확인한다. 기존 운영 파일의 내용이 다르면
덮어쓰지 않고 실패한다.

`verify`는 `--root`를 지정하면 해당 디렉터리의 `derived/`를 검사한다.
인자를 생략하면 추천 API와 같은 환경변수와 기본 경로를 사용한다.

복구 후 Windows SAM 빌드 환경을 준비하고 전체 빌드를 실행한다.

통근 데이터 갱신 시에는 새로운 날짜의 스냅샷을 생성하고
JSON 파일 두 개를 먼저, manifest.json을 마지막에 업로드한다.
기존 스냅샷은 덮어쓰지 않는다.

통근 스냅샷은 Lambda 패키징용 가공 데이터이므로
RDS 적재 대상이 아니며 raw/ 적재 이벤트를 발생시키지 않는다.
CI 전용 합성 통근 데이터는 운영 스냅샷으로 저장하지 않는다.

### 대표점이 달라지는 릴리스 전환

활성 API가 읽는 통근 파일과 같은 환경의 DB 대표점은 한 쌍이다. 대표점이 바뀌는 릴리스는
별도 스택과 DB에서 준비하고, 기존 스택에서 API 파일과 DB 대표점을 차례로 교체하는 방식으로
전환하지 않는다. 새 스택의 자원과 비용을 승인받아 사용할 수 있을 때 다음 순서로 진행한다.

1. 현재 배포 커밋, 통근 스냅샷 키와 해시, API URL을 기록한다. 기존 API와 DB는 서비스 가능한 상태로 둔다.
2. 새 스택 이름으로 새 통근 파일을 패키징한다. 후보 스택에서만 `AllowRepPointChanges=true`를 설정한다. 별도 DB에 마이그레이션과 원본 적재를 완료한다. 데이터 공유가 필요하면 원본을 읽어서 후보 스택의 버킷으로 복사한다. 활성 스택의 버킷 알림은 기존 대상에 유지한다.
3. 후보 스택의 Loader에서 `refresh_dong_scores`를 실행한 뒤 후보 DB에 읽기 전용으로 연결해 `snapshot --root data verify`로 패키징할 파일 쌍을 검사한다. 해당 도보 파일 해시와 데이터 버전을 기록한다.
4. 후보 스택의 `AllowRepPointChanges`를 기본값 `false`로 돌린다. 후보 API에서 고정 입력으로 지역 추천과 건물 추천을 호출해 두 경로가 성공하고 예상한 데이터 기준을 사용하는지 확인한다. `/health/db`는 DB 연결만 점검한다.
5. 3장대로 후보 스택의 `ApiUrl`을 넣어 프런트를 빌드하고 후보 스택의 `SiteBucketName`에 배포한다. 후보 `SiteUrl`에서 브라우저로 지역·건물 추천을 호출해 CORS까지 확인한다. 이후 서비스 안내 주소를 후보 `SiteUrl`로 갱신한다. 문제가 생기면 안내 주소를 기존 `SiteUrl`로 되돌리고 기존 사이트·API·DB 조합을 사용한다.

`refresh_dong_scores`로 대표점을 옮기면 이전 반경에 기반한 동별 안심 점수가 같은
트랜잭션에서 지워진다. 방범시설과 승인 기록은 유지된다.

### 안심 점수 발행 승인

`ApprovedSafetyReleaseSha256`의 기본값은 빈 문자열이다. 이 설정에서는 원천과 승인
manifest 이벤트를 받아도 점수를 발행하지 않는다. 배포 담당은 팀이 해당 환경에 승인한
최종 `manifest.json` 파일 자체의 소문자 SHA-256을 설정한다. 서울 시연의 공개 대상과
독립 좌표 검증의 남은 범위는 위의 ‘운영 스택 갱신’을 따른다.
manifest는 `approval.json`과 참조 파일의 해시를 포함한다. 적재기는 설정과 같은 해시의
manifest만 처리한다. 출처 파일을 올린 뒤 일치하는 manifest 이벤트를 마지막에 보낸다.
이전에 대기 상태로 반환된 manifest는 설정 적용 후 해당 이벤트를 다시 처리한다.

이미 발행한 환경에서 대표점이 바뀌었거나 발행 이력이 이전 형식이라면, 현재 승인본을 다시
검토한 뒤 같은 절차로 재처리해 개소 수와 발행 이력을 기록한다.

API Lambda 환경변수:

| 환경변수 | 값 |
|---|---|
| SARI_COMMUTE_GRAPH | /var/task/data/derived/commute_graph_v1.json |
| SARI_DONG_WALK | /var/task/data/derived/dong_station_walk_v1.json |
| SARI_PUBLIC_SAFETY_RELEASE_SHA256 | SAM의 `PublicSafetyReleaseSha256` 값 |

통근 가공 파일은 API·적재 Lambda 패키지에 포함한다. 마이그레이션과 수집 Lambda에는 공통 패키지를 사용한다.

원천 API JSON, CSV, XLSX, 보완 스냅샷, 인증키 및 `.env`는 패키징하지 않는다. 기존 `data/` 전체 제외 방침에서 필요한 가공 JSON 두 개만 예외로 포함한다.

### 통근 그래프 재생성

backend 디렉터리에서 실행한다.

```powershell
uv run --locked python -m sari.commute.build `
    data/raw/seoul-station-master/2026-11-27 `
    data/raw/seoul-metro-coords/2026-11-27 `
    data/raw/seoul-metro-intervals/2026-11-27 `
    data/supplemented/raw/seoul-timetable/2026-11-27 `
    --national-timetable data/raw/national-rail-timetable/2026-11-27/national_rail_timetable.xlsx `
    --out data/derived/commute_graph_v1.json `
    --dong-walk
```

전국도시철도운행정보표준데이터(15013206)의 XLSX 원본은
223,425행이며, 데이터 기준일은 2022-04-27부터
2026-06-25까지 총 19개로 구성되어 있다.
2026-05-31 기준 자료는 184,385행이다.

manifest의 base_date는 원본에 포함된 가장 최근 기준일인
2026-06-25를 기록한다. 이는 모든 노선의 공통 기준일을
의미하지 않는다.

기존 XLSX 원본은 보존하며, 그래프 생성 시에는 manifest에
기록된 SHA-256을 검증한 원천 스냅샷을 사용한다.

실제 그래프 생성에 사용하는 대상 8개 노선의 평일 일반열차
원본은 26,659행이며, 기준일은 2022-04-30부터
2026-06-18까지 분포한다.

특히 우이신설선(2022-05-30)과 7호선(2022-04-30)의
전국 철도 원천 자료는 기준일이 오래되었으므로 통근시간
추정 정확도의 한계로 기록한다.

`DATABASE_URL`은 서비스 DB와 동일한 행정동 대표점을 가진 DB를 가리켜야 한다.

### 배포 검증 조건

- 그래프 생성 종료 코드 0, failures 및 gaps 없음.
- 두 가공 파일의 그래프 SHA256 및 행정동 대표점 일치.
- ApiFunction·LoadFunction 빌드 결과에 통근 가공 JSON 두 개 포함.
- 두 JSON 파일의 SHA-256이 로컬 원본과 일치.
- MigrateFunction·CollectFunction 빌드 결과에는 통근 가공 JSON 미포함.
- 원천 데이터 및 인증 정보 미포함.
- 배포된 추천 API에서 COMMUTE_DATA_UNAVAILABLE 오류가 발생하지 않는지 확인.

통근 데이터 원천 및 보정 정책은 `docs/tdd/s2b-station-graph.tdd.md`의 후속 5 항목을 참조한다.


## 9. 전월세 적재 검증 및 시세 통계 갱신

전월세 백필 적재 결과를 확인하고 시세 통계를 갱신하기 위해
적재 Lambda에 두 개의 내부 운영 명령을 제공한다.

| action | 입력 | 동작 |
|---|---|---|
| `verify_rent_contracts` | `month` (`YYYY-MM`) | 계약월별 RDS 행 수와 체크섬 확인 |
| `refresh_rent_stats` | `as_of` (`YYYY-MM-DD`) | 기준일에 따른 시세 통계 갱신 |

두 명령은 HTTP API가 아니라 AWS Lambda 직접 호출로 실행한다.
Lambda 호출 권한이 있는 운영자가 사용하며, 임의 SQL을 전달하는
기능은 제공하지 않는다. S3 이벤트와 내부 명령을 혼합하여 전달하지 않는다.

기존 S3 manifest 이벤트 기반 적재 방식은 유지한다.

### 계약월별 적재 결과 검증

`verify_rent_contracts`는 읽기 전용 트랜잭션에서 다음을 조회한다.

- 실제 `rent_contract`의 계약월별 행 수
- 정렬된 natural_key를 기준으로 계산한 MD5 체크섬
- 전체 계약 행 내용을 기준으로 계산한 SHA-256
- `load_unit`에 기록된 행 수, 체크섬, 원본 스냅샷 경로

실제 RDS 행 수와 MD5가 `load_unit` 기록과 일치하는지는
`matches_load_unit`으로 반환한다.

`content_sha256`은 재적재 전후 전체 행 내용의 동일성을 확인할
때 사용한다. MD5와 SHA-256은 서로 다른 검사 목적이며,
`matches_load_unit`만으로 SHA-256까지 일치했다고 판단하지 않는다.

검증 결과의 `status`는 다음과 같이 구분한다.

- `verified`: 실제 계약 데이터와 적재 기록의 행 수·체크섬이 일치한다.
- `missing_load_unit`: 해당 계약월의 적재 기록이 없다.
- `mismatch`: 실제 계약 데이터와 적재 기록이 일치하지 않는다.

`matches_load_unit`은 기존과 동일하게 일치 여부를 반환한다.

PowerShell에서 실행하는 예시:

```powershell
$loaderFunction = "<LoadFunctionName>"
$verifyDir = Join-Path $env:TEMP ("sari-verify-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $verifyDir | Out-Null

$payloadFile = Join-Path $verifyDir "verify-request.json"
$resultFile = Join-Path $verifyDir "verify-result.json"

$payload = @{
    action = "verify_rent_contracts"
    month = "2026-09"
}

[System.IO.File]::WriteAllText(
    $payloadFile,
    ($payload | ConvertTo-Json -Compress),
    [System.Text.UTF8Encoding]::new($false)
)

aws lambda invoke `
    --function-name $loaderFunction `
    --cli-binary-format raw-in-base64-out `
    --payload "fileb://$payloadFile" `
    $resultFile

Get-Content $resultFile -Raw -Encoding UTF8
```

공유 자격 증명의 별도 프로파일을 사용하는 경우 AWS CLI 명령에
`--profile <ProfileName>`을 지정한다. 리전은 배포된 스택의 리전과
일치해야 한다.

확인 조건:

- Lambda 호출 응답에 `FunctionError`가 없다.
- 결과의 `status`가 `verified`다.
- `row_count`가 해당 계약월의 예상 정제 행 수와 일치한다.
- `matches_load_unit`이 `true`다.
- `snapshot`이 적재한 원본 스냅샷과 일치한다.

멱등성 검증 시에는 동일 스냅샷의 manifest만 다시 올리고
CloudWatch에서 재적재 완료를 확인한 뒤 같은 명령을 다시 실행한다.
재적재 전후 `row_count`, `checksum`, `content_sha256`을 비교한다.

### 시세 통계 갱신

통계 계산에 필요한 계약월의 적재가 모두 완료된 뒤 실행한다.

기본 정책:

- 최근 2개월 제외
- 이전 12개월 통계 산출
- 신규 월세 계약 사용
- 최소 표본 수 30
- 행정동 → 자치구 → 서울 전체 순서로 대체
- 전체 유형 427개 행정동 × 3개 면적 구간 커버리지 검사

기존 계약 데이터 적재와 동시에 실행하지 않는다.

```powershell
$payloadFile = Join-Path $verifyDir "refresh-request.json"
$resultFile = Join-Path $verifyDir "refresh-result.json"

$payload = @{
    action = "refresh_rent_stats"
    as_of = "2026-11-28"
}

[System.IO.File]::WriteAllText(
    $payloadFile,
    ($payload | ConvertTo-Json -Compress),
    [System.Text.UTF8Encoding]::new($false)
)

aws lambda invoke `
    --function-name $loaderFunction `
    --cli-binary-format raw-in-base64-out `
    --payload "fileb://$payloadFile" `
    $resultFile

Get-Content $resultFile -Raw -Encoding UTF8
```

`as_of`는 원하는 통계 기준일로 변경한다.
예시 기준일인 2026-11-28의 통계 산출 기간은
2025-10-01~2026-09-30이다.

응답의 `status`, `period_start`, `period_end`, `levels`, `unmapped`를
확인한다. `levels`는 행정동·자치구·서울 전체 대체 수준별 통계 행 수다.

통계 기간의 계약월이 누락됐거나 매핑 누락 비율이 상한을 넘거나
전체 유형 통계 커버리지가 충족되지 않으면 통계 갱신은 실패하고
트랜잭션이 롤백된다.

Lambda 직접 호출 자체의 HTTP 상태 코드가 200이어도 함수 실행이
실패할 수 있으므로 호출 결과의 `FunctionError`와 실제 응답
본문을 함께 확인한다.

운영 통계가 이미 존재하면 요청한 통계 종료일이
기존 통계 종료일보다 오래된 경우 갱신을 거부한다.
동일 기간의 재계산과 최신 기간으로의 갱신은 허용한다.

검사는 기존 advisory lock을 획득한 트랜잭션 안에서
통계 재계산 전에 수행한다.

### 추천 API 확인

시세 통계 갱신 후 `POST /v1/recommendations/areas`를 호출한다.
기존 `backend/tests/s4_fixtures.py`의 P1~P3 조건을 재사용할 수 있다.

- HTTP 200, `success=true`
- `meta.rent_period`가 갱신한 통계 기간과 일치
- 반환된 추천 결과가 통근시간 및 예산 내 거래 비율 조건을 충족
- 전환율 및 동 점수 데이터가 없다면 해당 누락 상태를 확인

추천 후보가 없을 때의 정상적인 빈 응답과 서버 오류를 구분한다.
지역 추천 성공만으로 건물 추천이나 전체 API 성능 검증이
완료됐다고 판단하지 않는다.

실환경 검증 결과는 `docs/eval/aws-integration-check.md`에 기록한다.

## 10. 신규 환경 배포 재현성 검증

2026-12-02 별도 검증용 스택에서 신규 클론부터 지역 추천 API
실행까지 재현했다. 기존 운영 데이터와 인프라는 변경하지 않았다.

### 신규 환경 구축 순서

1. 신규 클론에서 8장의 운영 통근 스냅샷을 복구한다.
2. Python 3.12 환경에서 `build_lambda.py`로 SAM 전체 빌드를 수행한다.
3. ApiFunction·LoadFunction의 통근 파일 SHA-256과
   MigrateFunction·CollectFunction의 통근 파일 제외 여부를 확인한다.
4. 아래 명령으로 검증용 스택을 배포한다. 검증용 스택의 `MigrateFunction` 물리 이름과 스택 출력값을 조회한 뒤, 그 함수에 DB 마이그레이션을 요청한다.
5. `/health`, `/health/db`의 HTTP 200을 확인한다.
6. 행정동, 법정동 매핑, 상가정보, 버스정류소 원본을
   신규 스택 데이터 버킷에 순차적으로 적재한다.
7. 필요한 경우 후보 스택에서만 `AllowRepPointChanges=true`로
   변경하고 `refresh_dong_scores`를 실행한다.
8. 대표점 보정 결과와 그래프·도보 SHA-256을 확인한 뒤
   `AllowRepPointChanges=false`로 복구한다.
9. 9장의 통계 대상 계약월을 모두 적재하고 `refresh_rent_stats`를 실행한다.
10. 신규 API 주소로 프런트를 배포한 뒤 지역 추천과 CORS를 확인한다.

1장의 AWS 계정 확인을 먼저 하고, 저장소 루트의 `.env`에 2장의 DB 비밀번호 세 값을 채운다. Windows에서 7장의 PowerShell 절차로
빌드한 경우에도 아래는 동일한 저장소 루트의 Git Bash에서 실행한다.
배포 명령은 검증용 스택과 리전을 명시한다. 변경 세트의 대상이
검증 계정의 `us-east-1/seoul-sari-m1-verify`인지 확인한 뒤 적용한다.
이후 마이그레이션·데이터 적재·프런트 배포에는 여기서 조회한 함수와
`DataBucketName`, `SiteBucketName`, `ApiUrl` 출력만 사용한다.

```bash
(
  set -euo pipefail
  stack=seoul-sari-m1-verify
  region=us-east-1
  cd infra
  env_get() { grep -m1 "^$1=" ../.env | cut -d= -f2- | tr -d '\r'; }
  sam_cli=$(command -v sam || command -v sam.cmd)
  db_master_password=$(env_get DB_MASTER_PASSWORD)
  api_db_password=$(env_get SARI_API_DB_PASSWORD)
  loader_db_password=$(env_get SARI_LOADER_DB_PASSWORD)
  "$sam_cli" deploy --stack-name "$stack" --region "$region" --confirm-changeset \
    --parameter-overrides "DbMasterPassword=$db_master_password" \
    "ApiDbPassword=$api_db_password" "LoaderDbPassword=$loader_db_password"
)
```

SAM이 검증용 스택을 성공적으로 생성하거나 갱신했다고 출력한 뒤 아래 조회를 별도로 실행한다.
변경 세트를 취소했거나 적용에 실패한 경우에는 이전 배포의 출력값을 사용하지 않고 배포 단계로 돌아간다.

```bash
(
  set -euo pipefail
  stack=seoul-sari-m1-verify
  region=us-east-1
  aws cloudformation describe-stack-resource --stack-name "$stack" --region "$region" \
    --logical-resource-id MigrateFunction --query StackResourceDetail.PhysicalResourceId --output text
  aws cloudformation describe-stacks --stack-name "$stack" --region "$region" \
    --query 'Stacks[0].Outputs' --output table
)
```

원본은 기존 데이터 버킷에서 읽어 후보 스택 버킷에 복사한다.
각 스냅샷의 manifest는 원본 파일 복사가 완료된 후 마지막에 복사한다.
적재 완료를 로그로 확인한 후 다음 의존 데이터 적재로 넘어간다.

### 신규 배포에서 확인된 오류

| 오류 | 원인 | 해결 방법 |
|---|---|---|
| Activate.ps1 실행 거부 | PowerShell 스크립트 실행 정책 | 7장의 세션 PATH 설정 방식 사용 |
| PythonPipBuilder Validation 실패 | Python 3.12 가상환경이 PATH에 없음 | Python 3.12 경로 확인 후 빌드 |
| COMMUTE_DATA_UNAVAILABLE | 통근 JSON과 신규 DB 대표점 불일치 | 8장의 분리 환경 대표점 보정 절차 |
| RENT_DATA_UNAVAILABLE | 추천에 필요한 시세 통계 미생성 | 필요한 계약월 적재 및 시세 통계 갱신 |
| CloudFront 생성 실패 | CreateOriginAccessControl 권한 부족 | 롤백 확인 후 S3 웹사이트 유지 |

`refresh_dong_scores`는 배포된 통근 파일과 DB 대표점의 일치
여부를 트랜잭션 내부에서 검사한다. 대표점 보정이 필요한 경우에도
기존 통근 스냅샷과 일치시킬 수 있다면 파일을 재생성할 필요가 없다.

`/health/db` 성공만으로 추천 서비스의 데이터 준비까지
완료됐다고 판단하지 않는다.

### 검증용 환경 정리

검증 완료 후에는 증거 파일과 로그를 로컬에 보존한 뒤 검증용
스택만 삭제한다. 운영 스택과 공유 SAM 배포 버킷은 삭제하지 않는다.

- 사이트 버킷을 비운 뒤 스택을 삭제한다.
- Retain 정책으로 남은 검증용 데이터 버킷은 객체 버전과
  삭제 마커까지 제거한 뒤 삭제한다.
- 검증용 RDS의 최종 스냅샷을 별도로 삭제한다.
- 검증용 Lambda의 CloudWatch 로그 그룹을 정리한다.
- 남아 있는 검증용 Scheduler 일정이 없는지 확인한다.
- 기존 운영 스택과 RDS의 상태를 확인한다.

삭제 대상은 반드시 검증용 스택에서 조회한 물리적 리소스
식별자로 특정한다. 운영 데이터 버킷에 이 정리 절차를 적용하지 않는다.
