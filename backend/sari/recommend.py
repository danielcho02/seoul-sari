"""행정동 추천(S4): 하드 필터 → 후보 안 백분위 → 사용자 중요도 가중합 → 템플릿 이유 문장.

D5=A: 순위는 가중합이고 이유 문장은 계산된 수치만 넣은 템플릿이다. Bedrock 문장(S7b)과
학습 모델 예상 월세(S7a)는 나중에 바꿔 끼우며 응답의 reason.source·rent.source로 경로를 밝힌다.

요청 처리 경로라 DB는 읽기 전용 트랜잭션으로만 읽고, 목적지 좌표는 DB에 보내지 않는다
(통근은 메모리의 그래프로 계산한다).
"""

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol

import psycopg

from sari.commute.calc import CommuteResult
from sari.commute.params import MAX_WALK_KM
from sari.data.amenity import CATEGORIES
from sari.data.rent import type_mask
from sari.db.env import database_url
from sari.db.rows import fetch_one

Fallback = Literal["dong", "gu", "seoul"]
EmptyReason = Literal["NO_AREA_IN_BUDGET", "NO_AREA_IN_COMMUTE", "NO_AREA_IN_BOTH"]

FACTORS = ("cost", "commute", "station", "amenity")
MIN_BUDGET_SHARE = 0.2  # 예산 안 거래 비율 하한(plan S4 설정값)
# 모르는 점수는 총점에서 후보 안 중간 백분위로 본다(좋다고도 나쁘다고도 하지 않는다).
UNKNOWN_PERCENTILE = 50.0
SCORE_TIE_TOL = (
    1e-9  # 점수 동률 허용 오차(상대). float 오차(~1e-14)보다 크고 백분위 단위(100/2n)보다 훨씬 작다
)
CONVERSION_STALE_MONTHS = 3  # 전환율이 월세 통계 기간 끝보다 이만큼 넘게 오래되면 stale
CONNECT_TIMEOUT_S = 3
# 서울 1년치 계약을 훑는 쿼리가 느려져도 Lambda 제한(15초) 전에 503으로 끝낸다.
STATEMENT_TIMEOUT_MS = 5000
HOUSING_TYPES = {
    "apartment": "아파트",
    "officetel": "오피스텔",
    "rowhouse": "연립다세대",
    "detached": "단독다가구",
}
# R-ONE 전환율 규모 구간(30㎡ 기준)을 면적 구간(33㎡ 기준)에 가장 가까운 것으로 맞춘다.
SIZE_BAND = {"le33": "le30", "33to60": "30to60", "gt60": "gt60"}


class _Scored(Protocol):
    @property
    def score(self) -> float: ...


@dataclass(frozen=True)
class RentFacts:
    n: int
    budget_fit_share: float
    median_rent: float
    median_deposit: float
    median_converted_rent: float | None
    fallback: Fallback


@dataclass(frozen=True)
class AreaFacts:
    adm_cd10: str
    name: str
    rent: RentFacts | None  # 같은 조건의 월세 계약이 서울 전체에도 없으면 None
    amenity_score: float | None  # 모름: NULL이거나 dong_score 행이 없다
    transit_score: float | None
    amenity_counts: dict[str, int | None]  # null = 그 카테고리 자료가 없어 모름(S3)


@dataclass(frozen=True)
class SourceMeta:
    period_start: date | None
    period_end: date | None
    rent_computed: date | None
    scores_computed: date | None
    rate_month: date | None
    rate_pct: float | None

    @property
    def rate_stale(self) -> bool:
        if self.rate_month is None:
            return True
        if self.period_end is None:
            return False
        lag = (self.period_end.year - self.rate_month.year) * 12 + (
            self.period_end.month - self.rate_month.month
        )
        return lag > CONVERSION_STALE_MONTHS


@dataclass(frozen=True)
class Candidate:
    """하드 필터를 통과한 동. 통과했으므로 월세 값이 반드시 있다(rent는 None이 아니다)."""

    facts: AreaFacts
    rent: RentFacts
    commute: CommuteResult
    safety_score: float | None = None  # S10b 순위용 원점수(안심 백분위의 재료). None = 모름


@dataclass(frozen=True)
class Ranked:
    candidate: Candidate
    breakdown: dict[str, float | None]  # None = 그 항목 점수를 모른다
    score: float
    safety: float | None = None  # 안심 백분위(후보 안 값이 있는 후보끼리). breakdown과 따로 둔다


# ── 순수 함수 ──────────────────────────────────────────────


def percentile_ranks(values: Sequence[float]) -> list[float]:
    """후보 안 중간 순위 백분위: 100 × (자기보다 작은 수 + 자기 이하인 수) / 2 / 후보 수.

    큰 값이 좋고 동률은 같은 값이다. 평균이 정확히 50이라 모름(UNKNOWN_PERCENTILE)과 같은 눈금이다.
    S3 `scores.percentile`(자기 이하 비율)과는 다르다. 그쪽은 동 점수를 만들 때만 쓴다.
    """
    ordered = sorted(values)
    k = len(ordered)
    return [100.0 * (bisect_left(ordered, v) + bisect_right(ordered, v)) / 2 / k for v in values]


def empty_reason(budget_ok: int, commute_ok: int) -> EmptyReason:
    if budget_ok == 0 and commute_ok > 0:
        return "NO_AREA_IN_BUDGET"
    if commute_ok == 0 and budget_ok > 0:
        return "NO_AREA_IN_COMMUTE"
    return "NO_AREA_IN_BOTH"  # 둘 다 없거나, 각각은 있지만 겹치지 않는다


def hard_filter(
    facts: Mapping[str, AreaFacts],
    commutes: Mapping[str, CommuteResult],
    max_commute_min: float,
    min_share: float,
) -> tuple[list[Candidate], EmptyReason | None]:
    """예산 안 비율 ≥ min_share이고 통근 ≤ max_commute_min인 동. 비면 사유 코드를 낸다."""
    budget_ok = {
        code: f.rent
        for code, f in facts.items()
        if f.rent is not None and f.rent.budget_fit_share >= min_share
    }
    commute_ok = {
        code for code in facts if code in commutes and commutes[code].minutes <= max_commute_min
    }
    both = sorted(budget_ok.keys() & commute_ok)
    candidates = [Candidate(facts[code], budget_ok[code], commutes[code]) for code in both]
    return candidates, None if candidates else empty_reason(len(budget_ok), len(commute_ok))


def known_percentiles(values: Sequence[float | None]) -> list[float | None]:
    """모름(None)은 백분위에서 빼고 None으로 둔다. 모두 모르면 모두 None(100으로 부풀리지 않음)."""
    ranks = iter(percentile_ranks([v for v in values if v is not None]))
    return [None if v is None else next(ranks) for v in values]


def _factor_percentiles(candidates: Sequence[Candidate]) -> list[dict[str, float | None]]:
    cost = percentile_ranks([c.rent.budget_fit_share for c in candidates])
    converted = [c.rent.median_converted_rent for c in candidates]
    known = [v for v in converted if v is not None]
    if len(known) == len(converted):  # 전환율이 없으면(모두 None) 예산 안 비율만 쓴다
        cheap = percentile_ranks([-v for v in known])
        cost = [(a + b) / 2 for a, b in zip(cost, cheap, strict=True)]
    commute = percentile_ranks([-c.commute.minutes for c in candidates])
    station = known_percentiles([c.facts.transit_score for c in candidates])
    amenity = known_percentiles([c.facts.amenity_score for c in candidates])
    return [
        {"cost": a, "commute": b, "station": s, "amenity": m}
        for a, b, s, m in zip(cost, commute, station, amenity, strict=True)
    ]


def sort_by_score[T: _Scored](items: Sequence[T], code: Callable[[T], str]) -> list[T]:
    """점수 내림차순, 동률이면 code 오름차순(plan 순위 규칙, 지역은 행정동·건물은 건물 키).

    수학적으로 같은 총점도 요인 조합에 따라 float 오차가 달라 (-score, code)로는 코드 순이 깨진다.
    반올림은 격자 경계에서 같은 값을 가르므로, 앞 항목과 SCORE_TIE_TOL 안이면 같은 묶음으로 본다.
    shortcut: 요인마다 백분위 분모가 다르면(결측) 후보 ~2000개에서 1e-8 차이의 다른 점수도 묶일 수
    있다. 응답은 소수 한 자리라 화면 순서와는 맞는다. 정확해야 하면 Fraction 키로 바꾼다.
    """
    ordered = sorted(items, key=lambda r: -r.score)
    groups: list[list[T]] = []
    for item in ordered:
        if groups and groups[-1][-1].score - item.score <= SCORE_TIE_TOL * max(
            1.0, abs(item.score)
        ):
            groups[-1].append(item)
        else:
            groups.append([item])
    return [item for g in groups for item in sorted(g, key=code)]


def rank(
    candidates: Sequence[Candidate], weights: Mapping[str, float], safety_weight: float = 0.0
) -> list[Ranked]:
    """Σ 중요도 × 백분위 / Σ 중요도(전체 합)로 정렬한다. 같은 점수는 행정동 코드 순.

    모르는 점수는 UNKNOWN_PERCENTILE로 넣는다. 분모를 동마다 다시 나누면 모르는 동이 중요도에
    따라 1위와 꼴찌를 오간다(santa 2차 리뷰). safety_weight는 S10b 안심 중요도다(0이면 기존).
    """
    safety = known_percentiles([c.safety_score for c in candidates])
    ranked = [
        Ranked(c, b, safety_weighted_score(b, s, weights, safety_weight), s)
        for c, b, s in zip(candidates, _factor_percentiles(candidates), safety, strict=True)
    ]
    return sort_by_score(ranked, lambda r: r.candidate.facts.adm_cd10)


def weighted_score(breakdown: Mapping[str, float | None], weights: Mapping[str, float]) -> float:
    """Σ 중요도 × 백분위 / Σ 중요도(네 항목 전체 합). 모르는 항목(None)은 UNKNOWN_PERCENTILE."""
    total = sum(weights[f] for f in FACTORS)
    if total <= 0:
        raise ValueError("중요도 합이 0이다")
    used = {f: UNKNOWN_PERCENTILE if (v := breakdown[f]) is None else v for f in FACTORS}
    return sum(weights[f] * used[f] for f in FACTORS) / total


def safety_weighted_score(
    breakdown: Mapping[str, float | None],
    safety: float | None,
    weights: Mapping[str, float],
    safety_weight: float,
) -> float:
    """S10b: 안심 백분위가 있고 안심 중요도가 양수면 다섯 항목 가중합, 아니면 기존 네 항목.

    안심 값이 없는 후보의 네 항목 합은 weighted_score가 그 후보의 네 중요도만으로 나눈다(합 100
    재정규화와 같다). 네 중요도가 모두 0이어도 안심 값이 있으면 안심 백분위가 곧 점수다.
    """
    if safety is None or safety_weight <= 0:
        return weighted_score(breakdown, weights)
    used = {f: UNKNOWN_PERCENTILE if (v := breakdown[f]) is None else v for f in FACTORS}
    total = sum(weights[f] for f in FACTORS) + safety_weight
    return (sum(weights[f] * used[f] for f in FACTORS) + safety_weight * safety) / total


def fmt_num(value: float) -> str:
    """문장용 숫자: 소수 한 자리, 천 단위 쉼표, 끝 0 없음."""
    return f"{round(value, 1):,g}"


_FALLBACK_NOTE = {
    "gu": "이 동은 거래 표본이 적어 시세와 예산 안 비율은 구 전체 값입니다.",
    "seoul": "이 동과 구는 거래 표본이 적어 시세와 예산 안 비율은 서울 전체 값입니다.",
}
_SCOPE = {"gu": "구 전체", "seoul": "서울 전체"}
_SCORE_NAME = {"station": "교통", "amenity": "생활편의"}


def reason_text(r: Ranked, station_name: str, period: str) -> str:
    """계산된 수치만으로 만든 문장. 수치 밖의 판단(좋다·싸다 등)은 넣지 않는다.

    period는 월세 통계 기간(YYYY-MM~YYYY-MM)이다. 대체된 동은 수치의 범위(구·서울 전체)를 밝힌다.
    """
    f, rent, cm = r.candidate.facts, r.candidate.rent, r.candidate.commute
    station = station_name if station_name.endswith("역") else f"{station_name}역"
    if cm.mode == "subway":
        trip = f"목적지까지 지하철로 {round(cm.minutes)}분(환승 {cm.transfers}회) 걸립니다."
    else:  # 열차를 타지 않는 편이 가장 빨랐다
        trip = f"목적지까지 걸어서 {round(cm.minutes)}분 걸립니다."
    scope = _SCOPE.get(rent.fallback)
    parts = [
        f"{scope or f.name + '의'} 월세 중앙값은 {fmt_num(rent.median_rent)}만원"
        f"(보증금 {fmt_num(rent.median_deposit)}만원)이고, {period} "
        f"{scope + ' ' if scope else ''}월세 계약 중 "
        f"{round(rent.budget_fit_share * 100)}%가 예산 안입니다.",
        f"{station}까지 걸어서 {round(cm.nearest_walk_min)}분, {trip}",
    ]
    if rent.fallback in _FALLBACK_NOTE:
        parts.append(_FALLBACK_NOTE[rent.fallback])
    if cm.far_from_station:
        parts.append(
            f"가장 가까운 역이 {MAX_WALK_KM:g}km 넘게 떨어져 있어 버스 이용 시 달라질 수 있습니다."
        )
    unknown = [name for f, name in _SCORE_NAME.items() if r.breakdown[f] is None]
    if unknown:
        parts.append(
            f"{'·'.join(unknown)} 점수 자료가 없어 총점에서 중간값"
            f"({UNKNOWN_PERCENTILE:g})으로 계산했습니다."
        )
    return " ".join(parts)


# ── DB(읽기 전용) ──────────────────────────────────────────


@contextmanager
def connect_read_only() -> Iterator[psycopg.Connection]:
    """요청 처리용 연결. API 사용자(sari_api)도 읽기 전용이지만 트랜잭션도 읽기 전용으로 둔다.

    shortcut: 요청마다 연결한다(Lambda 동시 1요청). 지연이 문제면 전역 연결 재사용으로 바꾼다.
    DATABASE_URL에 options가 있어도 여기 statement_timeout 옵션이 그것을 대신한다.
    """
    with psycopg.connect(
        database_url(),
        connect_timeout=CONNECT_TIMEOUT_S,
        options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
    ) as conn:
        conn.read_only = True
        yield conn


_META = """
WITH r AS (
  SELECT month, rate_pct FROM conversion_rate
  WHERE region = '서울' AND size_band = %(size_band)s ORDER BY month DESC LIMIT 1
)
SELECT (SELECT min(period_start) FROM rent_stats), (SELECT max(period_end) FROM rent_stats),
       (SELECT max(computed_at)::date FROM rent_stats),
       (SELECT max(computed_at)::date FROM dong_score),
       (SELECT month FROM r), (SELECT rate_pct FROM r)
"""

# 중앙값·표본 수·대체 수준은 S1b가 적재 때 미리 계산한 rent_stats(주거유형 부분집합 type_mask ×
# 면적 구간, 동 → 구 → 서울 대체, 표본 MIN_SAMPLE)에서 읽는다. 요청마다 세는 것은 예산 안 계약
# 수뿐이고, 커버링 부분 인덱스(rent_contract_wolse_budget_idx)만 읽는다. 분모는 rent_stats의 n과
# 같은 모집단(같은 대체 수준·기간·유형·구간)이다. 여러 동에 걸친 법정동의 거래는 각 동에 모두
# 들어간다(rent_stats의 shared_beop와 같다).
_FACTS = """
WITH fit AS (
  SELECT beop_cd10, count(*) AS k
  FROM rent_contract
  WHERE rent_kind = 'wolse' AND area_band = %(band)s AND housing_type = ANY(%(types)s)
    AND contract_date BETWEEN %(start)s AND %(end)s
    AND deposit_man <= %(max_deposit)s AND rent_man <= %(max_rent)s
  GROUP BY beop_cd10
),
dong_fit AS (
  SELECT m.adm_cd10, sum(f.k) AS k FROM fit f JOIN adm_beop_map m USING (beop_cd10)
  GROUP BY m.adm_cd10
),
gu_fit AS (SELECT left(beop_cd10, 5) AS gu, sum(k) AS k FROM fit GROUP BY 1),
seoul_fit AS (SELECT coalesce(sum(k), 0) AS k FROM fit)
SELECT d.adm_cd10, d.gu_name || ' ' || d.dong_name, s.fallback, s.n,
       coalesce(CASE s.fallback WHEN 'dong' THEN df.k WHEN 'gu' THEN gf.k ELSE sf.k END, 0)
         ::float8 / s.n,
       s.rent_p50, s.deposit_p50,
       ds.amenity_score, ds.transit_score, ds.amenity_counts
FROM adm_dong d
LEFT JOIN rent_stats s
  ON s.adm_cd10 = d.adm_cd10 AND s.type_mask = %(mask)s AND s.area_band = %(band)s
LEFT JOIN dong_fit df ON df.adm_cd10 = d.adm_cd10
LEFT JOIN gu_fit gf ON gf.gu = left(d.adm_cd10, 5)
CROSS JOIN seoul_fit sf
LEFT JOIN dong_score ds ON ds.adm_cd10 = d.adm_cd10
ORDER BY d.adm_cd10
"""


def fetch_source_meta(conn: psycopg.Connection, area_band: str) -> SourceMeta:
    """월세 통계 기간·계산일, 점수 계산일, 면적 구간에 맞는 서울 전환율(S4·S6b 공용)."""
    start, end, rent_computed, scores_computed, rate_month, rate = fetch_one(
        conn, _META, {"size_band": SIZE_BAND[area_band]}
    )
    return SourceMeta(
        start,
        end,
        rent_computed,
        scores_computed,
        rate_month,
        None if rate is None else float(rate),
    )


def fetch_area_facts(
    conn: psycopg.Connection,
    area_band: str,
    housing_types: Sequence[str],
    max_deposit: int,
    max_rent: int,
) -> tuple[dict[str, AreaFacts], SourceMeta]:
    """행정동마다 예산 안 비율·중앙값(대체 포함)·S3 점수와 출처 기준일을 읽는다."""
    meta = fetch_source_meta(conn, area_band)
    start, end = meta.period_start, meta.period_end
    rows = conn.execute(
        _FACTS,
        {
            "max_deposit": max_deposit,
            "max_rent": max_rent,
            "start": start,
            "end": end,
            "band": area_band,
            "types": list(housing_types),
            "mask": type_mask(housing_types),
        },
    ).fetchall()
    facts = {}
    for code, name, fallback, n, share, rent, dep, amenity, transit, counts in rows:
        rent_facts = None
        if fallback is not None:
            rent_p50, dep_p50 = float(rent), float(dep)
            rate = meta.rate_pct
            # 중앙값끼리 환산한 값(월세 중앙값 + 보증금 중앙값 × 전환율 / 12). 계약별 환산값의
            # 중앙값이 아니다(rent_stats에는 중앙값만 미리 계산돼 있다).
            converted = None if rate is None else rent_p50 + dep_p50 * rate / 1200
            rent_facts = RentFacts(n, float(share), rent_p50, dep_p50, converted, fallback)
        # dong_score 행이 없으면 카테고리 개수도 모두 모른다(빈 {}가 아니라 6개 모두 null).
        amenity_counts: dict[str, int | None] = (
            {c: None for c in CATEGORIES} if counts is None else dict(counts)
        )
        facts[code] = AreaFacts(code, name, rent_facts, amenity, transit, amenity_counts)
    return facts, meta
