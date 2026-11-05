-- S6a DB 리뷰 후속(docs/tdd/s6a-buildings.tdd.md "남은 일" LOW 10·14).

-- 운영 표를 ALTER한다. API 읽기가 잠금을 오래 쥐고 있으면 기다리지 않고 실패한다(다시 실행한다).
-- SET LOCAL이라 이 적용 트랜잭션이 끝나면 사라진다.
SET LOCAL lock_timeout = '5s';

-- LOW 10: 단지 약 2,900행이라 플래너가 이 인덱스를 쓰지 않는다(건물 매칭은 해시 조인).
DROP INDEX apt_complex_jibun_idx;

-- LOW 14: 그래프 버전을 역 도보 행(건물마다 k개)마다 두지 않고 건물마다 한 번 building_score에
-- 둔다. 역 도보와 점수는 같은 묶음 트랜잭션에서 함께 쓰이므로 같은 그래프로 계산된 값이다.
-- S6b는 building_score.graph_sha256이 지금 그래프 파일과 다르면 그 건물의 역 도보·점수를 쓰지 않는다.
ALTER TABLE building_score ADD COLUMN graph_sha256 text;

UPDATE building_score s SET graph_sha256 = w.graph_sha256
FROM (SELECT DISTINCT ON (building_key) building_key, graph_sha256
      FROM building_station_walk ORDER BY building_key, rank) w
WHERE w.building_key = s.building_key;

-- 역 도보 행이 없는 점수는 inputs_version("graph=<sha>;dong_score=…")에서 읽는다.
UPDATE building_score SET graph_sha256 = substring(inputs_version FROM '^graph=([^;]+);')
WHERE graph_sha256 IS NULL;

-- 그래도 모르는 점수는 어느 그래프 값인지 보장할 수 없다. 파생값이라 지우고 다음 점수 계산
-- (buildings load)이 다시 만든다. 그 사이 보고서의 points_missing이 센다.
DELETE FROM building_score WHERE graph_sha256 IS NULL;
-- 점수 행이 없는 건물의 역 도보는 열을 지우면 어느 그래프 값인지 알 수 없다. 함께 지운다.
DELETE FROM building_station_walk w
WHERE NOT EXISTS (SELECT 1 FROM building_score s WHERE s.building_key = w.building_key);

ALTER TABLE building_score ALTER COLUMN graph_sha256 SET NOT NULL;
ALTER TABLE building_station_walk DROP COLUMN graph_sha256;
