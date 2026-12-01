-- 임대차 계약월과 심평원 자료의 원본 버전. 기존 행에는 이전 원본 해시가 없다.
ALTER TABLE load_unit
  ADD COLUMN snapshot_collected date,
  ADD COLUMN snapshot_sha256 text CHECK (snapshot_sha256 ~ '^[0-9a-f]{64}$');
