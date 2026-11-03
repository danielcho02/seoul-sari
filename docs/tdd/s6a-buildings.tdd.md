# S6a 건물·단지 데이터 — 테스트 보장표

키 없이 만들 수 있는 부분(정규화·적재·매칭·점수·보고)만 다룬다. 결정은 `docs/plan.md` 6장 D1(좌표는 OA-15818 아파트만 저장)·D2(오피스텔·아파트·연립다세대, 월세 3건 이상, 지번 정규화)·D3(세대수 생략)을 따른다.

- 코드: `backend/sari/data/jibun.py`(지번·건물 키·표시 이름, 순수 함수), `backend/sari/data/apartments.py`(OA-15818 해석·적재), `backend/sari/data/buildings.py`(후보 적재·좌표 매칭·행정동 판정·역 도보·점수·보고·CLI)
- 마이그레이션: `backend/sari/db/migrations/202610192300_building.sql`(`apt_complex`, `building`, `building_dong`, `building_stats`, `building_station_walk`, `building_score`)
- 테스트: `backend/tests/test_jibun.py`(단위), `backend/tests/test_apartments.py`(단위 + PostGIS), `backend/tests/test_buildings.py`(PostGIS 통합), 공용 데이터 `backend/tests/s6a_fixtures.py`

```
uv run python -m sari.data.buildings load --apt <raw/seoul-apt/수집일> --rent-raw <raw/가 있는 폴더> [--graph data/derived/commute_graph_v1.json] [--allow-low-match]
uv run python -m sari.data.buildings report
```

`load`는 먼저 `--chunk-size`(1~5,000), 그래프 파일(읽고 sha256), `dong_score`(S3 `score_points`의 검사: `adm_dong` 모든 동의 행이 있음)를 확인한다. 건물을 다시 쓰면 CASCADE로 역 도보·점수가 지워지므로, 점수 단계가 못 돌 입력이면 아무것도 쓰지 않고 멈춘다. 그다음 단지 적재 → 건물 적재 → 역 도보·점수를 차례로 하고, 적재 결과와 `report`를 JSON(`{"load": …, "report": …}`)으로 찍는다. 종료 코드는 다음일 때 1이다.

- 보류(행 수 급감)가 있다. 나머지 단계를 마친 뒤 `LoadHeldError`로 끝난다(다시 쓴 아파트의 점수가 비지 않게 하려는 순서).
- 아파트 좌표 매칭률이 목표 95%(`APT_MATCH_TARGET`) 밑이다. 확인하고 받아들이면 `--allow-low-match`를 붙인다. 이때도 보고는 찍는다.
- 좌표는 있는데 역 도보나 점수가 빠진 건물이 있다(`points_missing > 0`). `--allow-low-match`로도 넘어가지 않는다.

## 설계 요약

- 건물 키 = PNU 19자리(법정동코드 10 + 필지구분 1(1 일반, 2 산) + 본번 4 + 부번 4) + `-apt|off|row`. 자릿수를 채워 붙여서 표기 차이로 갈리거나(0123·123) 이어 붙여 합쳐지는(123-4·1234·12-34) 일을 막는다. 같은 지번이라도 유형이 다르면 다른 건물이다.
- 후보: `rent_stats`와 같은 기간의 월세(`rent_kind = 'wolse'`) 신규 계약 3건 이상이고, 면적 구간 하나라도 3건 이상이라 `building_stats` 행이 남는 건물. 1·1·1건처럼 구간마다 기준 미만이면 가격을 낼 수 없으니 후보로 두지 않고 적재 결과 `no_band_stats`(유형별)에 센다. S4의 예산 비율과 같은 계약을 센다. 전세와 기간 밖 계약은 세지 않는다.
- 통계: 건물 × 면적 구간별 월세·보증금 p25·p50·p75(`percentile_cont`, `rent_stats`와 같음), n, 최근 계약일, 건축연도(최빈값). 계약이 후보 기준(3건) 미만인 구간은 두지 않는다(1건의 "중앙값"을 보이지 않게). n은 표본 수일 뿐이고 인기 지표로 쓰지 않는다(데이터 규칙 4).
- 좌표(D1): 아파트만, OA-15818의 같은 지번 `ok` 단지로 붙인다. 단지가 여럿이면 서로 200m 안일 때만 가운데 점을 쓴다(분양·임대 따로 등록된 단지). 그 점이 그 법정동의 행정동 폴리곤 안에 있어야 붙인다. 못 붙이면 `match_miss`에 사유(`no_complex`·`ambiguous_jibun`·`point_outside_beop`)를 남긴다.
- 행정동: 법정동 매핑이 하나면 `beop_map_unique`, 여럿이면 아파트 좌표가 든 동(`point_in_polygon`), 좌표가 없으면 판정하지 않고(`shared_beop`, `adm_cd10` NULL) `building_dong`에 후보 동을 모두 둔다. S6b는 `building_dong`으로 대상 동의 건물을 고른다.
- 역 도보·점수: 좌표가 있는 건물만 S2 `dong_station_walk`(가까운 역 k개, 도보 분, 직선 km)와 S3 `score_points`를 5,000개 이하 묶음마다 한 트랜잭션으로 계산해 `building_station_walk`·`building_score`에 저장한다(요청 중에 계산하지 않는다. 점당 계산 시간은 이번에 다시 재지 않았고, 5,000개 상한도 실측 근거가 아니라 한 트랜잭션을 짧게 두려는 값이다). 도보 분(`walk_min`)은 실제 보행 경로가 아니라 직선거리 × 우회계수 1.3 ÷ 4.5km/h로 낸 **추정값**이다(S2 `commute.params`). 마이그레이션 `202610192300`의 주석은 "S2와 같은 계산"이라고만 적었지만, 로컬 DB에 이미 적용됐을 수 있고 마이그레이션 실행기가 적용한 파일의 sha256을 검사하므로 주석은 고치지 않고 코드 docstring과 이 문서에 밝힌다. 건물 잠금(세션 advisory lock)을 쥐고 돌며, 묶음마다 그 건물의 값만 지우고 넣는다. 그래서 실행 중에도 빈 점수가 보이지 않고, 중간에 실패하면 남은 건물은 예전 값(`inputs_version`)을 유지한다. S6b API는 저장된 값만 읽고, `building_score.graph_sha256`이 지금 그래프와 다르면 그 건물의 역 도보·점수를 쓰지 않는다(처음에는 `building_station_walk` 행마다 있었으나 LOW 14로 옮겼다). S6b가 건물별 통근을 계산할 때는 SQL로 후보(대상 동·예산·면적)를 먼저 좁힌 뒤 계산한다.
- 지번구분(산 여부): `rent_contract`에 열이 없다. 그래서 그 계약월을 적재한 원본 스냅샷(`load_unit.snapshot`)을 `--rent-raw` 아래에서 다시 읽고, S1b의 `natural_key`(지번구분이 해시에 들어 있다)로 찾는다. 못 찾으면 실패한다(산을 추측하지 않는다).

## 보장표

| 보장 | 근거 | 테스트 |
|---|---|---|
| 표기만 다른 같은 건물(0123·123, 부번 ''·0·0000, 본번 칸의 123-4, 산 접두)은 한 지번이다 | D2 정규화 | `test_one_building_written_differently_gets_one_jibun`, `test_blank_and_zero_sub_numbers_are_the_same_lot`, `test_san_lot_comes_from_lot_kind_or_main_prefix`, `test_jibun_variants_collapse_and_lookalike_lots_stay_apart` |
| 123-4·1234·12-34·산 123-4, 다른 유형·법정동은 다른 건물이다 | D2 정규화 | `test_lookalike_lots_stay_apart_in_the_key`, `test_same_lot_in_another_dong_or_type_is_another_building`, `test_building_key_is_pnu_plus_type_code` |
| 지번구분 1·대지 → 일반, 2·산 → 산. 블럭·빈 값은 쓰지 않는다 | 지번 체계 | `test_lot_kind_code_or_name`, `test_block_or_blank_lot_kind_is_rejected` |
| 본번 없음·숫자 아님·4자리 초과·부번이 두 칸에 다름은 사유와 함께 뺀다 | 입력 검증 | `test_unusable_jibun_is_rejected_with_a_reason` |
| 단독다가구는 건물 키가 없다 | 데이터 규칙 4, D2 | `test_detached_houses_have_no_building_key`, `test_candidates_need_three_wolse_contracts_in_the_stats_period` |
| 후보 = 기간 안 월세 3건 이상. 2건은 빠지고 3건은 들어간다. 전세·기간 밖 계약은 세지 않는다. 기준은 설정값이다 | D2 | `test_candidates_need_three_wolse_contracts_in_the_stats_period`, `test_threshold_is_configurable` |
| 모든 후보 건물에 통계 행이 하나 이상 있다. 3건이 구간마다 1·1·1건이면 후보가 아니고 `no_band_stats`에 센다 | 리뷰(santa) MEDIUM 1 | `test_every_candidate_keeps_at_least_one_band_of_stats`, `test_candidates_need_three_wolse_contracts_in_the_stats_period` |
| 건물 통계 분위수가 손 계산과 같다(월세 40·50·60·70 → 47.5·55·62.5) | 수락 기준(통계) | `test_stats_percentiles_match_hand_computation` |
| 이름이 지번뿐이거나 없으면 "<법정동> <지번> <유형>", 아니면 정규화 이름의 최빈값 | 표시 이름 | `test_display_name_*`, `test_jibun_or_missing_names_show_dong_jibun_and_type`, `test_display_name_falls_back_to_dong_jibun_and_type` |
| 공유 법정동 건물은 판정하지 않고 후보 동을 모두 남긴다 | S1b `shared_beop` 근사 | `test_shared_beop_building_lists_every_candidate_dong` |
| 아파트 좌표가 공유 법정동의 동을 정한다(`point_in_polygon`) | plan S6a "좌표로 다시 판정" | `test_apartment_point_decides_the_dong_of_a_shared_beop` |
| 아파트 매칭: 단일 단지 high, 분양·임대 두 단지 medium(가운데 점), 실패 사유 셋 | D1, 수락 기준 1 | `test_apartments_match_oa15818_by_jibun_with_a_reason_for_each_miss` |
| 아파트가 아닌 건물에는 좌표가 없다(같은 지번에 단지가 있어도). DB CHECK도 막는다 | D1 | `test_only_apartments_get_coordinates` |
| OA-15818 해석: DADDR의 857·20-2·"…940번지", 법정동 주소 우선, 단지 이름뿐이면 `no_jibun`(건너뛰고 센다, 지번을 지어내지 않는다), 좌표 못 읽음 `bad_coord`, `USE_YN` ≠ Y `inactive`, 필드 이름 변경은 오류 | 실제 샘플 행 모양 | `test_apartments.py` 해석 테스트 6개 |
| 단지의 법정동은 (구, 법정동 이름)으로 찾고, 서울 밖 좌표는 버린다 | 서울 경계 | `test_load_finds_beop_codes_by_dong_name_and_flags_unusable_complexes` |
| 좌표·법정동을 못 찾은 단지가 5%(설정값)를 넘거나 페이지 합이 `list_total_count`와 다르면 아무것도 쓰지 않는다 | 실패 감추기 방지 | `test_too_many_unplaceable_complexes_write_nothing`, `test_rows_must_add_up_to_the_api_total` |
| 같은 입력으로 다시 적재하면 결과·체크섬이 같다 | 수락 기준 3(멱등) | `test_reload_with_the_same_inputs_is_idempotent`, `test_reload_is_idempotent_and_a_halved_list_is_held` |
| 유형별 후보 수가 최고 기록의 절반 밑이면 그 유형은 교체하지 않고, 나머지를 커밋한 뒤 `LoadHeldError`. 단지 목록도 같다 | plan 3장 행 수 급감 가드 | `test_type_whose_candidates_halve_is_held_and_raises_after_commit`, `test_reload_is_idempotent_and_a_halved_list_is_held` |
| 첫 적재에 후보가 0개인 유형, 빈 `rent_stats`, 없는 원본 스냅샷, 원본에 없는 계약, 키를 못 만든 계약 5% 초과는 롤백하고 실패한다 | 실패 감추기 방지 | `test_first_load_with_an_empty_type_writes_nothing`, `test_load_needs_rent_stats_for_the_period`, `test_missing_rent_raw_snapshot_fails_loudly`, `test_contract_missing_from_its_raw_snapshot_fails_loudly`, `test_unusable_jibun_share_over_the_limit_rolls_back` |
| 한도 안의 나쁜 계약은 사유별로 세고 뺀다(매핑 없는 법정동, 지번 오류) | 보고 | `test_a_few_unusable_contracts_are_counted_and_skipped` |
| 역 도보는 좌표가 있는 건물만, S2 계산과 같다. 그래프 sha256을 남긴다 | D1, plan S6a | `test_station_walk_is_stored_only_for_buildings_with_coordinates` |
| 건물 점수는 같은 점의 S3 `score_points`와 같고, 0과 null(자료 없음)을 가른다 | S3 재사용 | `test_scores_are_s3_scores_of_the_same_point` |
| 점수는 5,000개 이하 묶음으로 나눠도 결과가 같고, 다시 돌려도 행이 늘지 않는다. 상한 밖 묶음 크기는 거부 | 성능 제약(배치) | `test_point_chunks_give_the_same_rows_and_are_capped` |
| `dong_score`가 없으면 기존 점수를 지우기 전에 멈춘다 | 실패 감추기 방지 | `test_points_refuse_to_run_without_dong_scores_and_keep_old_rows` |
| 보고: 유형별 후보 수, 아파트 좌표 매칭률, 실패 사유·목록, 행정동 판정 출처, 단지 상태, 점수 빠진 건물 | 수락 기준 1·4 | `test_report_counts_candidates_and_the_apartment_match_rate` |
| CLI `load`는 모든 단계를 하고, 다른 유형이 보류돼도 다시 쓴 아파트의 점수를 계산한 뒤 실패한다. `report`는 JSON | 운영 | `test_cli_load_runs_every_step_and_report_prints_json`, `test_cli_scores_replaced_apartments_even_when_another_type_is_held` |
| CLI `load`는 보고를 찍고, 아파트 매칭률이 95% 밑이면(`--allow-low-match`로 허용) 또는 `points_missing > 0`이면(허용 없음) 실패한다 | 리뷰(santa) MEDIUM 2, 수락 기준 1 | `test_cli_load_fails_below_the_apartment_match_target_but_still_prints`, `test_cli_load_fails_when_points_are_missing_even_with_the_override` |
| CLI `load`는 그래프 파일이 없거나, `dong_score`가 비었거나 일부 동이 빠졌거나(`adm_dong` 동 수와 다름), `--chunk-size`가 1~5,000 밖이면 단지·건물·통계·역 도보·점수를 하나도 바꾸지 않고 멈춘다 | 리뷰(santa) MEDIUM 3, 2차 MEDIUM | `test_cli_load_checks_graph_and_dong_scores_before_writing` (4가지) |
| API 사용자는 새 테이블을 읽기만 한다 | 테이블별 GRANT | `test_api_role_reads_building_tables_but_cannot_write` |
| 건물 적재는 월세 적재(S1b)와 같은 advisory lock을 먼저 잡아, 월세가 바뀌는 중에 rent_contract를 읽지 않는다 | DB 리뷰 HIGH 1 | `test_building_load_waits_for_a_running_rent_load` |
| 점수 계산은 건물 잠금을 쥐고 돌며(동시 실행 거부), 묶음마다 교체한다. 실패한 묶음 뒤의 건물은 예전 값이 남는다 | DB 리뷰 HIGH 2 | `test_points_run_refuses_while_another_points_run_is_going`, `test_failed_chunk_keeps_the_previous_rows_of_later_buildings` |
| 열린 트랜잭션이 있는 연결은 거부한다(저장점이 되어 커밋·묶음 경계가 사라지지 않게) | DB 리뷰 MEDIUM 3 | `test_loads_refuse_a_connection_with_an_open_transaction` |
| 건물 키와 필지구분·본번·부번·유형 열이 어긋나면 DB가 거부한다 | DB 리뷰 MEDIUM 4 | `test_building_key_must_match_its_columns` (4가지) |
| 계약 3건 미만 면적 구간은 통계를 두지 않는다 | DB 리뷰 MEDIUM 6 | `test_stats_percentiles_match_hand_computation` |

## TDD 증거

명령은 `backend/`에서 `TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres`로 돌렸다.

1. 주기 A — 순수 함수
   - RED(`3c01012`): `uv run pytest -q tests/test_jibun.py tests/test_apartments.py` → 수집 단계 `ModuleNotFoundError`(`sari.data.jibun`, `sari.data.apartments`).
   - GREEN(`98b4963`): 같은 명령 → 68 passed.
2. 주기 B — DB
   - RED(`da93b0b`): `uv run pytest -q tests/test_apartments.py tests/test_buildings.py` → 수집 단계 `ImportError`(`load_apartments`, `sari.data.buildings` 없음).
   - GREEN(`d0d1c90`): S6a 모듈 97개 중 94개가 처음부터 통과했다. 실패 3개는 테스트 쪽 문제였다.
     - `load_unit` 행 순서를 Python 정렬로 가정했는데 DB 정렬 규칙에서는 오피스텔이 연립다세대보다 앞이었다. 집합 비교로 고쳤다.
     - CLI 테스트 2개는 `dong_score`를 커밋하지 않아 CLI의 다른 연결이 보지 못했다. 커밋을 넣었다.
   - 전체 결과는 주기 D의 마지막 실행 값으로 대신한다(아래).

3. 주기 C — DB 리뷰(database-reviewer: HIGH 2, MEDIUM 6, LOW 6)
   - RED: `uv run pytest -q tests/test_buildings.py` → 13 failed, 20 passed. 새 테스트 8개가 의도한 이유로 실패했다: `DID NOT RAISE LockNotAvailable`, `DID NOT RAISE RuntimeError`, 묶음 실패 뒤 예전 값이 지워짐, `DID NOT RAISE ValueError`(열린 트랜잭션), `DID NOT RAISE CheckViolation` 4가지. 나머지 5개는 테스트 도우미 `_points`가 자기 자신을 부른 실수(`RecursionError`)였다. 고친 뒤 기존 테스트로 돌아왔다.
   - GREEN: 같은 명령 → 33 passed. 고친 것: HIGH 1, HIGH 2, MEDIUM 3·4·6. MEDIUM 6의 구간 최소 n은 `rent_stats`의 30건이 아니라 후보 기준과 같은 3건이다. 30건을 쓰면 건물 구간 통계가 거의 모두 사라진다(리뷰어도 3건을 권했다).

4. 주기 D — santa 적대적 리뷰(MEDIUM 3, LOW 2)
   - 작은 세계를 바꿨다: A2는 면적 구간 4·1·1건(le33 통계 하나가 남는다), R6(소공동 10, 연립다세대)은 3건이 1·1·1건이다.
   - RED(`ebe5ad7`): `uv run pytest -q tests/test_buildings.py` → 12 failed, 26 passed. 의도한 이유로 실패했다: R6이 후보로 들어감(`연립다세대` 4 ≠ 3, 통계 없는 후보 `[R6]`), `no_band_stats` 없음, CLI `load`가 보고를 찍지 않고 매칭률 0.5에도 `SystemExit`을 내지 않음, 그래프가 없거나 `dong_score`가 비었는데 단지를 다시 쓰고 건물 교체로 점수가 지워짐.
   - GREEN(`67ac8c8`): `uv run pytest -q tests/test_buildings.py tests/test_apartments.py` → 52 passed, 1 failed. 실패는 `test_type_whose_candidates_halve_is_held_and_raises_after_commit`였다. 기준 4건에서 A2(그때 3·1·1건)가 빠져 아파트 후보가 0이 되었다(`empty_type`). 테스트 의도(아파트 6 → 1 보류)를 지키려고 A2를 4·1·1건으로 고친 뒤 통과했다.
   - 마이그레이션 `202610192300`의 `building_station_walk` 주석은 고치지 않았다. 로컬 DB에 이미 적용됐을 수 있고, 실행기가 적용한 파일의 sha256을 검사한다. "직선거리 × 우회계수 추정"이라는 설명은 `buildings.py` docstring과 이 문서에 적었다.

5. 주기 E — santa 2차 리뷰(MEDIUM 1, LOW 1), S4 병합 뒤 head에서
   - RED(`c3683fb`): `uv run pytest -q tests/test_buildings.py -k before_writing` → `partial_dong_score`·`bad_chunk_size` 2개 실패. 둘 다 `(building_station_walk, building_score)` 행 수가 `(9, 3)`에서 `(0, 0)`이 되었다. `dong_score`가 0행보다 많기만 하면 통과시켜, 대표점을 옮겨 한 동이 빠진 상태나 상한 밖 `--chunk-size`가 건물 교체(CASCADE) 뒤에야 걸렸다.
   - GREEN(`cfaa22a`): `run_load`가 쓰기 전에 묶음 크기를 확인하고(`_check_chunk_size`, `compute_building_points`와 같은 함수), 빈 점 목록으로 S3 `score_points`를 불러 그 입력 검사(`dong_score` 행 수 = `adm_dong` 동 수)를 그대로 쓴다. 규칙은 `scores.py` 한 곳에 남는다. `tests/test_buildings.py` → 40 passed.

6. 주기 F — santa 3차 리뷰(LOW 2)
   - 세계 fixture가 통계 기간 중 계약이 없는 11개월을 `load_unit.row_count = 1`로 꾸며 S1b의 빠진 달 검사를 통과시켰다. RED(`0781d29`): `test_every_stats_month_is_loaded_with_its_real_contract_count` → 11개월이 `row_count` 1 ≠ 실제 0건으로 실패.
   - GREEN(`1414db4`): 꾸민 행을 지우고, 그 11개월에 단독다가구 월세 1건씩(소공동 11)을 실제 계약으로 넣어 `load_rent`가 달마다 실제 행 수로 적재한다. 단독다가구는 건물 키가 없고(D2) 적재 쿼리가 유형으로 걸러, 후보 수·뺀 사유 수가 바뀌지 않는다. S6a 테스트 → 56 passed.
   - 전체(이 PR의 마지막 실행, head `1414db4`. 이 뒤의 커밋은 문서만 바꾼다): `uv run pytest --cov=sari` → 564 passed, 1 skipped(`SARI_BENCH=1`일 때만 도는 S4 100만 건 벤치), 전체 커버리지 96.23%(3316문 중 125 미실행. `jibun.py` 100%, `buildings.py` 97%, `apartments.py` 96%). `ruff check .`·`ruff format --check .` 통과, `pyright sari` 0 errors, `requirements.txt`는 `uv export` 결과와 같다.

## 확인한 것과 못 한 것

- OA-15818 필드는 2026-10-19 샘플 API(`/sample/json/OpenAptInfo/1/5/`, `list_total_count` 2894)로 확인했다: `APT_CD`, `APT_NM`, `APT_STDG_ADDR`, `SGG_ADDR`, `EMD_ADDR`, `DADDR`, `XCRD`(경도), `YCRD`(위도), `USE_YN`. 샘플 5행 모두 `APT_STDG_ADDR`가 비었고, `DADDR`은 `857`·`20-2`·`서울시 노원구 월계2동 940번지`·단지 이름(지번 없음) 꼴이었다.
- 확인하지 못한 것: `APT_STDG_ADDR`가 채워진 행의 모양, `DADDR`에 산 지번이 어떻게 적히는지, `USE_YN`의 Y 외 값, `CMPX_CLSF`의 아파트 외 값, 좌표가 빈 행의 비율.
- OA-21276 `LOTNO_SE` 값은 샘플에서 `1`/`대지`만 봤다. `2`/`산`, `3`/`블럭`은 명세 기준 가정이고, 블럭·빈 값은 후보에서 빼고 센다.
- 실데이터로만 잴 수 있는 것: 아파트 좌표 매칭률 95% 목표(`report`의 `apartment_match_rate`), 유형별 후보 수, 무작위 100건 50m 확인(화면 대조, 좌표 저장 금지), 대량 적재 시간.

## 남은 일

DB 리뷰에서 미룬 것:
- 처리됨(PR #TBD) MEDIUM 5: 유형별 최고 후보 수(high-water)를 되돌릴 방법이 없다. `--min-contracts 1` 같은 큰 실행 뒤에는 보통 적재가 계속 보류된다. `--reset-high-water`를 두거나 단위 이름에 기준을 넣는다(`아파트@3`). → `load --reset-high-water`(`load_buildings(reset_high_water=True)`): 같은 트랜잭션에서 건물 유형의 `load_unit` 기록을 지우고 이번 후보 수로 다시 시작한다. 테스트 `test_reset_high_water_lets_a_smaller_load_replace_and_restarts_the_record`, `test_cli_load_passes_reset_high_water`
- (S6b PR에서) MEDIUM 7: `building_dong_adm_idx`를 `(adm_cd10, building_key)`로 바꿔 S6b 조회가 힙을 읽지 않게 한다.
- 처리됨(PR #TBD) MEDIUM 8: 임시 표(`s6a_building`, `s6a_contract`, `s6a_apt`)를 채운 뒤 `ANALYZE`한다. 테스트 `test_staging_tables_are_analyzed_before_the_insert_joins`, `test_staging_table_is_analyzed`(reltuples가 -1이 아니다)
- 처리됨(PR #TBD) LOW 9: `building.adm_cd10` FK는 RESTRICT라 행정동을 지우는 재적재(adm_dong)가 막힐 수 있다. 행정동 적재 뒤 건물을 다시 적재한다는 순서를 운영 문서에 적는다. → `docs/deploy.md` 5장(FK 오류 때 건물 표를 비우고 다시 적재하는 절차 포함)
- 처리됨(PR #TBD) LOW 10: `apt_complex_jibun_idx`는 약 2,900행이라 쓰이지 않는다. 지운다. → 마이그레이션 `202611031200_building_review_followups.sql`, 테스트 `test_unused_apartment_jibun_index_is_dropped`
- 처리됨(PR #TBD) LOW 11: 동 경계선 위의 점은 `min(adm_cd10)`으로 정해진다(결정적이지만 임의). → 동작은 그대로 두고 `_INSERT_BUILDINGS` 주석과 테스트 `test_point_on_a_dong_border_goes_to_the_smaller_dong_code`로 고정했다
- 처리됨(PR #TBD) LOW 12: 체크섬의 `concat_ws`가 NULL을 건너뛰어 겹칠 수 있고 `match_confidence`·통계가 빠졌다. `coalesce`로 바꾸고 열을 더한다. → 열마다 `quote_nullable`(= `coalesce(quote_literal(x), 'NULL')`, 구분자도 따옴표 안에 갇힌다). 건물 체크섬에 `match_method`·`match_confidence`·`building_stats` 행, 단지 체크섬에 모든 열을 넣었다. 테스트 `test_checksum_covers_*`, `test_checksum_tells_where_a_null_is`
- 처리됨(PR #TBD) LOW 13: `load_apartments`만 따로 돌리면 `building.geom`이 예전 단지 기준으로 남는다. `load`(단지 → 건물 → 점수 순서)로만 돌린다. → 아파트 건물이 있으면 `load_apartments`가 `AptLoadError(stale_buildings)`로 거부하고, `buildings load`만 `buildings_follow=True`로 부른다. 테스트 `test_apartments_alone_refuse_to_leave_building_points_stale`
- 처리됨(PR #TBD) LOW 14: `graph_sha256`이 `building_station_walk` 행마다 반복된다(`building_score.inputs_version`에도 있다). → 같은 마이그레이션에서 `building_score.graph_sha256`(NOT NULL, 기존 행은 역 도보 값 → `inputs_version` 순서로 채우고 둘 다 없으면 점수 행을 지워 다음 계산이 다시 만든다)로 옮기고 역 도보 열을 지웠다. 테스트 `test_graph_version_is_stored_once_per_building`, `test_graph_version_migration_keeps_existing_points`

santa 리뷰에서 다른 PR로 넘긴 것:
- (S6b PR에서) S6b 화면에서 역 도보 분을 "추정"으로 표시한다.
- 확인됨(변경 없음): `docs/plan.md`(#34) D1 헤드라인 "건물 좌표를 저장하지 않는다"를 본문(OA-15818 아파트 좌표만 저장)과 맞춘다. → 지금 plan.md D1 결정 줄이 이미 "저장하는 좌표는 OA-15818 아파트 좌표뿐이다"라 고칠 것이 없다

그 밖에:

- **S1b가 `rent_contract`에 `LOTNO_SE`를 담는다**(후속). 그러면 `buildings._lot_kinds`의 원본 재읽기와 `--rent-raw` 인자를 지운다.
- D1-A(내비게이션용DB)가 승인되면 오피스텔·연립다세대 좌표를 2단계에서 붙인다(`match_method` 값 추가).
- 실데이터 적재 뒤 `no_complex`가 많으면(단지 하나에 지번 여럿) OA-15818의 다른 주소 필드나 이름 대조를 검토한다.
