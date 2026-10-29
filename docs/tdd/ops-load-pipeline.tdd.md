# 수집·적재 파이프라인(운영) TDD 근거 (2026-10-19)

브랜치 `feat/ops-load-pipeline`(기준 `origin/feat/s4-area-api`). 실제로 돌린 명령과 결과만 적는다. AWS에는 배포하지 않았다(자격 증명 없음).

## 출처와 범위

- 계획: `docs/plan.md` 3장(수집 위치, NAT 없음, 원본 스냅샷, 운영 장치)과 S1a 산출물 "공통 수집·적재 뼈대"(S1b로 미룸). 이번은 키 없이 되는 부분이다.
- 코디네이터 지시: 적재 Lambda 크기(메모리 파라미터 기본 3008MB — santa 1차 뒤 1536MB, 2차 뒤 다시 3008MB, `/tmp` 2048MB, 900초), D7=A(수집 스케줄은 EventBridge 규칙 `Type: Schedule`, 기본 꺼짐), 리뷰 MEDIUM 6건.
- 스킬: `ecc:tdd-workflow`, `ecc:python-testing`, `ecc:python-patterns`, `ecc:error-handling`, `ecc:security-review`, `ecc:deployment-patterns`, `ecc:verification-loop`, `ecc:git-workflow`.

## 사용자 여정

1. 데이터 담당은 국내 PC에서 만든 스냅샷을 S3 `raw/`에 올리면 손대지 않아도 RDS에 들어가길 원한다.
2. 운영자는 적재가 실패하면 알람과 DLQ로 알고, 원인을 본 뒤 다시 돌리길 원한다.
3. 운영자는 키·수집 코드가 없을 때 스케줄이 아무것도 부르지 않길 원한다.

## RED → GREEN

| 차례 | 커밋 | 명령 | 결과 |
|---|---|---|---|
| 1 RED | `57d6755` | `uv run pytest -q tests/test_load_handler.py tests/test_collect_handler.py` | 수집 단계 오류 2개: `ModuleNotFoundError: No module named 'sari.jobs'` (모듈이 없어서 나는 RED. 동작별 런타임 RED는 아니다) |
| 1 GREEN | `839c0b3` | 같은 명령 | 41 passed |
| 2 RED(리뷰) | `0bafe3d` | `uv run pytest -q tests/test_load_handler.py tests/test_snapshot.py` | `test_load_handler.py` 4 failed(빠진 S3 객체가 `FileNotFoundError`, JSON 객체가 아닌 manifest 3종이 `AttributeError`), `test_snapshot.py` `ImportError: cannot import name 'FILE_RE'` |
| 2 GREEN(리뷰) | 이 문서와 같은 커밋 | 같은 명령 + 수집 테스트 | 55 passed |

인코딩된 키 테스트(`test_handler_url_decodes_the_key_before_loading`)는 처음부터 통과했다. 버그 재현이 아니라 URL 디코드를 지우지 못하게 하는 회귀 방지다.

## 보장 표

| # | 보장 | 테스트 | 종류 | 결과 |
|---|---|---|---|---|
| 1 | `raw/<출처>/<YYYY-MM-DD>/manifest.json`만 받는다. `..`·절대 경로·하위 폴더·대문자·없는 날짜(2026-02-30)·백슬래시·끝 줄바꿈·`derived/`·`old_manifest.json` 거부 | `test_parse_key_*` | 단위 | PASS |
| 2 | 키를 URL 디코드한 뒤 검사한다. 인코딩된 정상 키는 적재하고 `%2E%2E` 우회는 거부한다 | `test_handler_url_decodes_the_key_before_loading`, `test_handler_rejects_url_encoded_traversal` | 단위 | PASS |
| 3 | 출처 → 적재기 표(5개)와, DB에 넣지 않는 지하철 그래프 원천 4개 | `test_dispatch_table_maps_each_source_to_its_loader`, `test_graph_sources_are_known_but_not_loaded_into_the_db` | 단위 | PASS |
| 4 | 그래프 원천은 받지도 연결하지도 않고 건너뛴다. 모르는 출처는 받기 전에 실패한다 | `test_graph_source_is_skipped_without_download_or_db`, `test_unknown_source_fails_before_download` | 단위 | PASS |
| 5 | manifest가 JSON 객체가 아니거나, 출처·수집일이 키와 다르거나, 파일 목록이 비었거나 목록이 아니거나 이름이 규칙(`FILE_RE`) 밖이면 데이터 파일을 받기 전에 실패한다 | `test_manifest_that_is_not_a_json_object_is_rejected`, `test_manifest_must_match_its_key`, `test_manifest_file_list_is_validated_before_download` | 단위 | PASS |
| 6 | manifest를 먼저 받고 거기 적힌 파일만 `raw/<출처>/<수집일>/` 모양 폴더로 받는다. 로그에 파일 수·바이트·manifest 행 수·적재 결과가 남는다. 결과는 JSON이다 | `test_downloads_snapshot_calls_loader_and_cleans_tmp`, `test_handler_decodes_key_and_returns_json` | 단위 | PASS |
| 7 | 적재기 오류(`LoadHeldError`, `RentLoadError`, DB 오류)를 감싸지 않고 그대로 올린다. 연결을 닫고 `/tmp`를 지운다 | `test_loader_errors_propagate_and_tmp_is_cleaned` | 단위 | PASS |
| 8 | S3 객체가 없으면(manifest를 먼저 올린 경우 등) `s3://버킷/키`를 적은 `RuntimeError`로 실패하고 원래 오류를 원인으로 잇는다. `/tmp`를 지운다 | `test_missing_data_file_fails_and_cleans_tmp` | 단위 | PASS |
| 9 | 핸들러가 루트 로거를 INFO로 올린다. Records 없는 이벤트는 거부한다 | `test_handler_decodes_key_and_returns_json`, `test_handler_rejects_event_without_records` | 단위 | PASS |
| 10 | 끝에서 끝: 가짜 S3 → 진짜 `load_amenity` → `sari_loader` 역할로 DB. `load_unit.snapshot`이 `raw/sbiz_store/2026-10-19`다 | `test_end_to_end_amenity_snapshot_loads_as_loader_role` | 통합(PostGIS) | PASS |
| 11 | 스냅샷 이름 규칙은 공개(`SOURCE_RE`, `FILE_RE`)이고 전체 일치로 검사한다(끝 줄바꿈 거부) | `test_snapshot.py` `test_write_snapshot_rejects_unsafe_names`, `test_name_rules_are_public_for_the_load_handler` | 단위 | PASS |
| 12 | 수집 뼈대: 키가 없거나 비면 네트워크를 부르지 않는다. 키가 있으면 수집 코드가 생길 때까지 `NotImplementedError`로 실패한다 | `test_collect_handler.py` | 단위 | PASS |
| 13 | 이벤트 버킷이 `SARI_DATA_BUCKET`(스택의 데이터 버킷)이 아니거나 그 값이 비어 있으면 아무것도 받지 않고 실패한다 | `test_handler_rejects_events_from_another_bucket`, `test_handler_fails_closed_without_bucket_setting` | 단위 | PASS |

S3는 moto 대신 `download_file`만 흉내 내는 가짜를 쓴다. 핸들러가 쓰는 S3 API가 그것 하나뿐이다.

## 인프라 검증 (테스트 코드 없음)

- `uvx cfn-lint infra/template.yaml`: 종료 코드 0(`--with aws-sam-translator`로도 0).
- `sam validate --lint --template infra/template.yaml`(`uvx --from aws-sam-cli`): "is a valid SAM Template".
- `sam build --template infra/template.yaml`: Build Succeeded. 함수 패키지마다 33MB(압축 해제 한도 250MB). `sari/jobs`가 들어 있고, boto3는 런타임 것을 쓰므로 묶이지 않는다.
- SAM 변환 결과를 직접 확인(스크래치 스크립트, 커밋 안 함):
  - 처음 쓴 `Enabled: !If [...]`는 변환 뒤 `State: ENABLED`로 고정됐다. 기본값에서 스케줄이 켜지는 버그였다. `State: !If [SchedulesOn, ENABLED, DISABLED]`로 고치고 `Fn::If`가 남는 것을 확인했다.
  - `DataBucket`의 알림(2차부터 SAM S3 이벤트 대신 버킷의 `NotificationConfiguration`과 `LoadBucketPermission`)은 prefix `raw/`, suffix `/manifest.json`이다(리뷰 LOW: 슬래시가 없으면 `old_manifest.json`도 트리거된다). 슬래시가 든 suffix를 S3가 받는지는 배포하지 않아 확인하지 못했다. 받지 않거나 다른 이름이 걸려도 `parse_key`가 전체 일치로 거부한다(`old_manifest.json` 테스트).
  - `LoadFunctionEventInvokeConfig`: 재시도 0, 실패하면 `LoadDlq`로 간다.
- 리뷰 반영(MEDIUM 6건): 키 없는 스케줄을 막는 `Rules`(`SchedulesNeedApiKey`), HTTPS가 아니면 막는 `DataBucketPolicy`, 수집 Lambda 재시도 0, 이름 규칙 공개, URL 디코드 주석과 테스트, `download_file` 오류 감싸기와 JSON 객체 검사.
- 이벤트 버킷 비교(santa 리뷰 LOW): `!Ref DataBucket`을 함수 환경변수에 넣으면 버킷 알림 → 함수 → 버킷 순환이 생긴다. 그래서 버킷 이름을 `!Sub ${AWS::StackName}-data-${AWS::AccountId}`로 고정하고 같은 식을 `SARI_DATA_BUCKET`에 넣었다. 둘 다 의사 파라미터만 써서 순환이 없다(cfn-lint·`sam validate --lint` 통과).
- santa 리뷰 MEDIUM 반영: `LoaderReservedConcurrency` 기본값을 `off`로 바꿨다(계정 한도 10이면 예약이 거부돼 기본 배포가 롤백된다). 직렬은 docs/deploy.md 5장의 수동 순서로 지킨다. `LoaderMemorySize` 기본값은 3008에서 1536으로 낮췄다. 근거는 S1b 스트리밍 뒤 로컬 측정 0.17GiB(`docs/tdd/s1b-rent.tdd.md`)이고 Lambda에서는 측정하지 않았다. `AlarmEmail`이 비면 알람이 콘솔 전용이라고 파라미터 설명과 docs/deploy.md 5장에 적었다(배포는 막지 않는다).
- santa 2차 반영: (HIGH) 버킷 이름을 고정하자 `Retain`으로 남은 버킷이 이름을 쥐어, 스택을 지우고 다시 만드는 복구(ROLLBACK_COMPLETE·시점 복원·전부 지우기)가 `already exists`로 실패했다. `ExistingDataBucket`(기본 "")을 주면 `CreateDataBucket` 조건으로 버킷을 만들지 않고, 환경변수·버킷 정책·호출 권한·출력값이 그 이름을 쓴다. SAM S3 이벤트는 템플릿 안 버킷만 받으므로 알림은 버킷 속성으로 직접 붙이고, 남은 버킷에는 `put-bucket-notification-configuration`으로 손으로 붙인다(docs/deploy.md 4장). (MEDIUM) 상가 적재는 파일 크기의 약 4.6배를 한꺼번에 쓴다는 추정(미측정)이라 `LoaderMemorySize`를 3008로 되돌렸다. (LOW) `Rules`는 스택 이름을 정규식·길이로 검사할 수 없어 `^[a-z0-9-]{1,45}$`를 파라미터 설명과 docs/deploy.md 2장에 적었다.
- 2차 템플릿 검사(스크래치 스크립트 `check_template.py`, 커밋 안 함, cfn-lint의 `decode`로 템플릿을 읽어 위 속성을 확인): 수정 전 `KeyError: 'ExistingDataBucket'`(RED), 수정 뒤 "ALL TEMPLATE CHECKS PASS"(GREEN). 템플릿에는 테스트 하네스가 없어 커밋한 테스트 코드는 없다.

## 커버리지와 남은 빈틈

- santa 2차 수정 뒤(2026-10-29, head 기준) `uv run pytest -q -rs --cov=sari --cov-fail-under=80`(TEST_DATABASE_URL 설정, DB 테스트 실행): 480 passed, 1 skipped(`test_api_bench.py`, `SARI_BENCH=1`일 때만), 실패 0. 전체 96%(2845문 중 110 미실행), `sari/jobs` 100%. `ruff check`, `ruff format --check`, `pyright sari`는 모두 오류 0.
- 배포하지 않아 확인하지 못한 것:
  1. LabRole에 `sqs:SendMessage`(실패 목적지) 권한이 있는지.
  2. 3008MB 메모리가 허용되는지, 그리고 Lambda에서 실제 최대 메모리(`REPORT … Max Memory Used`, 특히 첫 `sbiz_store` 적재). Learner Lab 안내서에 Lambda 메모리·`/tmp` 한도가 없다.
  3. 계정 동시 실행 한도. 기본은 예약 없음(`off`)이고, 한도가 10보다 클 때만 `LoaderReservedConcurrency=1`을 준다(docs/deploy.md 2장).
  4. 실제 S3 이벤트, DLQ 메시지 형식, 알람 상태 전이.
  5. 남은 버킷에 손으로 붙인 알림이 실제로 적재 Lambda를 부르는지(`ExistingDataBucket` 경로).
- 첫 전체 실행에서 실패 1건이 나왔다가 바로 다시 돌린 `--lf`와 전체 재실행(391 passed)에서는 재현되지 않았다. 어느 테스트였는지 기록하지 못했다.
