-- S1b 성능: 주거유형 부분집합별 시세를 미리 계산하고, 예산 안 거래 비율용 커버링 부분 인덱스를 둔다.
-- 전진 전용이다. 되돌릴 때는 이전 정의로 다시 만드는 새 마이그레이션을 쓰고 적재를 한 번 돌린다.

-- rent_stats는 적재마다 통째로 다시 만드는 파생 테이블이라 새 키로 다시 만든다(데이터 이전 없음).
-- 적용 직후에는 비어 있으니 적재(python -m sari.data.rent load)를 한 번 돌린다.
DROP TABLE rent_stats;

-- 행정동 × 주거유형 부분집합 × 면적 구간별 월세 계약의 월세·보증금 분위수(만원).
-- 부분집합 분위수는 유형별 값으로 합칠 수 없어 15개 부분집합을 모두 계산한다.
-- n은 선택된 대체 수준(fallback)의 표본 수다. 거래 건수를 인기 지표로 쓰지 않는다.
CREATE TABLE rent_stats (
  adm_cd10      char(10) NOT NULL REFERENCES adm_dong (adm_cd10),
  -- 주거유형 비트마스크: 아파트 1, 오피스텔 2, 연립다세대 4, 단독다가구 8. 15 = 전체('all').
  type_mask     smallint NOT NULL CHECK (type_mask BETWEEN 1 AND 15),
  area_band     text NOT NULL CHECK (area_band IN ('le33', '33to60', 'gt60')),
  rent_p25      numeric NOT NULL,
  rent_p50      numeric NOT NULL,
  rent_p75      numeric NOT NULL,
  deposit_p25   numeric NOT NULL,
  deposit_p50   numeric NOT NULL,
  deposit_p75   numeric NOT NULL,
  n             integer NOT NULL CHECK (n > 0),
  fallback      text NOT NULL CHECK (fallback IN ('dong', 'gu', 'seoul')),
  -- 여러 행정동에 걸친 법정동의 거래가 들어갔다(동 수준일 때만 true). S6a에서 건물 좌표로 나눈다.
  shared_beop   boolean NOT NULL,
  period_start  date NOT NULL,
  period_end    date NOT NULL CHECK (period_end >= period_start),
  computed_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (adm_cd10, type_mask, area_band)
);
GRANT SELECT ON rent_stats TO sari_read;
GRANT SELECT, INSERT, UPDATE, DELETE ON rent_stats TO sari_write;

-- (beop_cd10, contract_date)로 rent_contract를 거르는 쿼리가 없다(적재는 계약월, 통계는 계약일 범위).
-- 남겨 두면 적재 COPY 비용만 든다.
DROP INDEX rent_contract_beop_date_idx;

-- S4가 요청마다 계산하는 예산 안 거래 비율: 같음 조건(구간·유형) 다음 범위(계약일) 순서이고,
-- 읽는 열은 INCLUDE로 덮어 인덱스만 읽는다. 월세 계약만 담는 부분 인덱스다.
-- rent_contract는 아직 배포 전이고 migrate.py가 한 트랜잭션에서 적용하므로 CONCURRENTLY를 쓰지 않는다.
CREATE INDEX rent_contract_wolse_budget_idx
  ON rent_contract (area_band, housing_type, contract_date)
  INCLUDE (beop_cd10, deposit_man, rent_man)
  WHERE rent_kind = 'wolse';
