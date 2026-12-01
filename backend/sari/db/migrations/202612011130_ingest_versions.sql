-- 승인본 순서와 병합 전 개소 수를 실제 적재 행 수와 별도로 보관한다.
CREATE TABLE safety_release (
  collected               date PRIMARY KEY,
  manifest_key            text NOT NULL,
  manifest_sha256         text NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
  cctv_count_before_merge integer NOT NULL CHECK (cctv_count_before_merge > 0),
  bell_count_before_merge integer NOT NULL CHECK (bell_count_before_merge > 0)
);

GRANT SELECT, INSERT ON safety_release TO sari_write;

-- 팀이 운영 원천을 결정할 때까지 통계표별 후보만 보관한다.
CREATE TABLE rone_conversion_rate (
  source     text NOT NULL CHECK (source IN ('rone-a_2024_00160', 'rone-a_2024_00161')),
  month      date NOT NULL CHECK (extract(day FROM month) = 1),
  size_band  text NOT NULL CHECK (size_band IN ('le30', '30to60', 'gt60')),
  rate_pct   numeric(5, 2) NOT NULL CHECK (rate_pct > 0 AND rate_pct < 100),
  collected  date NOT NULL,
  PRIMARY KEY (source, month, size_band)
);

GRANT SELECT, INSERT, UPDATE ON rone_conversion_rate TO sari_write;
