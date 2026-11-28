"""S10b 순위 규칙(#93, plan 공통 순위 규칙): 안심 중요도를 어떻게 순위에 넘길지 정한다.

후보 전체(하드 필터 통과, limit 적용 전)의 안심 원점수를 보고 한 번 판정한다. 값이 있는 후보는 0점도
유효하다.
- 안심 중요도 생략·0, 후보 0개: 기존 네 중요도, 상태 없음
- 네 중요도 합이 양수: 값이 있는 후보는 다섯 중요도, NULL 후보는 요청의 네 중요도만(순위 쪽이
  합 100으로 다시 나눈다). 전원 `applied`, 일부 `partial`, 전원 NULL이면 안심 없이 `unavailable`
- 네 중요도가 모두 0(안심만 선택): 전원 값이 있으면 안심 백분위만 쓴다(`applied`). 한 후보라도
  NULL이면 요청 전체에 화면 기본 중요도를 쓴다(`fallback_partial`·`fallback_unavailable`)
"""

from collections.abc import Sequence

from sari.api.schemas import SafetyRanking, Weights
from sari.recommend import FACTORS

# S5a INITIAL_FORM(화면 기본 중요도)과 같다. eval.protocol.ENGINE_WEIGHTS와 같은지 테스트가 본다.
DEFAULT_WEIGHTS: dict[str, int] = {"cost": 40, "commute": 35, "station": 15, "amenity": 10}


def plan_ranking(
    weights: Weights, scores: Sequence[float | None]
) -> tuple[dict[str, int], int, SafetyRanking | None]:
    """(rank()에 넘길 네 중요도, 적용할 안심 중요도, meta.safety_ranking).

    scores는 하드 필터를 통과한 전체 후보의 안심 원점수다(모르면 None). 안심 값이 모두 없으면
    안심 중요도는 쓰지 않는다(0).
    """
    four = {f: getattr(weights, f) for f in FACTORS}
    if not weights.safety or not scores:
        return four, 0, None
    known = sum(s is not None for s in scores)
    if sum(four.values()) > 0:
        if not known:
            return four, 0, "unavailable"
        return four, weights.safety, "applied" if known == len(scores) else "partial"
    if known == len(scores):
        return four, weights.safety, "applied"
    return dict(DEFAULT_WEIGHTS), 0, "fallback_partial" if known else "fallback_unavailable"
