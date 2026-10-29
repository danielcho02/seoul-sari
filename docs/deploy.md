# 배포 (AWS Academy Learner Lab)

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

`.env`에 `DB_MASTER_PASSWORD`, `SARI_API_DB_PASSWORD`, `SARI_LOADER_DB_PASSWORD`(영문·숫자 12자 이상)를 채운 뒤:

```bash
cd infra
env_get() { grep -m1 "^$1=" ../.env | cut -d= -f2- | tr -d '\r'; }
sam build
sam deploy --parameter-overrides "DbMasterPassword=$(env_get DB_MASTER_PASSWORD)" "ApiDbPassword=$(env_get SARI_API_DB_PASSWORD)" "LoaderDbPassword=$(env_get SARI_LOADER_DB_PASSWORD)"
```

- `.env` 전체를 셸에 불러오지 않고 비밀번호 세 줄만 읽는다(CRLF 줄 끝의 `\r`도 지운다).
- 한국어 Windows에서 SAM이 `UnicodeDecodeError: 'cp949'`로 멈추면 `export PYTHONUTF8=1` 후 다시 실행한다.

- RDS 생성 때문에 첫 배포는 10~15분 걸린다. RDS는 켜져 있는 동안 과금된다(`docs/plan.md` 8장). 안 쓰는 주에는 `aws rds stop-db-instance --db-instance-identifier <id>`로 멈춘다(7일 뒤 자동으로 켜진다).
- 첫 배포 뒤, 마이그레이션 파일이 늘 때, **DB 비밀번호를 바꿨을 때** 마이그레이션 Lambda를 부른다(비밀번호는 Lambda 환경변수만 바뀌고 DB 사용자는 이 호출 때 바뀐다). RDS는 밖에서 접속할 수 없다.

```bash
aws lambda invoke --function-name <MigrateFunctionName> out.json && cat out.json
```

`{"applied": [...], "login_roles": ["sari_api", "sari_loader"]}`가 나오면 `curl -s <ApiUrl>/health/db`가 PostGIS 버전을 돌려준다.

- 설정은 `infra/samconfig.toml`에 있다(스택 이름 `seoul-sari`, 리전 `us-east-1`). 값을 바꾸려면 `--parameter-overrides`를 쓴다.
- 기본값은 S3 정적 웹사이트(HTTP)다(D7). CloudFront(HTTPS)는 `docs/env-check.md` ①이 통과한 뒤 `sam deploy --parameter-overrides EnableCloudFront=true`로 켠다. 한 번 켰으면 이후 배포에도 같은 값을 준다.
- 로컬 프런트(5173)에서 배포된 API를 부르려면 개발 스택에만 `DevOrigin=http://localhost:5173`을 준다.
- 실패하면 `aws cloudformation describe-stack-events --stack-name seoul-sari --max-items 10`으로 원인을 본다. `ROLLBACK_COMPLETE` 상태면 스택을 지우고 다시 배포한다.

출력값 `ApiUrl`, `SiteUrl`, `SiteBucketName`(CloudFront를 켰으면 `DistributionId`도)을 메모한다. 다시 보려면:

```bash
aws cloudformation describe-stacks --stack-name seoul-sari --query "Stacks[0].Outputs" --output table
```

확인:

```bash
curl -s <ApiUrl>/health
```

`{"status":"ok"}`가 나와야 한다. PowerShell 5.1에서 `curl`은 `Invoke-WebRequest`의 별칭이므로 `curl.exe -s <ApiUrl>/health`로 쓴다.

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

CloudFront를 켰으면 캐시를 비운다.

```bash
aws cloudfront create-invalidation --distribution-id <DistributionId> --paths "/*"
```

`<SiteUrl>`을 열어 "API 정상"이 보이고 브라우저 콘솔에 CORS 오류가 없으면 끝이다.

## 4. 되돌리기

- 코드: `git revert` → 이전 커밋에서 2·3단계를 다시 실행한다.
- DB 스키마: 마이그레이션은 **전진 전용**이다(되돌림 파일이 없고, 적용한 파일은 고치지 않는다 — 고치면 적용기가 sha256 불일치로 멈춘다). 되돌릴 때는 반대 작업을 하는 새 마이그레이션 파일을 추가하고 마이그레이션 Lambda를 다시 부른다.
- DB 데이터: 적재는 멱등이고 원본은 S3 `raw/`에 남아 있으므로, 잘못 들어간 데이터는 해당 스냅샷을 다시 적재해 덮어쓴다(`docs/plan.md` 1장 규칙 7).
- 최후 수단(스키마·데이터가 함께 망가진 경우): RDS 자동 백업(보존 1일)으로 시점 복원한다. 새 인스턴스로 복원되므로 `aws rds restore-db-instance-to-point-in-time --source-db-instance-identifier <DB 식별자> --target-db-instance-identifier <DB 식별자>-restore --restore-time <UTC 시각>` 뒤 스택을 지우고 새로 배포하는 편이 단순하다. 복원은 수십 분 걸리고 그동안 과금된다.
- 마이그레이션 순서: 병렬 PR 때문에 "이미 적용한 최신 파일보다 앞 순서" 파일이 생기면 적용기가 거부한다. 공유 DB에서는 병합 순서를 맞춰 다시 적용하고, 로컬 개발 DB에서만 `SARI_ALLOW_UNORDERED_MIGRATIONS=1`로 허용한다.
- 전부 지우기: `aws s3 rm s3://<SiteBucketName> --recursive` 후 `sam delete --stack-name seoul-sari`. 버킷이 비어 있지 않으면 스택 삭제가 실패한다.

## 비용 메모

S0 스택은 요청이 없으면 거의 0원이다(Lambda·HTTP API·S3·CloudFront 모두 사용량 과금). RDS가 들어오는 S1a부터 상시 과금이 생긴다(`docs/plan.md` 8장).
