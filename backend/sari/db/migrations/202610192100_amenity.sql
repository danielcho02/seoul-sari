-- S3 편의시설·교통 접근성: 시설 점, 버스정류장, 행정동 점수.
-- 역 좌표는 S2(station) 소유라 여기서 만들지 않는다. 점수 계산 때 인자로 받는다(sari/scores.py).

-- 생활편의 시설. 출처: 소상공인 상가(상권)정보(15083033), 이후 심평원(15001698·15001673) 보강.
CREATE TABLE amenity (
  source     text NOT NULL,
  source_id  text NOT NULL,
  category   text NOT NULL CHECK (category IN
               ('convenience_store', 'supermarket', 'cafe', 'restaurant', 'clinic', 'pharmacy')),
  name       text NOT NULL,
  geom       geometry(Point, 4326) NOT NULL,
  base_date  date NOT NULL,
  PRIMARY KEY (source, source_id)
);
-- 반경 검색은 ST_DWithin(geom::geography, …, 미터)라 geography 식 인덱스를 쓴다.
CREATE INDEX amenity_geog_idx ON amenity USING gist ((geom::geography));
-- 대표점 점검(폴리곤 안 상가)은 geometry 인덱스를 쓴다.
CREATE INDEX amenity_geom_idx ON amenity USING gist (geom);

-- 서울시 버스정류소 위치정보(OA-15067). id는 노드 ID.
CREATE TABLE bus_stop (
  id         text PRIMARY KEY,
  name       text NOT NULL,
  geom       geometry(Point, 4326) NOT NULL,
  base_date  date NOT NULL
);
CREATE INDEX bus_stop_geog_idx ON bus_stop USING gist ((geom::geography));

-- 행정동 대표점 기준 점수. 계산식은 docs/tdd/s3-scores.tdd.md.
CREATE TABLE dong_score (
  adm_cd10        char(10) PRIMARY KEY REFERENCES adm_dong (adm_cd10) ON DELETE CASCADE,
  amenity_score   double precision NOT NULL CHECK (amenity_score BETWEEN 0 AND 100),
  transit_score   double precision NOT NULL CHECK (transit_score BETWEEN 0 AND 100),
  amenity_counts  jsonb NOT NULL,  -- 카테고리 → 600m 안 시설 수
  transit_inputs  jsonb NOT NULL,  -- 가장 가까운 역 거리·도보 분, 800m 역·노선 수, 300m 정류장 수
  inputs_version  text NOT NULL,   -- 역 데이터 버전 + 적재 스냅샷
  computed_at     timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT ON amenity, bus_stop, dong_score TO sari_read;
GRANT SELECT, INSERT, UPDATE, DELETE ON amenity, bus_stop, dong_score TO sari_write;
