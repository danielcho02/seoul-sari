"""S10b 계약(#93): 안심 중요도가 들어온 요청을 어떻게 순위에 넘길지 정한다.

S10a 자료가 아직 없어 모든 후보의 안심 값이 NULL이다. plan S10b "지역·건물 추천 공통 순위 규칙"의
"전부 NULL" 줄이 그대로 적용된다(순위 계산 자체는 2f 범위).
- 기존 네 중요도 합이 양수: 요청의 네 중요도만 쓴다 → `unavailable`
- 네 중요도가 모두 0(안심만 선택): 요청 전체에 화면 기본 중요도를 쓴다 → `fallback_unavailable`
- 안심 중요도 생략·0, 후보 0개: 상태 없음(기존 순위·응답 그대로)
"""

from sari.api.schemas import SafetyRanking, Weights
from sari.recommend import FACTORS

# S5a INITIAL_FORM(화면 기본 중요도)과 같다. eval.protocol.ENGINE_WEIGHTS와 같은지 테스트가 본다.
DEFAULT_WEIGHTS: dict[str, int] = {"cost": 40, "commute": 35, "station": 15, "amenity": 10}


def plan_ranking(weights: Weights, candidates: int) -> tuple[dict[str, int], SafetyRanking | None]:
    """(rank()에 넘길 네 중요도, meta.safety_ranking). 후보 수는 하드 필터를 통과한 전체다."""
    four = {f: getattr(weights, f) for f in FACTORS}
    if not weights.safety or not candidates:
        return four, None
    if sum(four.values()) > 0:
        return four, "unavailable"
    return dict(DEFAULT_WEIGHTS), "fallback_unavailable"
