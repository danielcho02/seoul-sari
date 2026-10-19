-- 적재 단위별 최고 행 수(high-water mark). 행 수 급감 가드가 직전 값이 아니라 최고 값과 비교해
-- 조금씩 줄어드는 적재(1000 → 501 → 251 …)가 기준을 끌어내리지 못하게 한다(S1b).
-- 이 열을 쓰지 않는 출처(adm_dong 등)와 이전 행은 NULL이다. 권한은 load_unit 테이블 GRANT를 따른다.
ALTER TABLE load_unit ADD COLUMN max_row_count integer CHECK (max_row_count >= row_count);
