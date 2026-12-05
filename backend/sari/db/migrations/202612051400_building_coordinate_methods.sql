-- D1 변경: 기존 OA 직접 매칭, GIS 공동주택, C 기본지번 보조 매칭.
ALTER TABLE building
  DROP CONSTRAINT building_match_method_check;

ALTER TABLE building
  ADD CONSTRAINT building_match_method_check
  CHECK (match_method IN (
    'oa15818_jibun',
    'oa15818_jibun_multi',
    'gis_residential',
    'oa15818_c_base'
  ));

ALTER TABLE building
  DROP CONSTRAINT building_match_miss_check;

ALTER TABLE building
  ADD CONSTRAINT building_match_miss_check
  CHECK (match_miss IN (
    'no_complex',
    'ambiguous_jibun',
    'point_outside_beop',
    'gis_no_valid_coordinate',
    'c_base_ambiguous',
    'c_base_outside_beop'
  ));