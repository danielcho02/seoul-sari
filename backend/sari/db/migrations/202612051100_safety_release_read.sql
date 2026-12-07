-- 조회 API가 동 점수의 발행 지문을 최신 승인본과 대조할 수 있게 한다.
GRANT SELECT (collected, manifest_key, manifest_sha256) ON safety_release TO sari_read;
