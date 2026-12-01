-- 이전 적재기도 월 계약을 DELETE와 COPY로 교체한다. 체크섬에 없는 열이 바뀌는 경우까지
-- 기존 원본 지문을 지우고 새 적재기는 같은 트랜잭션에서 새 지문을 기록한다.
CREATE FUNCTION clear_replaced_rent_fingerprint() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  UPDATE load_unit
  SET snapshot_collected = NULL, snapshot_sha256 = NULL
  WHERE source = 'seoul-rent'
    AND (snapshot_collected IS NOT NULL OR snapshot_sha256 IS NOT NULL)
    AND unit IN (SELECT DISTINCT contract_month FROM deleted_rent_contracts);
  RETURN NULL;
END;
$$;

CREATE TRIGGER rent_contract_clear_replaced_fingerprint
AFTER DELETE ON rent_contract
REFERENCING OLD TABLE AS deleted_rent_contracts
FOR EACH STATEMENT
EXECUTE FUNCTION clear_replaced_rent_fingerprint();
