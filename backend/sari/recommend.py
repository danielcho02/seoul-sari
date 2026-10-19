"""행정동 추천(S4): 하드 필터 → 후보 안 백분위 → 사용자 중요도 가중합 → 템플릿 이유 문장.

D5=A: 순위는 가중합이고 이유 문장은 계산된 수치만 넣은 템플릿이다. Bedrock 문장(S7b)과
학습 모델 예상 월세(S7a)는 나중에 바꿔 끼우며 응답의 reason.source·rent.source로 경로를 밝힌다.

요청 처리 경로라 DB는 읽기 전용 트랜잭션으로만 읽고, 목적지 좌표는 DB에 보내지 않는다
(통근은 메모리의 그래프로 계산한다).
"""

import os
from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Literal

import psycopg

from sari.commute.calc import CommuteResult
from sari.data.rent import MIN_SAMPLE
from sari.db.rows import fetch_one

Fallback = Literal["dong", "gu", "seoul"]
EmptyReason = Literal["NO_AREA_IN_BUDGET", "NO_AREA_IN_COMMUTE", "NO_AREA_IN_BOTH"]

FACTORS = ("cost", "commute", "station", "amenity")
MIN_BUDGET_SHARE = 0.2  # 예산 안 거래 비율 하한(plan S4 설정값)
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
    amenity_score: float | None  # dong_score가 없으면 None
    transit_score: float | None
    amenity_counts: dict[str, int]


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


@dataclass(frozen=True)
class Ranked:
    candidate: Candidate
    breakdown: dict[str, float]
    score: float


# ── 순수 함수 ──────────────────────────────────────────────


def percentile_ranks(values: Sequence[float]) -> list[float]:
    """후보 안 백분위: 자기 이하인 후보 비율 × 100. 큰 값이 좋고 동률은 같은 값이다(S3와 같다)."""
    ordered = sorted(values)
    return [100.0 * bisect_right(ordered, v) / len(ordered) for v in values]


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


def _factor_percentiles(candidates: Sequence[Candidate]) -> list[dict[str, float]]:
    cost = percentile_ranks([c.rent.budget_fit_share for c in candidates])
    converted = [c.rent.median_converted_rent for c in candidates]
    known = [v for v in converted if v is not None]
    if len(known) == len(converted):  # 전환율이 없으면(모두 None) 예산 안 비율만 쓴다
        cheap = percentile_ranks([-v for v in known])
        cost = [(a + b) / 2 for a, b in zip(cost, cheap, strict=True)]
    commute = percentile_ranks([-c.commute.minutes for c in candidates])
    # S3 점수가 없는 동은 가장 낮게 본다(전부 없으면 모두 같은 값이라 순위에 영향이 없다).
    station = percentile_ranks([c.facts.transit_score or 0.0 for c in candidates])
    amenity = percentile_ranks([c.facts.amenity_score or 0.0 for c in candidates])
    return [
        {"cost": a, "commute": b, "station": s, "amenity": m}
        for a, b, s, m in zip(cost, commute, station, amenity, strict=True)
    ]


def rank(candidates: Sequence[Candidate], weights: Mapping[str, float]) -> list[Ranked]:
    """중요도를 합 1로 정규화한 가중합으로 정렬한다. 같은 점수는 행정동 코드 순."""
    total = sum(weights[f] for f in FACTORS)
    if total <= 0:
        raise ValueError("중요도 합이 0이다")
    ranked = [
        Ranked(c, b, sum(weights[f] * b[f] for f in FACTORS) / total)
        for c, b in zip(candidates, _factor_percentiles(candidates), strict=True)
    ]
    return sorted(ranked, key=lambda r: (-r.score, r.candidate.facts.adm_cd10))


def _num(value: float) -> str:
    return f"{round(value, 1):,g}"


_FALLBACK_NOTE = {
    "gu": "이 동은 거래 표본이 적어 시세는 구 전체 값입니다.",
    "seoul": "이 동과 구는 거래 표본이 적어 시세는 서울 전체 값입니다.",
}


def reason_text(r: Ranked, station_name: str) -> str:
    """계산된 수치만으로 만든 문장. 수치 밖의 판단(좋다·싸다 등)은 넣지 않는다."""
    f, rent, cm = r.candidate.facts, r.candidate.rent, r.candidate.commute
    station = station_name if station_name.endswith("역") else f"{station_name}역"
    if cm.mode == "subway":
        trip = f"목적지까지 지하철로 {round(cm.minutes)}분(환승 {cm.transfers}회) 걸립니다."
    else:  # 열차를 타지 않는 편이 가장 빨랐다
        trip = f"목적지까지 걸어서 {round(cm.minutes)}분 걸립니다."
    parts = [
        f"{f.name}의 월세 중앙값은 {_num(rent.median_rent)}만원"
        f"(보증금 {_num(rent.median_deposit)}만원)이고, 최근 12개월 월세 계약 중 "
        f"{round(rent.budget_fit_share * 100)}%가 예산 안입니다.",
        f"{station}까지 걸어서 {round(cm.nearest_walk_min)}분, {trip}",
    ]
    if rent.fallback in _FALLBACK_NOTE:
        parts.append(_FALLBACK_NOTE[rent.fallback])
    if cm.far_from_station:
        parts.append("가장 가까운 역이 1km 넘게 떨어져 있어 버스 이용 시 달라질 수 있습니다.")
    return " ".join(parts)


# ── DB(읽기 전용) ──────────────────────────────────────────


@contextmanager
def connect_read_only() -> Iterator[psycopg.Connection]:
    """요청 처리용 연결. API 사용자(sari_api)도 읽기 전용이지만 트랜잭션도 읽기 전용으로 둔다.

    shortcut: 요청마다 연결한다(Lambda 동시 1요청). 지연이 문제면 전역 연결 재사용으로 바꾼다.
    DATABASE_URL에 options가 있어도 여기 statement_timeout 옵션이 그것을 대신한다.
    """
    dsn = os.environ.get("DATABASE_URL", "")
    with psycopg.connect(
        dsn,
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

# S1b rent_stats와 같은 규칙(월세 계약, 통계 기간, 동 → 구 → 서울 대체, 표본 MIN_SAMPLE)을
# 요청의 면적 구간·주거유형 조합으로 그 자리에서 다시 센다. 여러 동에 걸친 법정동의 거래는
# 각 동에 모두 들어간다(rent_stats의 shared_beop와 같다).
# shortcut: 계약을 매번 훑는다. 느리면 plan S4 위험 항목대로 인덱스 → 2차원 히스토그램으로 바꾼다.
_FACTS = """
WITH w AS (
  SELECT beop_cd10, rent_man, deposit_man,
         (deposit_man <= %(max_deposit)s AND rent_man <= %(max_rent)s)::int AS fit,
         rent_man + deposit_man * %(rate)s::float8 / 1200 AS conv
  FROM rent_contract
  WHERE rent_kind = 'wolse' AND contract_date BETWEEN %(start)s AND %(end)s
    AND area_band = %(band)s AND housing_type = ANY(%(types)s)
),
agg AS (
  SELECT 1 AS pri, m.adm_cd10::text AS key, count(*) AS n, avg(fit) AS share,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY rent_man) AS rent,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY deposit_man) AS dep,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY conv) AS conv
  FROM w JOIN adm_beop_map m USING (beop_cd10) GROUP BY m.adm_cd10
  UNION ALL
  SELECT 2, left(beop_cd10, 5), count(*), avg(fit),
         percentile_cont(0.5) WITHIN GROUP (ORDER BY rent_man),
         percentile_cont(0.5) WITHIN GROUP (ORDER BY deposit_man),
         percentile_cont(0.5) WITHIN GROUP (ORDER BY conv)
  FROM w GROUP BY left(beop_cd10, 5)
  UNION ALL
  SELECT 3, '11', count(*), avg(fit),
         percentile_cont(0.5) WITHIN GROUP (ORDER BY rent_man),
         percentile_cont(0.5) WITHIN GROUP (ORDER BY deposit_man),
         percentile_cont(0.5) WITHIN GROUP (ORDER BY conv)
  FROM w
)
SELECT DISTINCT ON (d.adm_cd10) d.adm_cd10, d.gu_name || ' ' || d.dong_name,
       a.pri, a.n, a.share, a.rent, a.dep, a.conv,
       s.amenity_score, s.transit_score, s.amenity_counts
FROM adm_dong d
LEFT JOIN agg a ON a.n > 0 AND (a.n >= %(min_n)s OR a.pri = 3) AND (
  (a.pri = 1 AND a.key = d.adm_cd10) OR (a.pri = 2 AND a.key = left(d.adm_cd10, 5)) OR a.pri = 3)
LEFT JOIN dong_score s ON s.adm_cd10 = d.adm_cd10
ORDER BY d.adm_cd10, a.pri
"""

_LEVELS: dict[int, Fallback] = {1: "dong", 2: "gu", 3: "seoul"}


def fetch_area_facts(
    conn: psycopg.Connection,
    area_band: str,
    housing_types: Sequence[str],
    max_deposit: int,
    max_rent: int,
) -> tuple[dict[str, AreaFacts], SourceMeta]:
    """행정동마다 예산 안 비율·중앙값(대체 포함)·S3 점수와 출처 기준일을 읽는다."""
    start, end, rent_computed, scores_computed, rate_month, rate = fetch_one(
        conn, _META, {"size_band": SIZE_BAND[area_band]}
    )
    meta = SourceMeta(
        start,
        end,
        rent_computed,
        scores_computed,
        rate_month,
        None if rate is None else float(rate),
    )
    rows = conn.execute(
        _FACTS,
        {
            "max_deposit": max_deposit,
            "max_rent": max_rent,
            "rate": meta.rate_pct,
            "start": start,
            "end": end,
            "band": area_band,
            "types": list(housing_types),
            "min_n": MIN_SAMPLE,
        },
    ).fetchall()
    facts = {}
    for code, name, pri, n, share, rent, dep, conv, amenity, transit, counts in rows:
        facts[code] = AreaFacts(
            code,
            name,
            None
            if pri is None
            else RentFacts(
                n, float(share), rent, dep, None if conv is None else float(conv), _LEVELS[pri]
            ),
            amenity,
            transit,
            dict(counts or {}),
        )
    return facts, meta
