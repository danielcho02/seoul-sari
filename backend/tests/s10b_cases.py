"""S10b 회귀 스냅샷이 쓰는 요청 목록. S10b 계약을 더하기 전 코드에서도 import되어야 하므로
새 모듈을 import하지 않는다(스냅샷은 그 코드로 만든다)."""

import copy

import s4_fixtures as fx
import s6b_fixtures as bx

AREAS_URL = "/v1/recommendations/areas"
BUILDINGS_URL = "/v1/recommendations/buildings"
EMPTY_BUDGET = {"max_deposit": 0, "max_rent": 1}
# 건물 추천의 대상 동: 페르소나마다 그 페르소나의 지역 추천 상위 동(건물이 있는 동)이다.
DONGS = {
    "P1": [bx.CHEONGRYONG, bx.NAKSEONGDAE, bx.DAEHAK],
    "P2": [bx.CHEONGRYONG, bx.NAKSEONGDAE, bx.DAEHAK],
    "P3": ["1111053000", "1111061500", "1141056500"],
}


def cases() -> dict[str, tuple[str, dict]]:
    """스냅샷 이름 → (URL, 요청 본문). 페르소나 3개와 빈 결과를 두 API 모두에서 본다."""
    out: dict[str, tuple[str, dict]] = {}
    for name, req in fx.PERSONAS.items():
        out[f"areas/{name}"] = (AREAS_URL, copy.deepcopy(req))
        out[f"buildings/{name}"] = (BUILDINGS_URL, {**copy.deepcopy(req), "adm_cd10s": DONGS[name]})
    empty = {**copy.deepcopy(fx.P1), "budget": EMPTY_BUDGET}
    out["areas/empty"] = (AREAS_URL, empty)
    out["buildings/empty"] = (BUILDINGS_URL, {**empty, "adm_cd10s": DONGS["P1"]})
    return out
