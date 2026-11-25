# S2 통근 계산 — TDD 기록 (Phase 2a, 알고리즘만)

범위: `backend/sari/commute/`(표준 라이브러리만). 실데이터(역사마스터·역간 소요시간·시간표)는 키가 없어 2b로 넘긴다. D4 = A(지하철+도보, 2026-10-19).

## 순서

| 단계 | 커밋 | 결과 |
|---|---|---|
| RED | `test: add S2 commute acceptance tests (RED)` | 수집 단계에서 `ModuleNotFoundError: sari.commute`로 2개 파일 모두 실패 |
| GREEN | `feat: S2 subway commute graph and reverse Dijkstra (GREEN)` | 새 테스트 30개 통과, 전체 46 통과·20 건너뜀(DB 테스트) |
| 리뷰 | `fix: address S2 review findings` | `ecc:python-reviewer` HIGH 2·MEDIUM 3을 회귀 테스트 7개로 먼저 실패시킨 뒤 고쳤다. 새 테스트 37개, 전체 53 통과·20 건너뜀 |
| Santa 리뷰 RED | `test: cap walk-only fallback when destination is unreachable (RED)` | 도보 상한 테스트 2개가 `MAX_WALK_ONLY_MIN` 없음으로 실패 |
| Santa 리뷰 GREEN | `fix: treat walk-only commutes over MAX_WALK_ONLY_MIN as unreachable (GREEN)` | 전체 91 통과·0 건너뜀(DB 테스트 포함, `TEST_DATABASE_URL` 설정) |

## 보장 표

| 보장 | 테스트 | 결과 |
|---|---|---|
| 도보 = 직선 km × 1.3 ÷ 4.5km/h | `test_walk_minutes_uses_detour_and_speed` | 통과 |
| 최단시간 경로 선택 | `test_shortest_route_wins` | 통과 |
| 환승 페널티는 노선이 바뀔 때만(환승역을 같은 노선으로 지나면 없음) | `test_transfer_penalty_only_on_line_change[same-line, line-change]` | 통과 |
| 지하철로 닿지 않고 도보가 `MAX_WALK_ONLY_MIN`(60분) 초과 → 도달 불가(`math.inf`) | `test_unreachable_destination_beyond_walk_cap_is_unreachable`, `test_oneway_edge_is_not_ridden_backwards` | 통과 |
| 지하철로 닿지 않아도 도보가 상한 안이면 도보만 | `test_unreachable_destination_within_walk_cap_walks` | 통과 |
| 상한을 넘는 도보는 더 느린 지하철에도 진다(후보가 아님) | `test_long_walk_over_cap_loses_to_slower_subway` | 통과 |
| 목적지 반경 1km 안에 역 없음 → 도보만 | `test_no_station_within_radius_of_destination_walks_only` | 통과 |
| 걷는 편이 빠르면 도보 | `test_walking_beats_subway` | 통과 |
| 출발역 = 도착역 → 대기·승차 없음 | `test_same_origin_and_destination_station_has_no_wait_or_ride` | 통과 |
| 코레일 구간 간선은 같은 계산식 | `test_korail_segment_edge_uses_same_math` | 통과 |
| 배차간격 없으면 기본 대기 | `test_missing_headway_uses_default_wait` | 통과 |
| 단방향 간선은 거꾸로 타지 않음 | `test_oneway_edge_is_not_ridden_backwards`, `test_oneway_edge_is_not_reversed` | 통과 |
| 가까운 역 k개·`far_from_station`(1km 초과, D4 표시) | `test_dong_station_walk_keeps_nearest_k_and_flags_far_dongs` | 통과 |
| 그래프 JSON 버전·양방향 펼침·km 유지 | `test_load_graph_reads_versioned_json_and_expands_two_way_edges` | 통과 |
| 검증 거부 16종(버전·bool 버전, 키 누락, 없는 역, 음수·NaN 분, 음수 km·환승, 배차 0, 없는 노선 2종, 역에 없는 노선, 역 중복, 좌표, 문자열 oneway, 문자열 lines) | `test_invalid_graph_is_rejected[...]` | 통과 |
| 목적지 좌표 NaN·범위 밖 거부 | `test_invalid_destination_is_rejected[nan, out-of-range]` | 통과 |
| 그래프에 없는 역을 가리키는 `dong_station_walk` 거부(그래프 버전 불일치) | `test_dong_walk_with_station_missing_from_graph_is_rejected` | 통과 |
| 역이 없는 `DongWalk`, k < 1 거부 | `test_dong_walk_needs_at_least_one_station` | 통과 |
| 고립 역 검사(가장 큰 연결 성분 밖) | `test_connected_graph_has_no_isolated_stations`, `test_isolated_stations_lists_everything_outside_main_component` | 통과 |
| 427동 계산 속도 | `test_427_dongs_on_seoul_sized_graph_is_fast`(CI 한도 1초) | 통과 |

## 성능

`uv run python -m sari.commute.bench --repeats 200` — 합성 그래프(노선 25, 역 385, 승강장 667), 동 427개, 목적지는 역 근처 무작위.

| 중앙값 | 최댓값 | 수락 기준 |
|---|---|---|
| 2.5 ms | 3.6 ms | 300 ms |

그래프 적재와 `dong_station_walk`는 콜드 스타트·사전 계산이라 재지 않았다.

리뷰 LOW로 남긴 것: 크기가 같은 연결 성분이 둘이면 어느 쪽을 본체로 볼지는 JSON 순서를 따른다(실데이터에서 고립 역 0이 목표라 영향 없음).

## 2b로 넘김

- 실데이터로 그래프 JSON 만들기(역사마스터 + 15099316 + 15057802 + OA-22750), 고립 역 0 확인
- 정확도 점검(`docs/eval/commute-accuracy.md`, 내부 일관성 + 자기 보고 10쌍, plan S2)과 파라미터 조정
- 노선별 배차간격, 역별 환승 도보 실측값
