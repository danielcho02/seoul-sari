-- 서울 전역 범위를 검증한 원천만 기존 생활시설 집계를 대체할 수 있다.
ALTER TABLE load_unit ADD COLUMN citywide_verified boolean NOT NULL DEFAULT false;

-- 구 적재기가 롤백 중 새 계약 스냅샷을 쓰면 직전 코드가 보관한 원본 지문을 무효화한다.
CREATE FUNCTION clear_stale_rent_fingerprint() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.snapshot, NEW.checksum) IS DISTINCT FROM (OLD.snapshot, OLD.checksum)
     AND (NEW.snapshot_collected, NEW.snapshot_sha256)
         IS NOT DISTINCT FROM (OLD.snapshot_collected, OLD.snapshot_sha256) THEN
    NEW.snapshot_collected := NULL;
    NEW.snapshot_sha256 := NULL;
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER load_unit_clear_stale_rent_fingerprint
BEFORE UPDATE OF snapshot, checksum ON load_unit
FOR EACH ROW WHEN (NEW.source = 'seoul-rent')
EXECUTE FUNCTION clear_stale_rent_fingerprint();
