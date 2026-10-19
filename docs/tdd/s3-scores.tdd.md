# S3 편의시설·교통 접근성 점수 — TDD 기록

근거: [개발 계획](../plan.md) 5장 S3. 이번 범위는 API 키 없이 되는 부분(스키마, 업종 매핑, 적재기, 점수, 대표점 점검)이다. 실데이터 적재와 교차 검증은 남은 일에 적는다.

## 산출물

| 파일 | 내용 |
|---|---|
| `backend/sari/db/migrations/202610192100_amenity.sql` | `amenity`, `bus_stop`, `dong_score`. geography 식 GiST 인덱스(`ST_DWithin` 미터 검색용), 테이블별 GRANT |
| `backend/sari/data/amenity.py` | 15083033 업종 매핑, CSV 파서(utf-8/cp949), 스냅샷 적재기(멱등, 카테고리 단위 행 수 급감 가드, 서울 경계 밖 제거), CLI |
| `backend/sari/scores.py` | 측정 SQL, 백분위·점수 순수 함수, `compute_dong_scores`, `score_points`(임의 좌표), 대표점 점검·제안·적용 |
| `backend/tests/test_amenity.py`, `test_scores.py`, `s3_fixtures.py` | 합성 3개 동(가로로 붙은 0.02도 정사각형) 픽스처와 테스트 |

역 좌표는 S2의 `station` 소유라 테이블을 만들지 않았다. `StationPoint(station_key, line, lon, lat)` 목록을 인자로 받아 트랜잭션 안 임시 테이블 `s3_station`에만 둔다. 환승역은 노선마다 한 행이고 `station_key`가 같다(묶음은 S2가 한다).

## 업종 매핑 (개편 상권업종분류, 소분류 6자리)

| 카테고리 | 코드 |
|---|---|
| convenience_store | G20405 편의점 |
| supermarket | G20404 슈퍼마켓 |
| cafe | I21201 카페 |
| restaurant | 중분류 I201~I207, I210(한식~구내식당·뷔페, 간이 음식점). 주점 I211 제외 |
| clinic | 중분류 Q101 병원, Q102 의원. 요양병원 Q10105 제외 |
| pharmacy | G21501 약국 |

형식이 "영문 1 + 숫자 5"가 아니면(개편 전 코드 `Q01A01` 등) 버리고 `unknown_category`로 센다. 근거: 업종코드 파일(data.go.kr 15067631).

## 적재 규칙

- 출처 이름: `sbiz_store`(15083033), `seoul_bus_stop`(OA-15067). manifest의 출처가 다르면 거부한다.
- 버린 건수(`PointLoadResult.dropped`): `unknown_category`, `bad_coord`(빈 값·숫자 아님·무한대), `duplicate_id`(파일 안 중복 ID, 첫 행 유지), `outside_seoul`(어느 `adm_dong` 폴리곤과도 만나지 않음 — 폴리곤 합집합 대신 인덱스를 타는 `EXISTS`로 판정).
- `adm_dong`이 비어 있으면 거부한다(모든 점이 경계 밖으로 버려지는 사고 방지).
- 행 수 급감 가드 단위: `amenity`는 카테고리, `bus_stop`은 `all`. 여섯 카테고리를 늘 incoming에 넣으므로 한 카테고리가 통째로 사라지면 그 단위는 보류(held)되고 기존 행이 남는다. 나머지 단위는 교체한다.
- 멱등: 같은 스냅샷을 두 번 적재하면 `load_unit`의 행 수·체크섬이 같다(테스트).

## 점수 식

측정은 모두 SQL에서 geography(미터, 회전타원체)로 한다. 행정동 대표점과 임의 좌표가 같은 `measure_points`를 거친다.

**생활편의(0~100)**
1. 카테고리별로 대표점 직선 600m 안 시설 수를 센다.
2. 카테고리별 백분위: `pct(x) = 100 × #{기준 분포 r ≤ x} / n`.
   - 동률: 같은 값은 모두 같은(가장 높은) 순위를 받는다. 예) 기준 [0, 2, 2, 5]에서 2 → 75.
   - 0건: 기준 분포와 상관없이 0. 시설이 없으면 편의도 없다.
   - 기준 분포 = 행정동 427개 대표점의 개수. 임의 좌표(건물)도 `dong_score`에 저장된 행정동 분포를 기준으로 한다. 분포 최댓값보다 크면 100.
3. 평균: 서울 전체가 0인 카테고리(정보 없음)는 평균에서 빼고 `inactive_categories`로 보고한다. 카테고리가 하나만 있으면 그 백분위가 점수다. 모두 0이면 0.

**교통 접근성(0~100)** = 100 × (0.40·도보 + 0.15·역 + 0.20·노선 + 0.25·버스)

| 성분 | 식 | 근거 |
|---|---|---|
| 도보 | 도보 분 = 최근접 역 직선거리 × 1.3 / 75m/분(4.5km/h). 5분 이하 1, 20분 이상 0, 사이 선형 | S2 파라미터 기본값과 같은 속도·우회계수 |
| 역 | min(800m 안 역 수(station_key 기준) / 3, 1) | 환승역은 1개로 센다 |
| 노선 | min(800m 안 노선 수 / 4, 1) | |
| 버스 | min(300m 안 정류장 수 / 6, 1) | |

역 입력이 없으면 도보 성분은 0. 절대 기준이라 임의 좌표도 기준 분포 없이 같은 식을 쓴다. 가중치와 상한은 `scores.py` 상수다. S4 통합 뒤 결과 분포를 보고 조정한다.

`dong_score`에는 점수 외에 카테고리별 개수(`amenity_counts`), 교통 입력값(`transit_inputs`), `inputs_version`(`stations=<S2 버전>;sbiz_store=<스냅샷>;seoul_bus_stop=<스냅샷>`)을 함께 둔다. 다시 계산하면 통째로 바꾼다.

## 대표점 점검

- `find_rep_point_issues`: 600m 안 시설(`amenity` 전체)이 0개(`no_store_600m`)이거나 최근접 역이 2km 넘는(`station_over_2km`) 대표점 목록.
- `propose_rep_points`: 동 폴리곤 안 시설 좌표의 경도·위도 각각 중앙값을 제안한다(`store_median`). 오목한 동이라 중앙점이 폴리곤 밖이면 중앙점에 가장 가까운 동 안 시설로 한다(`store_nearest_median`). 폴리곤 안에 시설이 없으면 제안하지 않는다. DB는 바꾸지 않는다.
- `apply_rep_point`: 사람이 고른 제안만 적용한다. 좌표가 경계 밖이면 거부하고, `rep_point_source`를 방법 이름으로 바꾼다. `adm_dong` 재적재는 이 값이 `point_on_surface`가 아니면 대표점을 유지한다(S1a).

## 테스트 (수락 기준 대응)

| 수락 기준 / 요청 | 테스트 |
|---|---|
| 백분위 동률·0건·카테고리 하나 | `test_percentile_ties_share_the_upper_rank`, `test_percentile_zero_count_is_zero_even_when_everyone_has_zero`, `test_amenity_score_with_a_single_category_uses_only_that_category` |
| 모든 동이 두 점수를 가진다(합성 3개 동) | `test_every_dong_gets_both_scores`, `test_report_lists_zero_count_dongs_and_inactive_categories` |
| 서울 밖 좌표 제거·건수 보고 | `test_load_drops_points_outside_seoul_and_reports_counts`, `test_load_bus_stops` |
| 업종 매핑 | `test_category_mapping`(개편 전 코드 포함) |
| 멱등 재적재 | `test_reloading_same_snapshot_is_idempotent` |
| 임의 좌표 점수 | `test_arbitrary_point_scores_match_dong_at_same_location` |
| 대표점 제안·적용 | `test_rep_point_issues_flag_no_store_and_far_station`, `test_proposal_moves_to_store_median_and_apply_marks_source`, `test_proposal_falls_back_to_nearest_store_when_median_is_outside` |
| 권한 | `test_loader_role_loads_and_api_role_only_reads` |

새 모듈 커버리지: `sari/scores.py` 100%, `sari/data/amenity.py` 91%(CLI `main` 제외). `EXPLAIN`으로 반경 검색이 `amenity_geog_idx`(Bitmap Index Scan)를 타는 것을 확인했다(합성 5만 행).

## 남은 일 (실데이터)

- 15083033 서울 파일을 국내 PC에서 받아 `raw/sbiz_store/<수집일>/`로 적재한다. 다음 갱신이 2026-10-31 예정이라 갱신 뒤 다시 받는다. 실제 머리글이 `상가업소번호·상호명·상권업종소분류코드·경도·위도`인지 확인한다.
- 심평원 병원·약국(15001698·15001673): 별도 `source`로 넣는다. 상가정보와 같은 시설이 두 번 세지지 않게 중복 제거 규칙(이름+거리)을 정한다.
- OA-15067 버스정류소: 실제 CSV 머리글이 미리보기(`노드 ID·정류소명·X좌표·Y좌표`)와 같은지 첫 파일에서 확인한다.
- S2 역 데이터가 나오면 `StationPoint` 목록(환승역 묶음 포함)과 버전 문자열로 `compute_dong_scores`를 돌린다. 점수 계산 CLI도 그때 붙인다.
- 427개 동 실행 뒤 대표점 점검 보고서(옮긴 동 목록, 카테고리별 0건 동 목록)를 남기고, 옮긴 동은 S2 `dong_station_walk`를 다시 계산한다.
- 교차 검증: 행정동 폴리곤 안 편의점 수 vs OA-22172 편의점 점포 수, 상관계수 ≥ 0.8.
