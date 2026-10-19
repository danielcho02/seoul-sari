-- S1b 월세 시세: 정제 거래(법정동 기준 한 번만 저장), 행정동 시세 통계, 전월세전환율.

-- 정제 거래. 신규 계약만 들어온다(신규·갱신 빈 값은 설정으로 넣었을 때만 NULL).
-- 단독다가구는 지번이 없어 jibun_* 가 NULL이다(법정동 단위까지만 쓴다).
CREATE TABLE rent_contract (
  natural_key    char(64) PRIMARY KEY,  -- 원본 행 전체의 sha256(완전 중복 제거)
  contract_month char(7) NOT NULL CHECK (contract_month ~ '^[0-9]{4}-[0-9]{2}$'),
  beop_cd10      char(10) NOT NULL CHECK (beop_cd10 ~ '^11[0-9]{8}$'),
  housing_type   text NOT NULL
                 CHECK (housing_type IN ('아파트', '오피스텔', '연립다세대', '단독다가구')),
  jibun_main     text,
  jibun_sub      text,
  floor          integer,
  building_name  text,
  build_year     integer,
  area_m2        numeric(8, 2) NOT NULL CHECK (area_m2 > 0),
  area_band      text NOT NULL GENERATED ALWAYS AS (
                   CASE WHEN area_m2 <= 33 THEN 'le33'
                        WHEN area_m2 <= 60 THEN '33to60'
                        ELSE 'gt60' END) STORED,
  deposit_man    integer NOT NULL CHECK (deposit_man >= 0),
  rent_man       integer NOT NULL CHECK (rent_man >= 0),
  rent_kind      text NOT NULL GENERATED ALWAYS AS (
                   CASE WHEN rent_man = 0 THEN 'jeonse' ELSE 'wolse' END) STORED,
  contract_date  date NOT NULL,
  new_renewal    text CHECK (new_renewal IN ('신규', '갱신')),
  CHECK (contract_month = to_char(contract_date, 'YYYY-MM')),
  CHECK (housing_type <> '단독다가구' OR (jibun_main IS NULL AND jibun_sub IS NULL))
);
CREATE INDEX rent_contract_month_idx ON rent_contract (contract_month);
CREATE INDEX rent_contract_beop_date_idx ON rent_contract (beop_cd10, contract_date);

-- 행정동 × 유형(4종 + all) × 면적 구간별 월세 계약의 월세·보증금 분위수(만원).
-- n은 선택된 대체 수준(fallback)의 표본 수다. 거래 건수를 인기 지표로 쓰지 않는다.
CREATE TABLE rent_stats (
  adm_cd10      char(10) NOT NULL REFERENCES adm_dong (adm_cd10),
  housing_type  text NOT NULL
                CHECK (housing_type IN ('아파트', '오피스텔', '연립다세대', '단독다가구', 'all')),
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
  PRIMARY KEY (adm_cd10, housing_type, area_band)
);

-- R-ONE 전월세전환율(서울, 규모 3구간: 30㎡ 이하 / 30~60㎡ / 60㎡ 초과). 자치구 단위는 없다.
CREATE TABLE conversion_rate (
  region     text NOT NULL DEFAULT '서울',
  month      date NOT NULL CHECK (extract(day FROM month) = 1),
  size_band  text NOT NULL CHECK (size_band IN ('le30', '30to60', 'gt60')),
  rate_pct   numeric(5, 2) NOT NULL CHECK (rate_pct > 0 AND rate_pct < 100),
  snapshot   text NOT NULL,
  PRIMARY KEY (region, month, size_band)
);

GRANT SELECT ON rent_contract, rent_stats, conversion_rate TO sari_read;
GRANT SELECT, INSERT, UPDATE, DELETE ON rent_contract, rent_stats, conversion_rate TO sari_write;
