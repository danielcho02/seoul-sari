-- S3 리뷰 반영: 생활편의 점수를 낼 자료가 없으면(어느 대표점 600m 안에도 시설이 없음) 0 대신 NULL.
-- 0은 "주변에 없음", NULL은 "모름"이다. 202610192100은 이미 적용된 DB가 있어 고치지 않고 덧붙인다.
-- transit_score는 역 입력이 없으면 계산을 거부하므로(sari/scores.py) NOT NULL을 유지한다.
ALTER TABLE dong_score ALTER COLUMN amenity_score DROP NOT NULL;
