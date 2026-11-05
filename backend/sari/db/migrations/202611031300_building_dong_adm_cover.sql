-- S6a 리뷰 MEDIUM 7 (docs/tdd/s6a-buildings.tdd.md): S6b 건물 추천은 "대상 행정동 안의 건물 키"만
-- 읽는다. (adm_cd10)만 있는 인덱스는 키를 얻으려고 힙을 읽으므로 (adm_cd10, building_key)로 바꿔
-- 인덱스만 읽게 한다(Index Only Scan). 기본 키 (building_key, adm_cd10)는 건물 → 동 방향이라
-- 동 → 건물 조회에는 쓰이지 않는다.
-- 적용기가 모든 파일을 한 트랜잭션에서 돌리므로 CONCURRENTLY는 쓰지 않는다. building_dong은 건물
-- 수(수만 행) 정도라 잠금 시간이 짧다.
-- 건물 적재가 오래 잡고 있으면 기다리는 동안 API 읽기가 뒤에 줄 서므로 5초에 포기한다(다시
-- 실행). 적용기가 한 트랜잭션에서 돌리므로 SET LOCAL은 커밋까지 간다. 끝에서 되돌린다.
-- 인덱스만 읽기(Index Only Scan)는 가시성 맵이 채워져야 힙을 건너뛴다. 적재(DELETE/INSERT) 뒤에는
-- autovacuum(PG13+ 삽입 기준 포함)이 채운다. 적재 역할은 소유자가 아니라 VACUUM을 못 한다.
SET LOCAL lock_timeout = '5s';
DROP INDEX building_dong_adm_idx;
CREATE INDEX building_dong_adm_idx ON building_dong (adm_cd10, building_key);
SET LOCAL lock_timeout = DEFAULT;
