"""S10b 안심 값의 주입 지점(#93): 순위용 원점수와 표시용 값(구간·개소 수)이 이 한 곳에서 나온다.

S10a(#88) 자료가 아직 없어 모든 값을 모른다(None). S10a는 SafetySource를 구현해 get_safety_source가
돌려주게 바꾸면 된다. 순위(sari.recommend)와 표시(`safety` 객체)가 같은 값에서 나오게 하려고
둘을 따로 받지 않는다. 새 DB 표는 만들지 않는다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends

from sari.api.schemas import SafetyBand


@dataclass(frozen=True)
class SafetyValue:
    score: float | None = None  # 순위용 원점수(0은 유효한 값). None = 모름
    band: SafetyBand | None = None  # 표시용 구간. score가 None일 때만 None
    cctv_count: int | None = None  # 표시용 개소 수. None = 모름, 0 = 없음
    bell_count: int | None = None


UNKNOWN = SafetyValue()


class SafetySource:
    """안심 값을 주는 쪽. 기본 구현은 S10a 전이라 모두 모른다."""

    def dongs(self, codes: Sequence[str]) -> dict[str, SafetyValue]:
        """행정동 코드 → 동 값(지역 추천, 건물 추천에서 좌표 없는 건물의 동 기준 값)."""
        return {c: UNKNOWN for c in codes}

    def buildings(self, keys: Sequence[str]) -> dict[str, SafetyValue]:
        """좌표가 저장된 건물 키 → 건물 기준 값(basis: building). 없는 키는 모른다."""
        return {}


_source = SafetySource()


def get_safety_source() -> SafetySource:
    return _source


SafetyDep = Annotated[SafetySource, Depends(get_safety_source)]
