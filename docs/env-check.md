# Learner Lab 환경 점검 기록 (S0)

`docs/plan.md` S0의 점검 5개 결과를 적는다. 결과로 D7(막힌 서비스)과 수집 경로(3장)를 확정한다. 키 없는 요청은 해외에서도 응답하므로 ③은 **반드시 유효 키로** 확인한다. 키 값과 응답 원문은 적지 않는다.

| # | 점검 | 방법 | 결과(성공/실패) | 날짜 | 오류 메시지·메모 | 점검자 |
|---|---|---|---|---|---|---|
| ① | CloudFront 배포 생성 | `sam deploy`(기본값 `EnableCloudFront=true`) | | | | |
| ② | Bedrock Haiku 4.5 호출 | 점검 Lambda(LabRole)에서 `global.anthropic.claude-haiku-4-5-20251001-v1:0` Converse 1회. 실패하면 `bedrock-mantle` 경로도 시도 | | | | |
| ③-a | apis.data.go.kr 호출 | 같은 점검 Lambda(us-east-1), 유효 키 | | | | |
| ③-b | openapi.seoul.go.kr 호출 | 같은 점검 Lambda, 유효 키 | | | | |
| ③-c | R-ONE 호출 | 같은 점검 Lambda, 유효 키 | | | | |
| ④ | 랩 예산 한도와 잔액 | Learner Lab 화면의 Budget | | | 한도 $ · 잔액 $ | |
| ⑤ | EventBridge Scheduler → LabRole로 hello Lambda 호출 | `at()` 1회 일정, `RoleArn`=LabRole | | | | |

## 점검 Lambda 규칙

- API 경로 없이 콘솔이나 `aws lambda invoke`로만 부른다.
- 키는 배포 때 `--parameter-overrides`로 넣고, 결과를 적은 뒤 템플릿에서 지우고 다시 배포한다.

## 결정에 반영

- ①이 실패하면 D7-A: `EnableCloudFront=false`.
- ②가 실패하면 D7-A: 설명 기능 플래그 꺼짐(템플릿 문장).
- ③-a가 실패하면 data.go.kr 자료는 국내 PC에서 수집한다(CLAUDE.md 확정 스택의 예외를 확정으로 바꾼다).
- ⑤가 실패하면 EventBridge 규칙(`Schedule`)으로 바꾼다.
