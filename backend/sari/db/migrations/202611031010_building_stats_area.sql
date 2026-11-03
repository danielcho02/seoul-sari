-- S6b 응답의 전용면적(docs/plan.md 부록 A `area_m2`): 건물 × 면적 구간 통계에 계약 전용면적의
-- 중앙값을 더한다. 이 열이 생기기 전에 적재한 행은 NULL이고(응답도 null), 다음 건물 적재
-- (sari.data.buildings load)가 채운다.
SET LOCAL lock_timeout = '5s';  -- 202611031000과 같은 이유
ALTER TABLE building_stats
  ADD COLUMN area_m2_p50 numeric CHECK (area_m2_p50 > 0);
SET LOCAL lock_timeout = DEFAULT;
