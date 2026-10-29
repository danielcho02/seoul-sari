-- S1a 공간·DB 기반: 행정동(2026-07-01 기준 427개), 행정동↔법정동 매핑, 적재 단위 기록, 권한 그룹.
CREATE EXTENSION IF NOT EXISTS postgis;

-- 로그인 사용자(sari_api·sari_loader)는 비밀번호가 필요하므로 migrate.py가 환경변수로 만든다.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sari_read') THEN
    CREATE ROLE sari_read NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sari_write') THEN
    CREATE ROLE sari_write NOLOGIN;
  END IF;
END
$$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO sari_read, sari_write;

-- adm_cd10: 행안부 10자리 행정기관코드(vuski adm_cd2). 8자리 통계청 코드는 adm_cd8에만 둔다.
CREATE TABLE adm_dong (
  adm_cd10        char(10) PRIMARY KEY CHECK (adm_cd10 ~ '^11[0-9]{8}$'),
  adm_cd8         char(8) NOT NULL UNIQUE,
  sgg_cd5         char(5) NOT NULL,
  gu_name         text NOT NULL,
  dong_name       text NOT NULL,
  geom            geometry(MultiPolygon, 4326) NOT NULL CHECK (NOT ST_IsEmpty(geom)),
  rep_point       geometry(Point, 4326) NOT NULL CHECK (NOT ST_IsEmpty(rep_point)),
  -- point_on_surface: ST_PointOnSurface 초기값. S3에서 옮기면 다른 값을 넣고 재적재 때 유지한다.
  rep_point_source text NOT NULL DEFAULT 'point_on_surface',
  code_base_date  date NOT NULL CHECK (code_base_date = DATE '2026-07-01')
);
CREATE INDEX adm_dong_geom_idx ON adm_dong USING gist (geom);

CREATE TABLE adm_beop_map (
  adm_cd10   char(10) NOT NULL REFERENCES adm_dong (adm_cd10),
  beop_cd10  char(10) NOT NULL CHECK (beop_cd10 ~ '^11[0-9]{8}$'),
  beop_name  text NOT NULL,
  code_base_date date NOT NULL CHECK (code_base_date = DATE '2026-07-01'),
  PRIMARY KEY (adm_cd10, beop_cd10)
);
CREATE INDEX adm_beop_map_beop_idx ON adm_beop_map (beop_cd10);

-- 출처별 적재 단위(예: 계약월)의 행 수와 체크섬. 행 수 급감 가드와 멱등 확인에 쓴다.
CREATE TABLE load_unit (
  source     text NOT NULL,
  unit       text NOT NULL,
  row_count  integer NOT NULL CHECK (row_count >= 0),
  checksum   text NOT NULL,
  snapshot   text NOT NULL,
  loaded_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, unit)
);

-- 권한은 테이블마다 명시한다. schema_migrations·spatial_ref_sys는 쓰기 그룹도 못 바꾼다.
-- 이후 마이그레이션도 새 테이블마다 같은 GRANT를 쓴다.
GRANT SELECT ON adm_dong, adm_beop_map, load_unit TO sari_read;
GRANT SELECT, INSERT, UPDATE, DELETE ON adm_dong, adm_beop_map, load_unit TO sari_write;
GRANT SELECT ON spatial_ref_sys TO sari_read, sari_write;
