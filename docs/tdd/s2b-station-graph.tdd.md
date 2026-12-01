# S2b 역·그래프 실데이터 조립 — TDD 기록 (키 없는 부분만)

범위: `backend/sari/commute/sources.py`(원천 파서·열 이름 상수), `backend/sari/commute/build.py`(환승역 묶기, 시간표 → 역간 분·배차, 좌표 대조, 검증 보고, CLI, `dong_station_walk` 내보내기). 키가 필요한 수집기와 실데이터 실행은 범위 밖이다.

## 순서

| 단계 | 커밋 | 결과 |
|---|---|---|
| RED | `test: add S2b station graph build tests (RED)` | 수집 단계에서 `ImportError: cannot import name 'sources' from 'sari.commute'`로 2개 파일 모두 실패 |
| GREEN | `feat: S2b station graph build from public station data (GREEN)` | 새 테스트 32개 통과, 전체 105 통과(DB 포함). 새 모듈 커버리지 build 95%·sources 96% |
| 리뷰 | `fix: address S2b review findings` | `ecc:python-reviewer` HIGH 3·MEDIUM 2를 회귀 테스트로 먼저 실패시킨 뒤 고쳤다(아래). 새 테스트 34개, 전체 107 통과. 커버리지 build 95%·sources 96% |
| 후속 | `feat: group differently named transfer complexes` | 이름이 다른 환승역 묶기(별칭·100m 근접)와 보고 3종(`merges`, `near_unmerged`, `uncovered_lines`). 새 테스트 3개를 먼저 실패시킨 뒤 구현. 전체 110 통과, 커버리지 build 96%·sources 96% |

| 후속 RED | `test: add reproducers for stale dong walk and silent build failures (RED)` | 30개 실패(의도한 이유: `StaleDongWalkError`·`Minimums`·`CommuteBatch.dongs`·CLI 최소 개수 플래그 없음, 빈 칸이 0으로 읽힘, 빈 역사마스터가 종료 코드 0, 0분 간선 통과) |
| 후속 GREEN | `fix: reject stale dong walks and silent build failures` | 전체 124 통과(DB 포함). 커버리지 build 98%·calc 99%·graph 99%·sources 96% |

후속 2(무음 실패 제거) 보장:

| 보장 | 테스트 | 결과 |
|---|---|---|
| `load_dong_walk`는 지금 그래프 파일의 sha256(`file_sha256`)이 만들 때와 다르거나 없으면 `StaleDongWalkError`(ValueError 하위, 다시 만드는 명령 안내) | `test_dong_walk_built_for_another_graph_is_rejected[other-graph, no-graph-hash]` | 통과 |
| 대표점을 옮기거나(1e-7도 초과) 동이 생기거나 없어지면 `StaleDongWalkError` | `test_dong_walk_built_from_other_rep_points_is_rejected[moved, added, removed]` | 통과 |
| 같은 그래프·대표점이면 그대로 읽는다, 깨진 파일은 `형식 오류` ValueError | `test_dong_walk_json_round_trip_with_matching_graph_and_rep_points`, `test_malformed_dong_walk_is_a_clear_value_error` | 통과 |
| CLI `--dong-walk`가 쓴 파일은 같은 그래프로만 읽히고, 그래프를 다시 만들면 거부된다(DB) | `test_cli_dong_walk_only_loads_with_the_graph_it_was_built_from` | 통과 |
| 역간 소요시간 빈 칸 = None(0분이 아님), 소요시간·역간거리 중 하나만 비면 거부 | `test_intervals_csv_parses_minutes_seconds_and_km`, `test_intervals_reject_a_row_with_only_one_of_time_and_km[no-time, no-km]` | 통과 |
| 0/0과 빈 칸 행 모두 새 구간 | `test_interval_edges_follow_row_order_and_restart_at_zero_rows[zero, blank]` | 통과 |
| 0분 간선은 graph.py가 거부하고 조립이 멈춘다(시간표 값을 덮지 않는다) | `test_invalid_graph_is_rejected[zero-minutes]`, `test_zero_minute_interval_edge_fails_instead_of_hiding_the_timetable_value` | 통과 |
| 보고 `failures`: 역·노선·간선 최소 개수(기본 500·9·250, CLI `--min-*`) 미달, 고립 역, 맞지 않는 역간 소요시간 행. 비어야 `ok` | `test_report_fails_below_minimum_counts_and_on_unmatched_interval_rows` | 통과 |
| 빈(INFO-200) 역사마스터는 종료 코드 1, 파일을 쓰지 않는다 | `test_cli_fails_on_an_empty_station_master` | 통과 |
| 통근 결과 `mode`(subway·walk_only), 목적지 1km 안에 역이 없으면 `CommuteBatch.dest_far_from_station`(API meta) | `test_shortest_route_wins`, `test_unreachable_destination_beyond_walk_cap_is_unreachable`(후속 4에서 이름·기대값 변경), `test_no_station_within_radius_of_destination_walks_only`, `test_walking_beats_subway`, `test_same_origin_and_destination_station_has_no_wait_or_ride` | 통과 |

`commute_minutes`의 반환형이 `dict`에서 `CommuteBatch(dongs, dest_far_from_station)`로 바뀌었다(S4 API는 `.dongs`를 쓴다). 대표점은 해시 대신 walk 파일에 이미 있는 동별 좌표와 비교한다(어느 동이 바뀌었는지 오류에 나온다).

후속 보장: `test_alias_and_100m_proximity_merge_differently_named_stations`(총신대입구(이수)↔이수는 별칭으로 묶음, 다른 노선 56m는 근접으로 묶음, 167m·같은 노선·같은 이름 800m는 따로), `test_every_alias_names_two_different_normalized_stations`, `test_report_lists_merges_uncovered_lines_and_near_unmerged_pairs`(묶은 규칙, 간선 없는 노선별 역, 300m 안 미병합 후보).

## 후속 3: 경로 legs와 프런트 노선 id

프런트가 추천 동마다 실제 지하철 경로를 그리도록 백엔드가 경로를 돌려준다. 여정: 사용자는 추천 동 카드에서 "어느 역에서 몇 호선을 타고 어디서 갈아타는지"를 지도로 본다.

| 단계 | 커밋 | 결과 |
|---|---|---|
| RED | `test: add route legs and frontend line id reproducers (RED)` | calc·build 테스트는 `ImportError: cannot import name 'route_legs'`, sources 테스트 22개는 `normalize_line`이 아직 "1호선"을 돌려 실패 |
| GREEN | `feat: return subway route legs with frontend line ids` | 전체 163 통과(DB 포함), `pytest --cov=sari --cov-fail-under=80` 93.5%(calc 99%·build 98%), `pyright sari` 0 errors |

계약(contract-first): 모양은 `sari/commute/calc.py`의 `WalkLeg`·`RideLeg`·`TransferLeg` TypedDict 하나에만 둔다. S4가 이 타입을 응답 모델(`commute.legs`)에 써서 `docs/api/openapi.json`에 싣는다(부록 A 초안에는 아직 `legs`가 없다 — 계약 소유자가 추가). 분 배분 규칙: walk = 도보, ride = 그 노선 평균 대기 + 차내 시간, transfer = 환승 통로 도보 + 체감 페널티. 그래서 legs 분의 합이 통근 분과 같다.

| 보장 | 테스트 | 결과 |
|---|---|---|
| 환승 1회 경로를 정확한 모양으로 복원(표시 이름, 노선 id, stops = 역 사이 이동 수, 분 손계산 일치), JSON 직렬화 가능 | `test_route_legs_reconstruct_the_chosen_path_with_display_names` | 통과 |
| 도보만(걷는 편이 빠름·목적지 1km 안에 역 없음) → `[{"mode": "walk", "minutes": N}]` | `test_walk_only_result_is_a_single_walk_leg[walking-wins, no-station-near-dest]` | 통과 |
| 요청한 동만 복원, 계산하지 않은 동 코드는 ValueError | `test_route_legs_only_for_requested_dongs_and_unknown_codes_are_rejected` | 통과 |
| 합성 서울 크기 그래프의 목적지 5곳 × 427동: legs 분 합 = 통근 분, 환승 leg 수 = transfers, 처음·끝은 walk, ride stops ≥ 1 | `test_route_legs_match_commute_minutes_for_every_dong_on_seoul_sized_graph` | 통과 |
| 노선 표기 → 프런트 id(1~9, 신분당, 경의중앙, 공항철도, 수인분당, 경춘, 우이신설, 신림), 모르는 노선은 그대로 | `test_normalize_line_returns_frontend_line_ids[...]`, `test_frontend_line_ids_are_the_agreed_set_and_normalizing_is_idempotent` | 통과 |
| 경의선·중앙선처럼 나뉜 표기의 같은 역은 한 노선·한 환승역, 프런트에 없는 노선은 `unmapped_lines`로 보고 | `test_split_route_names_become_one_frontend_line_and_unknown_lines_are_reported` | 통과 |
| CLI로 만든 그래프의 노선 id가 "1"·"9"이고 legs가 9호선 서대문→시청, 환승, 1호선 시청→종각 | `test_cli_builds_graph_json_from_snapshots` | 통과 |

성능: `uv run python -m sari.commute.bench --repeats 200`(427동 계산 + 상위 10개 legs 복원) 중앙값 3.9ms, 최댓값 7.7ms. 수락 기준 300ms.

미확인: 1호선 밖 ROUTE 표기(별칭 표는 흔한 운행·법정 이름으로 채웠다). 실데이터 보고의 `unmapped_lines`로 확인한다.

## 후속 4: Santa 적대적 리뷰

| 단계 | 커밋 | 결과 |
|---|---|---|
| 병합 | `chore: merge S2a walk-only cap into S2b` | S2a의 도보 상한(`MAX_WALK_ONLY_MIN` 60분, 넘으면 `math.inf`)을 받았다 |
| RED | `test: reproduce dropped timetable edges, unreported self-edges, ungated coverage gaps (RED)` | 6개 실패. 따로 시작하는 측정 구간 사이의 서울역-남영 시간표 간선이 사라짐(리뷰 HIGH 재현), `timetable_skipped`·`self_edges`·`disconnected_platforms` 없음, 속도 검사 없음, 공백이 있어도 CLI 종료 코드 0 |
| GREEN | `fix: keep timetable edges between separate interval runs and gate coverage gaps (GREEN)` | 전체 170 통과(DB 포함) |
| RED | `test: mark unreachable dongs and count them in the batch (RED)` | 2개 실패(`mode`가 walk_only, `CommuteBatch.unreachable` 없음) |
| GREEN | `fix: mark unreachable dongs and expose CommuteBatch.unreachable (GREEN)` | 전체 170 통과(DB 포함, 0 건너뜀), `pytest --cov=sari` 94%(build 99%·calc 99%·graph 99%·sources 96%), `pyright sari` 0 errors |
| RED | `test: loop closure timetable pair is dropped as a skip (RED)` | 2개 실패. 2호선 순환 A..D(닫는 D→A 행 없음)의 시간표 D→A 2분 간선이 "측정 구간으로 이어진 두 역" 규칙에 버려짐(원래 HIGH가 순환선에서 남아 있었다), `timetable_filled` 없음 |
| GREEN | `fix: keep timetable pairs much shorter than the measured path as filled edges (GREEN)` | 전체 171 통과(DB 포함, 0 건너뜀), `pytest --cov=sari` 94%(build 98%), `pyright sari` 0 errors |
| 2차 RED | `test: one-way loop, teleport fills, missing timetables and per-category gap overrides (RED)` | 8개 실패: 응암순환을 양방향으로 만들어 역촌→응암이 짧게 나옴, 측정 경로 중간 역 사이 1분(나→라)이 채워짐·240km/h 시간표 간선 통과, 측정 노선 시간표가 통째로 빠져도 공백 아님, `--allow-gaps`가 범주 없이 모두 넘김 |
| 2차 GREEN | `fix: one-way loop edges, fill only between run ends, gate missing timetables, per-category --allow-gaps (GREEN)` | 전체 188 통과(DB 포함, 0 건너뜀), `pytest --cov=sari` 95%(build 99%), `pyright sari` 0 errors |
| 3차 RED | `test: allowlist-only one-way edges, mid-run loop closure fill, per-line speed cap (RED)` | 6개 실패: 방향 페이지 하나가 빠지면 시간표 추정 단방향이 측정 간선을 덮어 반대 방향이 끊김, 구간 중간 역(응암)에서 닫는 구간이 버려짐, 신분당 94km/h가 80km/h 상한에 걸림 등 |
| 3차 GREEN | `fix: one-way only from ONEWAY_SEGMENTS, plain ratio fill, per-line timetable speed cap (GREEN)` | 전체 193 통과(DB 포함, 0 건너뜀), `pytest --cov=sari` 95%(build 99%), `pyright sari` 0 errors. 2차의 run 끝 규칙과 시간표 방향 추정을 없앴다 |

| 보장 | 테스트 | 결과 |
|---|---|---|
| 시간표 쌍은 시간이 같은 노선 측정 최단 경로의 0.8배(`SKIP_PAIR_PATH_RATIO`) 이상일 때만(그 길을 다시 덮는 건너뛴 쌍) 버리고 `timetable_skipped`에 모두 남긴다. 서울역→종각 4분 ≥ 0.8 × 3.5분 | `test_timetable_skip_pair_between_interval_stations_is_dropped_and_reported` | 통과 |
| (3차) 측정 경로의 0.8배보다 짧은 시간표 쌍은 간선으로 채우고 `timetable_filled`에 남긴다(순환선 닫는 구간: 2분 vs 반대쪽 6분) | `test_loop_closure_shorter_than_the_measured_path_is_kept_and_reported` | 통과 |
| (3차) 한 구간(run) 새절→응암→…→구산의 중간 역 응암에서 닫는 구산→응암도 채운다. 단방향은 `params.ONEWAY_SEGMENTS`(응암순환)에 있는 구간만, 역촌→응암은 순환을 돌아간다 | `test_one_way_loop_from_the_allowlist_and_closure_at_a_mid_run_junction` | 통과 |
| (3차) 허용 목록에 없는데 시간표에 한 방향만 나오는 구간(방향 페이지 누락)은 양방향으로 두고 `oneway_inferred` 공백(범주별 허용 가능) | `test_missing_direction_page_keeps_edges_two_way_and_is_a_gap` | 통과 |
| (3차) 1분 순간이동(나→라 120km/h, 가→마 240km/h)은 채워지지만 7호선 상한 80km/h에 걸려 `timetable_suspect`(넘길 수 없음) | `test_one_minute_teleports_are_filled_but_caught_by_the_speed_cap` | 통과 |
| (3차) 시간표 속도 상한은 노선별: 도시철도 80km/h, 경의중앙·수인분당·경춘·공항철도·신분당 130km/h. 신분당 청계산입구→판교 7.8km 5분(약 92km/h) 통과, 2분(약 234km/h) 실패 | `test_speed_cap_is_per_line_so_shinbundang_passes_but_240_kmh_fails` | 통과 |
| 측정 노선(1~8호선)의 시간표가 통째로 빠지면 `lines_without_wait`·`stations_without_timetable`(측정 구간 역 포함) 공백 | `test_measured_line_with_no_timetable_is_a_gap` | 통과 |
| 두 역이 각각 측정 자료에 나오기만 하면(따로 시작하는 구간) 시간표 간선을 남긴다 | `test_timetable_pair_between_separate_interval_runs_is_kept` | 통과 |
| 한 환승역으로 묶여 버린 같은 노선 구간은 `self_edges`로 보고 | `test_same_line_edge_inside_one_complex_is_reported` | 통과 |
| 역간 소요시간 속도(km ÷ 분 × 60)가 15~80km/h 밖이면 `interval_suspect`(초를 분으로 읽은 값 0.7km/h, 90km/h) | `test_interval_speed_outside_15_to_80_kmh_is_suspect` | 통과 |
| `gaps`(범주 → 설명): `uncovered_lines`, `stations_without_timetable`, `unknown_timetable_stations`, `lines_without_wait`, `disconnected_platforms`, `interval_suspect`, `timetable_suspect`. 고립 역 0이어도 `ok`가 아니다 | `test_coverage_gaps_fail_the_build_even_without_isolated_stations` | 통과 |
| CLI: `gaps`가 있으면 종료 코드 1·파일 없음. `--allow-gaps 범주,범주`는 적은 범주만 넘기고 허용한 항목을 stderr에 찍는다 | `test_cli_fails_on_coverage_gaps_unless_allowed` | 통과 |
| CLI: `interval_suspect`·`timetable_suspect`·`all`·모르는 이름·빈 값은 사용법 오류(종료 코드 2) | `test_cli_never_allows_suspect_intervals_or_a_blanket_override[...]` | 통과 |
| CLI: `timetable_filled`는 실패가 아니지만 stderr에 찍는다 | `test_cli_prints_filled_timetable_pairs_without_failing` | 통과 |
| 지하철로 닿지 않고 도보가 60분을 넘으면 `mode="unreachable"`, `minutes=inf`, legs `[]`, `CommuteBatch.unreachable`에 센다 | `test_unreachable_destination_beyond_walk_cap_is_unreachable`, `test_route_legs_match_commute_minutes_for_every_dong_on_seoul_sized_graph` | 통과 |
| 상한 안 도보는 walk_only, 상한을 넘는 도보는 더 느린 지하철에 진다 | `test_unreachable_destination_within_walk_cap_walks`, `test_long_walk_over_cap_loses_to_slower_subway`, `test_walk_only_result_is_a_single_walk_leg[...]` | 통과 |

성능(2026-10-29, 3차 GREEN 뒤 재측정): `uv run python -m sari.commute.bench --repeats 50` 중앙값 2.6ms, 최댓값 5.2ms. 합성 그래프는 연결이 끊긴 부분이 있어 목적지에 따라 427동 중 89~317동이 `unreachable`이다(이전에는 긴 도보로 계산됐다).

## 열 이름 확인 상태

서울 열린데이터 샘플키(`http://openapi.seoul.go.kr:8088/sample/json/<서비스>/1/5/...`, 2026-10-19, 호출마다 5행 이하)로 확인했다. 데이터 파일은 내려받지 않았다.

| 원천 | 서비스·파일 | 열 | 상태 |
|---|---|---|---|
| 역사마스터 OA-21232 | `subwayStationMaster` | `BLDN_ID`, `BLDN_NM`, `ROUTE`(예: `1호선`), `LAT`, `LOT` | 확인. 1~5행만 받을 수 있어 1호선 밖 `ROUTE` 표기는 미확인 |
| 열차시간표 OA-22750 | `SearchSTNTimeTableByIDService`(인자 `STATION_CD/WEEK_TAG/INOUT_TAG`) | `LINE_NUM`(`01호선`), `STATION_CD`(= `BLDN_ID`), `TRAIN_NO`, `ARRIVETIME`, `LEFTTIME`, `WEEK_TAG`, `INOUT_TAG`, `EXPRESS_YN` | 확인. 시각 `00:00:00` = 값 없음. `EXPRESS_YN` D = 급행(9호선 E열차), G = 일반 |
| 서울교통공사 역 좌표 15099316 | data.go.kr 파일 | `호선`, `역명`, `위도`, `경도` | 미확인(가정) |
| 역간 소요시간 15057802 | data.go.kr 파일 | `호선`, `역명`, `소요시간`(분:초), `역간거리(km)`, 행 순서 = 노선 순서, 0/0 또는 둘 다 빈 칸인 행 = 구간 시작 | 미확인(가정) |

시간표 적용 범위(샘플키로 본 것): 코레일 1호선 구간(구로 1701, 영등포 1006)과 9호선(여의도 4115)은 행이 있다. 추측한 코드·외부코드로 부른 경의중앙·신분당·공항철도·수인분당·우이신설·경춘은 `INFO-200`(데이터 없음)이었다. 코드를 몰라서인지 자료가 없어서인지는 키 수집 때 역사마스터 전체 코드로 확인한다(plan S2 위험 항목).

## 보장 표

| 보장 | 테스트 | 결과 |
|---|---|---|
| 역사마스터 API 응답(실제 샘플 행) 파싱, 호선 정규화 | `test_station_master_rows_are_parsed_from_the_api_payload` | 통과 |
| 좌표 빈 값·범위 밖·열 누락 거부 | `test_station_master_rejects_bad_rows[...]` | 통과 |
| API 오류 응답 거부, INFO-200은 빈 목록 | `test_api_error_result_is_rejected_and_no_data_is_empty` | 통과 |
| 시간표: 출발 시각, 종착역은 도착 시각, 급행·요일 표시 | `test_timetable_uses_departure_and_falls_back_to_arrival_at_terminal`, `test_timetable_rejects_a_row_without_any_time` | 통과 |
| 15099316 CSV(CP949) 파싱 | `test_metro_coords_csv_in_cp949_is_parsed_with_normalized_line` | 통과 |
| 15057802 분:초·km 파싱, 잘못된 시간 거부 | `test_intervals_csv_parses_minutes_seconds_and_km`, `test_intervals_reject_bad_time[...]` | 통과 |
| 역명·호선 정규화 | `test_normalize_name[...]`, `test_normalize_line[...]` | 통과 |
| 같은 이름 300m 안 = 환승역 하나, 2km 떨어진 같은 이름(양평)은 따로 | `test_same_name_within_300m_is_one_complex_but_2km_apart_is_not` | 통과 |
| 시간표 역간 분 = 평일 07~09시 일반열차 연속 차이의 중앙값, 급행·주말·시간대 밖 제외 | `test_timetable_minutes_are_median_of_consecutive_differences_without_express` | 통과 |
| 배차 = 역·방향별 간격 중앙값의 중앙값, 대기 = 절반 | `test_headway_is_median_weekday_morning_gap_and_wait_is_half` | 통과 |
| 역간 소요시간 행 순서 간선, 0/0 행에서 새 구간, 못 찾은 역명 보고 | `test_interval_edges_follow_row_order_and_restart_at_zero_rows` | 통과 |
| 좌표 대조(200m 초과·못 찾은 행 보고) | `test_coordinate_cross_check_reports_far_and_unmatched_rows` | 통과 |
| 조립한 JSON을 graph.py가 읽고 calc.commute_minutes가 환승 1회 경로를 낸다. 시간표 간선 km = 좌표 직선거리 | `test_built_graph_loads_and_runs_commute_with_a_transfer` | 통과 |
| 보고: 고립 역, 배차 없는 노선, 서울 경계 상자 밖 역 | `test_report_lists_isolated_stations_lines_without_wait_and_outside_seoul` | 통과 |
| CLI: 스냅샷 → 그래프 JSON + 보고 출력 | `test_cli_builds_graph_json_from_snapshots` | 통과 |
| CLI: 고립 역이 있으면 종료 코드 1, 파일을 쓰지 않는다 | `test_cli_fails_and_writes_nothing_when_a_station_is_isolated` | 통과 |
| CLI: 빠진 출처 거부 | `test_cli_rejects_missing_source` | 통과 |
| `dong_station_walk` JSON 쓰기·읽기, 그래프 sha256·대표점 확인 | 아래 후속 2 표 | 통과 |
| adm_dong 대표점 읽기(DB) | `test_rep_points_are_read_from_adm_dong` | 통과 |
| (리뷰, 후속 4에서 규칙 변경) 같은 노선 측정 경로를 다시 덮는 시간표 쌍(건너뛴 쌍)만 버린다. 역간 소요시간 밖 역과의 구간은 남긴다 | `test_timetable_skip_pair_between_interval_stations_is_dropped_and_reported` | 통과 |
| (리뷰) 시간표·역간 소요시간이 모두 없는 역 보고 | `test_report_lists_isolated_stations_lines_without_wait_and_outside_seoul` | 통과 |
| (리뷰) 역간 소요시간 구간의 직선거리가 km × 2 + 0.3보다 길면 보고(행 순서 가정 점검) | `test_interval_edge_far_longer_than_stated_km_is_reported` | 통과 |
| (리뷰) 역간 소요시간 빈 칸 = 0(노선 첫 역), 오류에 역명 포함 | `test_intervals_csv_parses_minutes_seconds_and_km` | 통과 |

리뷰에서 고치지 않은 것: 페이지 행 수와 `list_total_count` 대조(페이지마다 값이 전체 건수라 파일 단위로는 맞출 수 없다, 수집기 manifest `row_count`로 본다). `00:00:00`을 자정 출발로 볼 수 없는 문제(07~09시만 써서 영향 없음). `DATABASE_URL`이 없으면 이제 KeyError로 멈춘다.

## 가정과 한계

- 이름이 다른 환승역은 `TRANSFER_ALIASES`(현재 이수→총신대입구 하나)나 100m 근접 규칙으로만 묶인다. 100~300m 떨어진 다른 이름 쌍은 `near_unmerged`로 보고되니 실데이터에서 확인하고 확실한 것만 별칭에 더한다. 미확인 후보: 1호선 용산↔4호선 신용산(공식 환승 아님), 공항철도 서울역↔1·4호선 서울역(같은 이름이나 300m를 넘을 수 있음).
- 환승 도보는 모두 params 기본값(3분)이다. 역별 실측값은 없다.
- 시간표 간선 km는 좌표 직선거리라 실제 선로 거리보다 짧다(추천 엔진 검증의 운임에 영향).
- 역사마스터가 코레일 1호선 구간 역을 `1호선`이 아닌 다른 이름으로 담으면, 노선이 바뀌는 쌍으로 보고 간선을 만들지 않는다. 그러면 고립 역 검사에서 드러난다.
- 같은 환승역 안에 같은 노선 승강장이 둘이면 그 사이 간선은 버리고 `self_edges`로 보고한다.
- 채우기는 측정 경로의 80%보다 빠르면 한다. 틀린 짧은 값은 노선별 속도 상한만 잡는다. 실데이터 보고와 CLI stderr의 `timetable_filled`를 확인한다.
- 시간표 간선 속도 검사는 노선별 상한(`params.TIMETABLE_MAX_KMH`)만 본다. km가 좌표 직선거리라 선로보다 짧아서, 15km/h 하한은 짧은 역간에서 정상 값도 걸린다(합성 데이터 9호선 시청→광화문 0.67km/3분 = 13km/h).
- 단방향 간선은 `params.ONEWAY_SEGMENTS`(지금은 6호선 응암순환)뿐이다. 시간표에 한 방향만 나오는 다른 구간은 `oneway_inferred`로 막히니, 실제 단방향이면 근거와 함께 허용 목록에 더하고 방향 페이지 누락이면 다시 수집한다.

## 키 수집 후 할 일

- 수집기(범위 밖)로 `raw/seoul-station-master`, `raw/seoul-timetable`(역 × 평일 × 방향), `raw/seoul-metro-coords`, `raw/seoul-metro-intervals` 스냅샷을 만든다.
- 15099316·15057802 실제 열 이름을 확인하고 `sources.py` 상수를 고친다.
- `uv run python -m sari.commute.build <폴더...> --dong-walk`로 고립 역 0, 배차 없는 노선, 좌표 불일치, 못 찾은 역명 보고를 확인한다.
- 정확도 점검(`docs/eval/commute-accuracy.md`, 공식 역간 구간과 내부 일관성, 카카오맵 앱 대조 없음, plan S2).



## 후속 5: 실데이터 수집 및 통근 그래프 구축 (2026-11-27)

### 원천 데이터 확보

| 원천 | 데이터 식별자 | 수집 결과 |
|---|---|---|
| 서울시 지하철 역사마스터 | OA-21232 | 784행 |
| 서울시 지하철 열차시간표 | OA-101 | 159,017행, JSON 1,296개 |
| 서울교통공사 역 좌표 | 15099316 | CSV 276행 |
| 서울교통공사 역간거리 및 소요시간 | OA-12034 | CSV 279행 |
| 전국도시철도운행정보표준데이터 | 15013206 | XLSX 223,425행 중 대상 노선 정차 기록 48,447개 변환 |

기존 문서의 원천 식별자는 초기 설계 및 샘플 확인 당시의 기록이며, 실제 구축에는 위 원천을 사용했다.

#### 계획 원천과 실제 구축 원천의 구분

초기 설계에서는 역간 소요시간 15057802와 열차시간표
OA-22750을 사용하도록 계획하였다.

2026-11-27 실데이터 구축에 사용한 스냅샷의 manifest에는
역간 거리 및 소요시간 OA-12034, 서울시 열차시간표 OA-101이
원천으로 기록되어 있다.

서울시 열차시간표 최초 수집본은 JSON 1,294개,
158,795행이며, 보완 시간표는 JSON 1,296개,
159,017행이다.

보완 과정에서 까치산역 2호선(API 역사 코드 0200)의
평일 양방향 시간표 파일 두 개와 총 222행을 추가하였다.

- `tt_0200_1_1_0001.json`
- `tt_0200_1_2_0001.json`

기존 1,294개 파일은 두 manifest에 기록된 SHA-256 비교에서
변경되지 않았음을 확인하였다.

실제 시간표 수집에는 `SearchSTNTimeTableByIDService`를
사용하였으며, 스냅샷의 출처 URL은 OA-101로 기록되어 있다.
최초 수집본과 보완 수집본은 별도로 보존한다.

전국 철도 시간표(15013206)는 XLSX 원본 223,425행을
원천 스냅샷으로 보관하며 manifest의 SHA-256을 검증한
후 그래프 생성에 사용한다.

#### 원천 스냅샷 기반 그래프 재현 검증

전국 철도 XLSX를 manifest 기반 원천 스냅샷으로
전환한 뒤 기존 원천 데이터를 사용하여 별도의
출력 경로에서 그래프를 재생성하였다.

- 역: 544개
- 간선: 639개
- 노선: 16개
- 그래프 생성 종료 코드: 0
- failures 및 gaps: 없음
- 기존 운영 그래프와 재생성 그래프의 SHA-256 일치
- SHA-256:
  `D485E9B800A7980C724E80F4DACB67055DB7CB938405FD1558864572F70DC3EF`

기존 운영 그래프는 변경하지 않았다.
이번 검증은 그래프 JSON 자체를 대상으로 하였으며,
행정동 도보 데이터 재생성 및 독립적인 원천 데이터
정확도 검증은 포함하지 않았다.

### 수집 및 정제 정책

- `commute/collect.py`: 페이지 단위 수집, 재시도, 로컬 캐시, API 총건수 대조 및 SHA256 기반 스냅샷 무결성 검증.
- `commute/national_timetable.py`: 전국 철도 XLSX의 원천별 시간표 형식 파싱, 역사 매핑, 운행 방향 판별 및 기존 시간표 통합.
- 서울시 API에서 시간표를 확보하지 못한 경의중앙·경춘·공항철도·수인분당·신림·신분당·우이신설과 7호선 연장 구간을 XLSX로 보완한다.
- 법정 노선명을 실제 운행 노선에 맞게 정규화하고 공용 승강장을 보완한다.
- 서로 다른 원천의 시간표는 배차 간격 계산 시 혼합하지 않는다. 동일 역사에서는 기존 서울시 API를 우선한다.
- 원본 파일은 변경하지 않고 가공 단계에서 정제한다.

### 역사 및 간선 보정

| 대상 | 처리 내용 |
|---|---|
| 당고개·뚝섬유원지 | 불암산·자양으로 역명 정규화 |
| 2·5호선 분기 구간 | CSV 행 순서만으로 잘못 연결되는 분기 간선 보정 |
| 서울역 1호선 | 1001 → 0150 통합 |
| 지축 3호선 | 1949 → 0309 통합 |
| 7호선 연장 9개 역사 | 2753~2761 → 3753~3761 통합 |
| 까치산 2호선 | 공식 좌표 CSV로 역사 보완, API 코드 0200으로 평일 양방향 시간표 222행 추가 |
| 4호선 비인접 간선 | 산본–상록수, 상록수–중앙, 중앙–초지, 안산–정왕 시간표 추정 간선 제외 |

까치산 추가 수집 시 기존 시간표 JSON 1,294개를 보존하고, 추가 파일 2개를 포함한 보완 스냅샷을 별도로 생성했다.

### 서비스 지원 범위 및 제한 사항

- 평일 07:00~09:00 일반열차 기준 통근시간을 계산한다.
- 프런트엔드 지원 노선 16개를 대상으로 한다.
- 경강선, 김포골드라인, 서해선, 수도권 광역급행철도, 에버라인선, 의정부선, 인천1호선, 인천2호선은 현재 서비스 그래프에서 제외한다.
- 임진강(1285), 운천(1286)은 확보한 평일 시간표에서 분석 시간대 운행편이 확인되지 않아 서비스 그래프에서 제외한다. 원천 데이터는 보존한다.
- 경춘선 청량리 → 회기 → 중랑 → 상봉 구간은 분석 시간대에 정방향 1편, 역방향 0편이 확인되어 단방향 간선으로 설정한다. 전일 단방향 운행을 의미하지 않는다.
  - 원천: 전국도시철도운행정보표준데이터(15013206).
  - 수집일: 2026-11-27, 경춘선 데이터 기준일: 2026-05-31.
  - 원천 XLSX SHA-256: `218f76dd53c4b9e1f248a8e07ab6879763495958714ee377761944e40cd94bc4`.
  - 평일 일반열차 K8015의 정차 시각은 청량리 07:15, 회기 07:18:30, 중랑 07:21:30, 상봉 07:24이다.
  - 각 구간의 출발 시각을 기준으로 07:00~09:00 운행편을 집계하였다.
  - 전일 기준 세 구간 모두 정방향 10편, 역방향 10편이 확인되었다.
  - manifest의 SHA-256을 검증한 원천 XLSX에서 운행편을 재집계하여 기존 설정 근거를 재확인하였다.
  - 회귀 테스트: `test_gyeongchun_morning_oneway_segments`.
- 경춘선의 해당 구간처럼 운행 빈도가 낮은 구간에서는 노선 대표 배차 간격을 적용한 대기시간이 실제 대기시간보다 짧게 추정될 수 있다.
- 원천별 데이터 기준일이 다르므로 최신 실제 운행 현황과 차이가 있을 수 있다.
- 검증 보고 통과는 그래프 구조 및 데이터 충족 조건을 만족했다는 의미이며, 실제 통근시간 정확도까지 보장하지 않는다.

### 실데이터 구축 결과

| 검증 항목 | 결과 |
|---|---:|
| 그래프 대상 역사 레코드 | 653 |
| 그래프 역 | 544 |
| 간선 | 639 |
| 지원 노선 | 16 |
| 고립 역 | 0 |
| 미매핑 노선 | 0 |
| 시간표 없는 역사 | 0 |
| 연결되지 않은 승강장 | 0 |
| failures | 없음 |
| gaps | 없음 |
| CLI 종료 코드 | 0 |

최소 개수 조건 및 기존 실패·누락 검증 기준을 완화하지 않았으며, `--allow-gaps`를 사용하지 않았다.

### 행정동별 도보 데이터

로컬 PostGIS의 `adm_dong` 대표점 427개를 기준으로 가까운 역 3개와 도보 소요시간을 계산했다.

| 가공 파일 | 크기 |
|---|---:|
| commute_graph_v1.json | 96,712 bytes |
| dong_station_walk_v1.json | 87,977 bytes |

그래프 SHA256, 행정동 코드, 대표점 좌표 및 가까운 역 존재 여부를 검증했다.

### 검증 결과

- Ruff 검사 통과.
- 통근 관련 pytest 150개 통과(DB 테스트 포함).
- DB 테스트 종료 후 기존 개발용 DB의 행정동 427개 유지 확인.
- Lambda 소스 패키지에 복사된 두 가공 파일과 원본의 SHA256 일치 확인.

### AWS 배포 방식

원천 데이터는 로컬에 보관하고 가공 JSON 두 개만 기존 Lambda 배포 패키지에 포함한다.

API Lambda는 `SARI_COMMUTE_GRAPH`, `SARI_DONG_WALK` 환경변수로 배포 패키지 내부 파일을 읽는다. 기존 파일 로딩 및 무결성 검증 기능을 유지한다.

AWS RDS 대표점과의 일치 여부 및 배포된 추천 API 정상 응답은 배포 후 검증한다.