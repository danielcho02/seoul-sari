"""S10b 순위용 원점수와 표시용 방범시설 구간·개소 수를 함께 조회한다."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, cast

import psycopg
from fastapi import Depends

from sari.api.schemas import SafetyBand
from sari.safety_scores import safety_band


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

    def buildings(self, keys: Sequence[str]) -> dict[str, SafetyValue]:
        """좌표가 저장된 건물 키 → 건물 기준 값(basis: building). 없는 키는 모른다."""
        return {}


_source = SafetySource()


def get_safety_source() -> SafetySource:
    return _source


SafetyDep = Annotated[SafetySource, Depends(get_safety_source)]
