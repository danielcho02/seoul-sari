-- S10a 방범시설 및 행정동 방범시설 분포 대리지표.

CREATE TABLE safety_facility (
  source        text NOT NULL,
  source_id     text NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('cctv', 'bell')),
  purpose       text NOT NULL,
  camera_count  integer CHECK (camera_count >= 0),
  geom          geometry(Point, 4326) NOT NULL,
  base_date     date NOT NULL,
  PRIMARY KEY (source, source_id),
  CHECK (kind = 'cctv' OR camera_count IS NULL)
);

CREATE INDEX safety_facility_geog_idx
  ON safety_facility USING gist ((geom::geography));

CREATE INDEX safety_facility_geom_idx
  ON safety_facility USING gist (geom);

CREATE TABLE dong_safety_score (
  adm_cd10        char(10) PRIMARY KEY
                  REFERENCES adm_dong (adm_cd10) ON DELETE CASCADE,
  safety_score    double precision
                  CHECK (safety_score BETWEEN 0 AND 100),
  facility_counts jsonb NOT NULL,
  inputs_version  text NOT NULL,
  computed_at     timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT ON safety_facility, dong_safety_score
  TO sari_read;

GRANT SELECT, INSERT, UPDATE, DELETE
  ON safety_facility, dong_safety_score
  TO sari_write;