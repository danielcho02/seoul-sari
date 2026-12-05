"""S10b 순위용 원점수와 표시용 방범시설 구간·개소 수를 함께 조회한다."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, cast

import psycopg
from fastapi import Depends

from sari.api.schemas import SafetyBand
from sari.safety_scores import (
    KINDS,
    measure_safety_points,
    safety_band,
    safety_score,
    sort_safety_reference,
)


@dataclass(frozen=True)
class SafetyValue:
    score: float | None = None  # 순위용 원점수(0은 유효한 값). None = 모름
    band: SafetyBand | None = None  # 표시용 구간. score가 None일 때만 None
    cctv_count: int | None = None  # 표시용 개소 수. None = 모름, 0 = 없음
    bell_count: int | None = None


UNKNOWN = SafetyValue()


class SafetySource:
    """추천 요청의 DB 연결로 발행된 동 점수를 읽는다."""

    def dongs(self, conn: psycopg.Connection, codes: Sequence[str]) -> dict[str, SafetyValue]:
        """지역 추천과 좌표 없는 건물의 동 값. 조회 결과에 없는 코드는 결측이다."""
        if not codes:
            return {}
        rows = conn.execute(
            """
            SELECT adm_cd10, safety_score,
                   (facility_counts ->> 'cctv')::integer,
                   (facility_counts ->> 'bell')::integer
            FROM dong_safety_score
            WHERE adm_cd10 = ANY(%s::char(10)[])
            """,
            (list(codes),),
        )
        return {
            code: SafetyValue(score, cast(SafetyBand | None, safety_band(score)), cctv, bell)
            for code, score, cctv, bell in rows
        }

    def buildings(
        self, conn: psycopg.Connection, points: Mapping[str, tuple[str, float, float]]
    ) -> dict[str, SafetyValue]:
        """발행된 동 기준 분포와 동일한 구별 결측 규칙으로 건물 좌표의 600m 개소 수를 평가한다."""
        if not points:
            return {}
        rows = conn.execute("""
            SELECT d.adm_cd10, d.sgg_cd5, s.facility_counts, s.inputs_version
            FROM adm_dong d LEFT JOIN dong_safety_score s USING (adm_cd10)
        """).fetchall()
        versions = {row[3] for row in rows}
        if len(versions) != 1 or not (rows[0][3] or "").startswith("release="):
            return {}
        reference = sort_safety_reference(row[2] for row in rows)
        district = {dong: gu for dong, gu, _, _ in rows}
        missing = {
            kind: {gu for _, gu, counts, _ in rows if counts[kind] is None} for kind in KINDS
        }
        locations = [
            (key, district[dong], lon, lat)
            for key, (dong, lat, lon) in points.items()
            if dong in district
        ]
        result = {}
        for key, counts in measure_safety_points(conn, locations, missing).items():
            score = safety_score(counts, reference)
            result[key] = SafetyValue(
                score, cast(SafetyBand | None, safety_band(score)), counts["cctv"], counts["bell"]
            )
        return result


_source = SafetySource()


def get_safety_source() -> SafetySource:
    return _source


SafetyDep = Annotated[SafetySource, Depends(get_safety_source)]
