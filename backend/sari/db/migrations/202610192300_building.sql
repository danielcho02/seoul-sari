-- S6a 건물·단지 후보 (docs/plan.md 6장 D1·D2·D3 결정).
-- D1: 건물 좌표는 OA-15818(공공누리 1유형)로 맞춘 아파트만 저장한다. 나머지는 동 대표점 값을 쓴다.
-- D2: 후보 유형은 아파트·오피스텔·연립다세대. 단독다가구는 동 시세에만 쓴다.
-- D3: 세대수는 저장하지 않는다.

-- 서울시 공동주택 아파트 정보(OA-15818, OpenAptInfo). status가 ok인 단지만 건물 매칭에 쓴다.
CREATE TABLE apt_complex (
  apt_cd     text PRIMARY KEY,
  name       text NOT NULL,
  sgg_name   text NOT NULL,
  emd_name   text NOT NULL,
  address    text NOT NULL,  -- 지번을 찾은 원문(APT_STDG_ADDR, 거기 없으면 DADDR)
  beop_cd10  char(10) CHECK (beop_cd10 ~ '^11[0-9]{8}$'),  -- 구·법정동 이름으로 찾은 코드
  san        boolean,
  main_no    integer CHECK (main_no BETWEEN 1 AND 9999),
  sub_no     integer CHECK (sub_no BETWEEN 0 AND 9999),
  geom       geometry(Point, 4326),  -- 읽을 수 없거나 서울 경계 밖이면 NULL
  status     text NOT NULL
             CHECK (status IN ('ok', 'inactive', 'bad_coord', 'no_jibun', 'unknown_dong')),
  CHECK (status <> 'ok' OR (beop_cd10 IS NOT NULL AND san IS NOT NULL AND main_no IS NOT NULL
                            AND sub_no IS NOT NULL AND geom IS NOT NULL))
);
CREATE INDEX apt_complex_jibun_idx ON apt_complex (beop_cd10, san, main_no, sub_no)
  WHERE status = 'ok';

-- 건물 후보. 키 = PNU 19자리(법정동 10 + 필지구분 1(1 일반, 2 산) + 본번 4 + 부번 4) + '-' + 유형.
-- 행정동: 법정동이 행정동 하나에만 걸리면 beop_map_unique, 여러 동이면 아파트 좌표가 든 동
-- (point_in_polygon), 좌표가 없으면 판정하지 않고(shared_beop) building_dong에 후보 동을 모두 둔다.
CREATE TABLE building (
  building_key     text PRIMARY KEY
                   CHECK (building_key ~ '^11[0-9]{8}[12][0-9]{8}-(apt|off|row)$'),
  beop_cd10        char(10) NOT NULL CHECK (beop_cd10 = left(building_key, 10)),
  san              boolean NOT NULL,
  main_no          integer NOT NULL CHECK (main_no BETWEEN 1 AND 9999),
  sub_no           integer NOT NULL CHECK (sub_no BETWEEN 0 AND 9999),
  housing_type     text NOT NULL CHECK (housing_type IN ('아파트', '오피스텔', '연립다세대')),
  display_name     text NOT NULL,
  adm_cd10         char(10) REFERENCES adm_dong (adm_cd10),
  adm_source       text NOT NULL
                   CHECK (adm_source IN ('beop_map_unique', 'point_in_polygon', 'shared_beop')),
  geom             geometry(Point, 4326),
  match_method     text CHECK (match_method IN ('oa15818_jibun', 'oa15818_jibun_multi')),
  match_confidence text CHECK (match_confidence IN ('high', 'medium')),
  -- 좌표를 못 붙인 아파트의 사유(보고서용). 다른 유형은 좌표를 찾지 않으므로 NULL이다.
  match_miss       text CHECK (match_miss IN ('no_complex', 'ambiguous_jibun', 'point_outside_beop')),
  -- 키와 열이 어긋나지 않게 한다(필지구분·본번·부번·유형).
  CHECK (san = (substr(building_key, 11, 1) = '2')
         AND main_no = substr(building_key, 12, 4)::integer
         AND sub_no = substr(building_key, 16, 4)::integer),
  CHECK (right(building_key, 3) = CASE housing_type WHEN '아파트' THEN 'apt'
                                  WHEN '오피스텔' THEN 'off' ELSE 'row' END),
  CHECK ((adm_cd10 IS NULL) = (adm_source = 'shared_beop')),
  CHECK (adm_source <> 'point_in_polygon' OR geom IS NOT NULL),
  CHECK (geom IS NULL OR housing_type = '아파트'),  -- D1
  CHECK ((geom IS NULL) = (match_method IS NULL) AND (geom IS NULL) = (match_confidence IS NULL)),
  CHECK ((housing_type = '아파트' AND geom IS NULL) = (match_miss IS NOT NULL))
);

-- 건물이 속할 수 있는 행정동. 판정된 건물은 1행, shared_beop 건물은 그 법정동의 후보 동 전부.
-- S6b는 이 표로 "대상 행정동 안의 건물"을 고른다.
CREATE TABLE building_dong (
  building_key text NOT NULL REFERENCES building (building_key) ON DELETE CASCADE,
  adm_cd10     char(10) NOT NULL REFERENCES adm_dong (adm_cd10),
  PRIMARY KEY (building_key, adm_cd10)
);
CREATE INDEX building_dong_adm_idx ON building_dong (adm_cd10);

-- 건물 × 면적 구간별 월세 신규 계약 통계(rent_stats와 같은 기간). 계약이 후보 기준(3건) 미만인
-- 구간은 두지 않는다(1건의 "중앙값"을 보이지 않게). n은 표본 수일 뿐 인기 지표가 아니다.
CREATE TABLE building_stats (
  building_key    text NOT NULL REFERENCES building (building_key) ON DELETE CASCADE,
  area_band       text NOT NULL CHECK (area_band IN ('le33', '33to60', 'gt60')),
  rent_p25        numeric NOT NULL,
  rent_p50        numeric NOT NULL,
  rent_p75        numeric NOT NULL,
  deposit_p25     numeric NOT NULL,
  deposit_p50     numeric NOT NULL,
  deposit_p75     numeric NOT NULL,
  n               integer NOT NULL CHECK (n > 0),
  latest_contract date NOT NULL,
  build_year      integer,  -- 계약에 가장 많이 적힌 건축연도(같으면 이른 해)
  period_start    date NOT NULL,
  period_end      date NOT NULL CHECK (period_end >= period_start),
  PRIMARY KEY (building_key, area_band)
);

-- 좌표가 있는 건물(D1: OA-15818 아파트)만. 가까운 역 k개와 도보 분(S2 dong_station_walk와 같은
-- 계산). graph_sha256이 지금 그래프 파일과 다르면 S6b는 쓰지 않는다.
CREATE TABLE building_station_walk (
  building_key  text NOT NULL REFERENCES building (building_key) ON DELETE CASCADE,
  rank          smallint NOT NULL CHECK (rank >= 1),
  station_id    text NOT NULL,
  walk_min      double precision NOT NULL CHECK (walk_min >= 0),
  straight_km   double precision NOT NULL CHECK (straight_km >= 0),
  graph_sha256  text NOT NULL,
  PRIMARY KEY (building_key, rank)
);

-- 좌표가 있는 건물의 생활편의·교통 접근성 점수(S3 score_points). 열은 dong_score와 같다.
CREATE TABLE building_score (
  building_key    text PRIMARY KEY REFERENCES building (building_key) ON DELETE CASCADE,
  amenity_score   double precision CHECK (amenity_score BETWEEN 0 AND 100),
  transit_score   double precision CHECK (transit_score BETWEEN 0 AND 100),
  amenity_counts  jsonb NOT NULL,
  transit_inputs  jsonb NOT NULL,
  inputs_version  text NOT NULL,
  computed_at     timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT ON apt_complex, building, building_dong, building_stats, building_station_walk,
  building_score TO sari_read;
GRANT SELECT, INSERT, UPDATE, DELETE ON apt_complex, building, building_dong, building_stats,
  building_station_walk, building_score TO sari_write;
