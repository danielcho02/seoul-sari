# Learner Lab 환경 점검 기록 (S0)

`docs/plan.md` S0의 점검 결과를 적는다. 결과로 D7(막힌 서비스)과 수집 경로(3장)를 확정한다. 키 없는 요청은 해외에서도 응답하므로 ③은 **반드시 유효 키로** 확인한다. 키 값과 응답 원문은 적지 않는다.

| # | 점검 | 방법 | 결과(성공/실패) | 날짜 | 오류 메시지·메모 | 점검자 |
|---|---|---|---|---|---|---|
| ① | CloudFront 배포 생성 | EnableCloudFront=true 변경 세트 실행 | 실패 | 2026-12-02 | cloudfront:CreateOriginAccessControl 권한 부족. UPDATE_ROLLBACK_COMPLETE 확인. S3 웹사이트 대안 유지 | PR3 작업자 |
| ② | Bedrock Haiku 4.5 호출 | 점검 Lambda bedrock 호출 | 실패 | 2026-12-02 | LabRole의 bedrock:InvokeModel 권한 부족 | PR3 작업자 |
| ③-a | apis.data.go.kr 호출 | 심평원 병원정보서비스, 유효 키 | 성공 | 2026-12-02 | HTTP 200, resultCode=00, NORMAL SERVICE | PR3 작업자 |
| ③-b | openapi.seoul.go.kr 호출 | 전월세가 API, 유효 키 및 공개 sample 키 | 실패 | 2026-12-02 | 두 요청 모두 TimeoutError. 정확한 네트워크 장애 원인은 미확인 | PR3 작업자 |
| ③-c | R-ONE 호출 | SttsApiTbl.do, 유효 키 | 성공 응답 확인 | 2026-12-02 | HTTP 200, INFO-000 확인. PowerShell 응답 JSON 변환 실패로 전체 응답 파싱은 미검증 | PR3 작업자 |
| ④ | 랩 예산 한도와 잔액 | Learner Lab 화면의 Budget | 성공 | 2026-12-02 | 한도 $50, 표시 사용액 $0.8, 잔액 $49.2. 과금 반영 지연 가능 | PR3 작업자 |
| ⑤ | EventBridge Scheduler → LabRole로 hello Lambda 호출 | at() 1회 일정, RoleArn=LabRole | 성공 | 2026-12-02 | 14:09:43 KST hello 호출 로그 확인. 일정 자동 삭제 확인 | PR3 작업자 |
| ⑥ | S3 퍼블릭 웹사이트 허용 | EnableCloudFront=false, 실제 프런트 배포 | 성공 | 2026-12-02 | 웹사이트 HTTP 200, 추천 API HTTP 200 및 CORS 확인 | PR3 작업자 |

점검은 기존 운영 스택과 분리된 `seoul-sari-m1-verify`에서 수행했다.
기존 운영 RDS는 중지 상태로 유지했다.

CloudFront 활성화 실패 후 롤백된 S3 웹사이트와 `/health/db`가
모두 HTTP 200을 반환하는 것을 확인했다.

서울시 API는 공식 HTTP 경로를 사용하므로 인증키와 응답이 전송 중
암호화되지 않는 보안상 제약이 있다. 실제 키를 사용한 점검은
위험을 인지하고 수행했다. 프로젝트 종료 후 사용한 서울시 인증키를
폐기하거나 재발급하여 기존 키를 무효화한다.

점검 종료 후 검증용 스택, RDS 최종 스냅샷, S3 데이터 버킷,
CloudWatch 로그 그룹을 삭제했다. Scheduler 일정도 남아 있지 않음을
확인했다. 기존 운영 스택과 데이터는 보존했다.

명령은 `docs/deploy.md` 1단계 자격 증명을 마친 Bash(Git Bash) 기준이다. 각 코드 블록은 저장소 루트에서 실행한다. `<...>`는 배포 출력값이나 본인 값으로 바꾼다.

## ⑥ S3 퍼블릭 웹사이트 (먼저)

[배포 문서 10장](deploy.md#10-신규-환경-배포-재현성-검증)에 따라 `us-east-1`의 `seoul-sari-m1-verify`를 만들고, 그 스택 출력으로 프런트를 배포한다. 아래 명령은 이 검증용 스택을 대상으로 한다. 실패하면 계정 단위 퍼블릭 액세스 차단을 확인한다.

```bash
aws s3control get-public-access-block --account-id $(aws sts get-caller-identity --query Account --output text)
```

`BlockPublicPolicy`나 `RestrictPublicBuckets`가 `true`면 버킷 정책이 거부된다. 오류 메시지를 적는다.

## ① CloudFront

```bash
(
  set -euo pipefail
  cd infra
  sam_cli=$(command -v sam || command -v sam.cmd)
  "$sam_cli" deploy --stack-name seoul-sari-m1-verify --region us-east-1 \
    --confirm-changeset --parameter-overrides EnableCloudFront=true
)
```

성공하면 `SiteUrl`이 `https://….cloudfront.net`으로 바뀐다. 실패하면 `aws cloudformation describe-stack-events --stack-name seoul-sari-m1-verify --region us-east-1`의 오류를 적고, 같은 검증용 스택에 `EnableCloudFront=false`를 적용한다.

## ②③ 점검 Lambda

점검 Lambda(`EnvCheckFunction`)는 템플릿에 들어 있고 `EnableEnvCheck=true`일 때만 생긴다. API 경로가 없어 `aws lambda invoke`로만 부른다. 키는 invoke 페이로드로만 넘기므로 템플릿·환경변수·스택 파라미터에 남지 않는다. 다른 파라미터를 바꿔 배포했다면 같은 값을 함께 준다.

```bash
(
  set -euo pipefail
  cd infra
  sam_cli=$(command -v sam || command -v sam.cmd)
  "$sam_cli" deploy --stack-name seoul-sari-m1-verify --region us-east-1 \
    --confirm-changeset --parameter-overrides EnableEnvCheck=true
)
```

변경 세트를 적용해 검증용 스택 갱신에 성공한 뒤 아래 호출을 실행한다.

```bash
(
set -euo pipefail
FN=$(aws cloudformation describe-stacks --stack-name seoul-sari-m1-verify --region us-east-1 --query "Stacks[0].Outputs[?OutputKey=='EnvCheckFunctionName'].OutputValue" --output text)
if [[ -z "$FN" || "$FN" == None ]]; then exit 1; fi

# ② Bedrock (기본 모델 global.anthropic.claude-haiku-4-5-20251001-v1:0, "model"로 바꿀 수 있다)
aws lambda invoke --region us-east-1 --function-name "$FN" --cli-binary-format raw-in-base64-out --payload '{"check":"bedrock"}' out.json && cat out.json

# ③ 외부 API. 함수는 apis.data.go.kr, openapi.seoul.go.kr, www.reb.or.kr만 부른다. 키는 각 포털의 인코딩된 키를 그대로 넣는다.
aws lambda invoke --region us-east-1 --function-name "$FN" --cli-binary-format raw-in-base64-out --payload '{"check":"http","url":"https://apis.data.go.kr/1613000/RTMSDataSvcRHRent/getRTMSDataSvcRHRent?serviceKey=<DATA_GO_KR_KEY>&LAWD_CD=11620&DEAL_YMD=202609&numOfRows=1&pageNo=1"}' out.json && cat out.json
aws lambda invoke --region us-east-1 --function-name "$FN" --cli-binary-format raw-in-base64-out --payload '{"check":"http","url":"http://openapi.seoul.go.kr:8088/<SEOUL_KEY>/json/tbLnOpendataRentV/1/1/"}' out.json && cat out.json
aws lambda invoke --region us-east-1 --function-name "$FN" --cli-binary-format raw-in-base64-out --payload '{"check":"http","url":"https://www.reb.or.kr/r-one/openapi/SttsApiTbl.do?KEY=<RONE_KEY>&Type=json&pIndex=1&pSize=1"}' out.json && cat out.json
rm out.json
)
```

- 결과는 `{"ok": ..., "status": ..., "head": 본문 앞 300자}` 또는 `{"ok": false, "error": "오류 종류: 메시지"}`다. 함수는 리다이렉트를 따라가지 않는다. 3xx면 `{"ok": false, "status": 3xx, "location_host": ...}`로 끝나므로 실패로 적고 이동할 호스트를 메모한다. data.go.kr은 키 오류도 HTTP 200으로 주므로 `head`에 `SERVICE_KEY_IS_NOT_REGISTERED_ERROR` 같은 코드가 있는지 본다. 위 data.go.kr 주소는 예시다. 키에 승인된 다른 API로 바꿔도 된다.
- `bedrock-mantle` 경로는 함수가 부르지 않는다. ②가 실패하면 결과에 그렇게 적는다.
- 페이로드에 키가 들어가므로 셸 기록(`history -d` 등)을 지운다. 함수는 이벤트를 로그에 남기지 않는다.

## ⑤ Scheduler → LabRole

점검 Lambda가 있는 상태(`EnableEnvCheck=true`)에서 한다. 프롬프트에 몇 분 뒤의 UTC 시각을 `YYYY-MM-DDTHH:MM:SS` 형식으로 입력한다.

```bash
(
set -euo pipefail
ARN=$(aws cloudformation describe-stacks --stack-name seoul-sari-m1-verify --region us-east-1 --query "Stacks[0].Outputs[?OutputKey=='EnvCheckFunctionArn'].OutputValue" --output text)
if [[ -z "$ARN" || "$ARN" == None ]]; then exit 1; fi
read -r -p '실행 시각 (UTC, YYYY-MM-DDTHH:MM:SS): ' schedule_utc
ROLE=arn:aws:iam::$(aws sts get-caller-identity --query Account --output text):role/LabRole
aws scheduler create-schedule --region us-east-1 --name seoul-sari-m1-verify-envcheck-hello \
  --schedule-expression "at($schedule_utc)" --flexible-time-window Mode=OFF \
  --action-after-completion DELETE \
  --target "{\"Arn\":\"$ARN\",\"RoleArn\":\"$ROLE\",\"Input\":\"{\\\"check\\\":\\\"hello\\\"}\"}"
)
```

예정한 시각이 지난 뒤 방금 등록한 일정과 같은 UTC 시각을 입력해 그 시각부터의 로그를 확인한다.

```bash
(
set -euo pipefail
FN=$(aws cloudformation describe-stacks --stack-name seoul-sari-m1-verify --region us-east-1 --query "Stacks[0].Outputs[?OutputKey=='EnvCheckFunctionName'].OutputValue" --output text)
if [[ -z "$FN" || "$FN" == None ]]; then exit 1; fi
read -r -p '등록한 시각 (UTC, YYYY-MM-DDTHH:MM:SS): ' schedule_utc
MSYS2_ARG_CONV_EXCL='/aws/lambda/' aws logs tail "/aws/lambda/$FN" --region us-east-1 \
  --since "${schedule_utc}Z" | grep "env-check hello"
)
```

`create-schedule`이 거부되거나, 시각이 지나도 로그가 없으면 실패다. 로그가 없으면 `aws scheduler get-schedule --region us-east-1 --name seoul-sari-m1-verify-envcheck-hello`로 상태를 본다.

## 점검 끝나면

```bash
(
  set -euo pipefail
  cd infra
  sam_cli=$(command -v sam || command -v sam.cmd)
  "$sam_cli" deploy --stack-name seoul-sari-m1-verify --region us-east-1 \
    --confirm-changeset --parameter-overrides EnableEnvCheck=false
)
```

점검 Lambda가 지워진다(①이 통과했다면 `EnableCloudFront=true`도 함께 준다).

## 결정에 반영 (D7)

- 기본값은 S3 웹사이트(`EnableCloudFront=false`)다. ①이 통과하면 `EnableCloudFront=true`로 바꿔 배포한다.
- ⑥이 실패하면 S3 웹사이트도 막힌 것이다. 강사에게 계정 퍼블릭 액세스 차단 해제를 요청한다(D7-A).
- ②가 실패하면 D7-A: 설명 기능 플래그 꺼짐(템플릿 문장).
- ③-a가 실패하면 data.go.kr 자료는 국내 PC에서 수집한다(CLAUDE.md 확정 스택의 예외를 확정으로 바꾼다).
- 2026-12-02 점검 결과 ①·②는 IAM 권한 제한으로 실패했다. S3 웹사이트와 설명 템플릿 대안을 유지한다.
- ③-a와 ③-c는 AWS 점검 Lambda에서 정상 응답 코드를 확인했다. 다만 이는 실제 CollectFunction(VPC 밖)의 전체 수집·적재 자동화가 검증됐다는 의미는 아니다.
- ③-b는 유효 키와 공개 sample 키 모두 타임아웃이 발생했다. 서울시 자료는 국내 PC 수집 후 S3 업로드 경로를 유지한다.
- ⑤는 성공했지만 현재 EventBridge 규칙 기반 설계는 변경하지 않는다.
- 수집 스케줄은 ⑤ 결과와 상관없이 처음부터 EventBridge 규칙(`Schedule`, IAM 역할 불필요)이다(D7). ⑤는 나중에 Scheduler(`ScheduleV2`)로 바꿀 수 있는지만 가리고, 바꾸려면 D7을 다시 연다.
