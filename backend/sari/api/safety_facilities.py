"""선택한 행정동 지도에 표시할 승인 방범시설 점을 조회한다."""

from fastapi import APIRouter

from sari.api.errors import validation_error
from sari.api.schemas import (
    AdmCd10,
    ErrorEnvelope,
    Point,
    SafetyFacilitiesData,
    SafetyFacilitiesEnvelope,
)
from sari.recommend import connect_read_only

router = APIRouter()

# 발행기가 한 트랜잭션에 기록한 release, 두 원천의 적재 지문, 동 점수의
# inputs_version을 같은 SELECT 시점에 대조한다. 개소 수 0도 확인된 종류다.
_FACILITIES = """
WITH latest_release AS (
    SELECT manifest_key, manifest_sha256 FROM safety_release
    ORDER BY collected DESC LIMIT 1
), published AS (
    SELECT 'release=' || r.manifest_key || ':' || r.manifest_sha256 ||
           ';cctv=' || c.snapshot || ':' || c.checksum ||
           ';bell=' || b.snapshot || ':' || b.checksum AS version
    FROM latest_release r
    JOIN load_unit c ON c.source='safety-cctv' AND c.unit='cctv'
    JOIN load_unit b ON b.source='safety-bell' AND b.unit='bell'
), selected AS (
    SELECT d.adm_cd10, d.geom,
           (s.facility_counts ->> 'cctv') IS NOT NULL AS known_cctv,
           (s.facility_counts ->> 'bell') IS NOT NULL AS known_bell
    FROM adm_dong d LEFT JOIN dong_safety_score s
        ON s.adm_cd10=d.adm_cd10 AND s.inputs_version=(SELECT version FROM published)
    WHERE d.adm_cd10=%s
)
SELECT d.known_cctv, d.known_bell, f.kind, ST_Y(f.geom), ST_X(f.geom)
FROM selected d LEFT JOIN safety_facility f ON
    ((d.known_cctv AND f.source='safety-cctv' AND f.kind='cctv')
      OR (d.known_bell AND f.source='safety-bell' AND f.kind='bell'))
    AND ST_Intersects(d.geom, f.geom)
    -- 경계 또는 중첩 지점은 건물의 동 판정처럼 가장 작은 행정동 코드가 맡는다.
    AND NOT EXISTS (
        SELECT 1 FROM adm_dong other
        WHERE other.adm_cd10 < d.adm_cd10 AND ST_Intersects(other.geom, f.geom)
    )
ORDER BY f.kind, f.source_id
"""

_ERRORS: dict[int | str, dict] = {s: {"model": ErrorEnvelope} for s in (413, 422, 500, 503)}


@router.get(
    "/v1/dongs/{adm_cd10}/safety-facilities",
    response_model=SafetyFacilitiesEnvelope,
    responses=_ERRORS,
)
def dong_safety_facilities(adm_cd10: AdmCd10) -> SafetyFacilitiesEnvelope:
    """동 경계 안 승인 CCTV·안전비상벨. 자료가 확인된 종류의 빈 목록은 0개, NULL은 모름."""
    with connect_read_only() as conn:
        rows = conn.execute(_FACILITIES, (adm_cd10,)).fetchall()
    if not rows:
        raise validation_error(["adm_cd10"])
    known_cctv, known_bell = rows[0][:2]
    cctv, bell = [], []
    for _, _, kind, lat, lng in rows:
        if kind == "cctv":
            cctv.append(Point(lat=lat, lng=lng))
        elif kind == "bell":
            bell.append(Point(lat=lat, lng=lng))
    return SafetyFacilitiesEnvelope(
        success=True,
        error=None,
        meta=None,
        data=SafetyFacilitiesData(
            adm_cd10=adm_cd10, cctv=cctv if known_cctv else None, bell=bell if known_bell else None
        ),
    )
