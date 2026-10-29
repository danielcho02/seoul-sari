# Learner Lab 환경 점검 기록 (S0)

`docs/plan.md` S0의 점검 결과를 적는다. 결과로 D7(막힌 서비스)과 수집 경로(3장)를 확정한다. 키 없는 요청은 해외에서도 응답하므로 ③은 **반드시 유효 키로** 확인한다. 키 값과 응답 원문은 적지 않는다.

| # | 점검 | 방법 | 결과(성공/실패) | 날짜 | 오류 메시지·메모 | 점검자 |
|---|---|---|---|---|---|---|
| ① | CloudFront 배포 생성 | `sam deploy --parameter-overrides EnableCloudFront=true`(아래 "①") | | | | |
| ② | Bedrock Haiku 4.5 호출 | 점검 Lambda `{"check":"bedrock"}`(아래 "②③") | | | | |
| ③-a | apis.data.go.kr 호출 | 점검 Lambda `{"check":"http"}`, 유효 키 | | | | |
| ③-b | openapi.seoul.go.kr 호출 | 점검 Lambda `{"check":"http"}`, 유효 키 | | | | |
| ③-c | R-ONE 호출 | 점검 Lambda `{"check":"http"}`, 유효 키 | | | | |
| ④ | 랩 예산 한도와 잔액 | Learner Lab 화면의 Budget | | | 한도 $ · 잔액 $ | |
| ⑤ | EventBridge Scheduler → LabRole로 hello Lambda 호출 | `at()` 1회 일정, `RoleArn`=LabRole(아래 "⑤") | | | | |
| ⑥ | S3 퍼블릭 웹사이트 허용 | 기본 배포(`EnableCloudFront=false`)가 성공하고 `SiteUrl`이 열리는지(아래 "⑥") | | | | |

명령은 `docs/deploy.md` 1단계 자격 증명을 마친 bash(Git Bash) 기준이다. `<...>`는 배포 출력값이나 본인 값으로 바꾼다.

## ⑥ S3 퍼블릭 웹사이트 (먼저)

기본 배포(`docs/deploy.md` 2~3단계)가 곧 점검이다. 실패하면 계정 단위 퍼블릭 액세스 차단을 확인한다.

```bash
aws s3control get-public-access-block --account-id $(aws sts get-caller-identity --query Account --output text)
```

`BlockPublicPolicy`나 `RestrictPublicBuckets`가 `true`면 버킷 정책이 거부된다. 오류 메시지를 적는다.

## ① CloudFront

```bash
cd infra
sam deploy --parameter-overrides EnableCloudFront=true
```

성공하면 `SiteUrl`이 `https://….cloudfront.net`으로 바뀐다. 실패하면 `describe-stack-events`의 오류를 적고 `EnableCloudFront=false`로 다시 배포한다.

## ②③ 점검 Lambda

점검 Lambda(`EnvCheckFunction`)는 템플릿에 들어 있고 `EnableEnvCheck=true`일 때만 생긴다. API 경로가 없어 `aws lambda invoke`로만 부른다. 키는 invoke 페이로드로만 넘기므로 템플릿·환경변수·스택 파라미터에 남지 않는다. 다른 파라미터를 바꿔 배포했다면 같은 값을 함께 준다.

```bash
cd infra
sam deploy --parameter-overrides EnableEnvCheck=true
FN=$(aws cloudformation describe-stacks --stack-name seoul-sari --query "Stacks[0].Outputs[?OutputKey=='EnvCheckFunctionName'].OutputValue" --output text)

# ② Bedrock (기본 모델 global.anthropic.claude-haiku-4-5-20251001-v1:0, "model"로 바꿀 수 있다)
aws lambda invoke --function-name "$FN" --cli-binary-format raw-in-base64-out --payload '{"check":"bedrock"}' out.json && cat out.json

# ③ 외부 API. 함수는 apis.data.go.kr, openapi.seoul.go.kr, www.reb.or.kr만 부른다. 키는 각 포털의 인코딩된 키를 그대로 넣는다.
aws lambda invoke --function-name "$FN" --cli-binary-format raw-in-base64-out --payload '{"check":"http","url":"https://apis.data.go.kr/1613000/RTMSDataSvcRHRent/getRTMSDataSvcRHRent?serviceKey=<DATA_GO_KR_KEY>&LAWD_CD=11620&DEAL_YMD=202609&numOfRows=1&pageNo=1"}' out.json && cat out.json
aws lambda invoke --function-name "$FN" --cli-binary-format raw-in-base64-out --payload '{"check":"http","url":"http://openapi.seoul.go.kr:8088/<SEOUL_KEY>/json/tbLnOpendataRentV/1/1/"}' out.json && cat out.json
aws lambda invoke --function-name "$FN" --cli-binary-format raw-in-base64-out --payload '{"check":"http","url":"https://www.reb.or.kr/r-one/openapi/SttsApiTbl.do?KEY=<RONE_KEY>&Type=json&pIndex=1&pSize=1"}' out.json && cat out.json
rm out.json
```

- 결과는 `{"ok": ..., "status": ..., "head": 본문 앞 300자}` 또는 `{"ok": false, "error": "오류 종류: 메시지"}`다. 함수는 리다이렉트를 따라가지 않는다. 3xx면 `{"ok": false, "status": 3xx, "location_host": ...}`로 끝나므로 실패로 적고 이동할 호스트를 메모한다. data.go.kr은 키 오류도 HTTP 200으로 주므로 `head`에 `SERVICE_KEY_IS_NOT_REGISTERED_ERROR` 같은 코드가 있는지 본다. 위 data.go.kr 주소는 예시다. 키에 승인된 다른 API로 바꿔도 된다.
- `bedrock-mantle` 경로는 함수가 부르지 않는다. ②가 실패하면 결과에 그렇게 적는다.
- 페이로드에 키가 들어가므로 셸 기록(`history -d` 등)을 지운다. 함수는 이벤트를 로그에 남기지 않는다.

## ⑤ Scheduler → LabRole

점검 Lambda가 있는 상태(`EnableEnvCheck=true`)에서 한다. `at()` 시각은 UTC이고, 몇 분 뒤로 잡는다.

```bash
ARN=$(aws cloudformation describe-stacks --stack-name seoul-sari --query "Stacks[0].Outputs[?OutputKey=='EnvCheckFunctionArn'].OutputValue" --output text)
ROLE=arn:aws:iam::$(aws sts get-caller-identity --query Account --output text):role/LabRole
aws scheduler create-schedule --name sari-envcheck-hello \
  --schedule-expression "at(2026-10-29T12:00:00)" --flexible-time-window Mode=OFF \
  --action-after-completion DELETE \
  --target "{\"Arn\":\"$ARN\",\"RoleArn\":\"$ROLE\",\"Input\":\"{\\\"check\\\":\\\"hello\\\"}\"}"
# 시각이 지난 뒤
aws logs tail "/aws/lambda/$FN" --since 30m | grep "env-check hello"
```

`create-schedule`이 거부되거나, 시각이 지나도 로그가 없으면 실패다. 로그가 없으면 `aws scheduler get-schedule --name sari-envcheck-hello`로 상태를 본다.

## 점검 끝나면

```bash
cd infra
sam deploy --parameter-overrides EnableEnvCheck=false
```

점검 Lambda가 지워진다(①이 통과했다면 `EnableCloudFront=true`도 함께 준다).

## 결정에 반영 (D7)

- 기본값은 S3 웹사이트(`EnableCloudFront=false`)다. ①이 통과하면 `EnableCloudFront=true`로 바꿔 배포한다.
- ⑥이 실패하면 S3 웹사이트도 막힌 것이다. 강사에게 계정 퍼블릭 액세스 차단 해제를 요청한다(D7-A).
- ②가 실패하면 D7-A: 설명 기능 플래그 꺼짐(템플릿 문장).
- ③-a가 실패하면 data.go.kr 자료는 국내 PC에서 수집한다(CLAUDE.md 확정 스택의 예외를 확정으로 바꾼다).
- 수집 스케줄은 ⑤ 결과와 상관없이 처음부터 EventBridge 규칙(`Schedule`, IAM 역할 불필요)이다(D7). ⑤는 나중에 Scheduler(`ScheduleV2`)로 바꿀 수 있는지만 가리고, 바꾸려면 D7을 다시 연다.
