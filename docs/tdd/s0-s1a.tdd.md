# S0·S1a TDD 근거 (사후 정리, 2026-10-19)

S0·S1a는 `ecc:tdd-workflow` 스킬 문서를 불러오지 않은 채 "테스트 먼저" 순서로만 작업했다. 감사(스킬 준수 점검)에서 지적된 대로 아래에 실제로 확인한 것과 못 한 것을 그대로 적는다. 결과를 새로 만들어 채우지 않는다.

## 지킨 것과 못 지킨 것

| 항목 | 상태 |
|---|---|
| 실패 테스트를 먼저 쓰고 실행해 RED를 본 뒤 구현 | 대부분 지킴(아래 표) |
| RED·GREEN을 별도 체크포인트 커밋으로 남기기 | **못 지킴.** 테스트와 구현이 한 커밋에 들어갔다(78915ed, 277ef27, fe35f57, bfaa207, e7beed9) |
| 커버리지 80% | S1a 84%. 이 문서와 같은 커밋에서 CI 하한(`--cov-fail-under=80`)을 건다 |

## 테스트별 RED 확인

| 테스트 | RED 확인 | 근거 |
|---|---|---|
| `test_health.py` `/health`·Mangum | 예 | `sari.api.main` 없음(ModuleNotFoundError) |
| 프런트 `App.test.tsx` 첫 4개 | 예 | 템플릿이 지운 자산을 import |
| 프런트 리뷰 반영 3개(상태 영역·시간 초과·잘못된 응답) | 예 | 3 failed |
| `/docs` 비공개 | 예 | 1 failed |
| `test_migrate.py` 첫 4개 | 예 | `sari.db.migrate` 없음 |
| `test_load_guard.py` | **아니오** | 구현과 같은 차례에 써서 실패를 보지 못함 |
| `test_snapshot.py` | 예 | 모듈 없음 |
| `test_adm_dong.py` 첫 7개 | 예 | 모듈 없음 |
| `/health/db` 2개(처음) | **아니오** | 구현과 같은 차례에 씀 |
| S1a 리뷰 반영 6개(권한·체크섬·중복·빈 경계·고아 매핑·대표점) | 예 | 6 failed |
| `test_kikmix.py` 8개 | 예 | `sari.data.kikmix` 없음 |
| 검증 반영 7개(마이그레이션 순서·빈 폴더·사라진 파일·빈 비밀번호·`/health/db` 미적용·빈 지도·`fetch_one`) | 예 | 7 failed, 이후 52 passed |

## 앞으로

단계마다 `ecc:tdd-workflow`를 불러오고, RED 커밋(`test:`)과 GREEN 커밋(`feat:`/`fix:`)을 나눈다. 서브에이전트에는 스킬 문서 경로를 하나씩 적어 주고, 끝난 뒤 실제로 읽었는지 기록에서 확인한다.
