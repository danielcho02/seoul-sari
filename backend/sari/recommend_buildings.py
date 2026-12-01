"""건물·단지 추천(S6b): 대상 행정동 안 건물 → 하드 필터 퍼널 → 후보 안 백분위 가중합 → 템플릿 이유.

후보는 S6a 건물 표(building·building_dong·building_stats·building_station_walk·building_score)다.

- 하드 필터(퍼널 순서): 요청 유형(D2: 아파트·오피스텔·연립다세대) → 선호 면적 구간 통계가 있음 →
  최근 12개월 중앙값이 예산 안(월세 ≤ 최대 월세, 보증금 ≤ 최대 보증금) → 건축연도 하한 → 통근 상한.
  후보가 MIN_CANDIDATES 미만인 동에는 처음으로 그 밑이 된 단계를 이유 코드로 붙인다.
- 통근(D1): 좌표가 저장된 건물(OA-15818 아파트) 가운데 building_station_walk가 지금 그래프로
  계산된 건물만 건물 좌표 기준으로 새로 계산한다(basis = building). 나머지는 동 대표점 값을 쓰고
  basis = dong으로 밝힌다.
- 점수: S4와 같은 중간 순위 백분위 × 사용자 중요도 가중합(sari.recommend). 같은 요청의 모든 후보
  건물 안에서 비교한다. 주거비 = 환산월세(월세 중앙값 + 보증금 중앙값 × 전환율 / 12, 전환율이
  없으면 월세 중앙값)가 낮을수록, 교통·생활편의 = building_score(건물 기준일 때) 또는 dong_score.

요청 처리 경로라 DB는 읽기 전용 트랜잭션으로만 읽고(sari.recommend.connect_read_only), 쿼리는
파라미터 바인딩만 쓴다. 목적지 좌표는 DB에 보내지 않는다. 좌표가 없는 건물을 서버에서 지오코딩하지
않는다(데이터 규칙 1: 지도 핀은 프런트가 브라우저에서 그때그때).
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Container, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

import psycopg

from sari.commute.calc import CommuteResult, DongWalk
from sari.commute.params import MAX_WALK_KM
from sari.data.amenity import CATEGORIES
from sari.data.jibun import Jibun
from sari.recommend import (
    UNKNOWN_PERCENTILE,
    Fallback,
    fmt_num,
    safety_weighted_score,
    sort_by_score,
)

Basis = Literal["building", "dong"]
BuildingType = Literal["apartment", "officetel", "rowhouse"]  # D2-B. 단독다가구는 동 시세에만
ExpectedSource = Literal["model", "baseline", "recent_median"]
ShortageReason = Literal[
    "NO_BUILDING_TYPE",  # 요청 유형이 단독다가구뿐이다(D2: 동 단위만 제공)
    "FEW_BUILDINGS",  # 후보 기준(12개월 월세 3건)을 넘는 건물이 5개 미만
    "FEW_IN_AREA_BAND",  # 그중 선호 면적 구간 통계가 있는 건물이 5개 미만
    "FEW_IN_BUDGET",  # 그중 최근 중앙값이 예산 안인 건물이 5개 미만
    "FEW_IN_BUILD_YEAR",  # 그중 건축연도 하한을 넘는 건물이 5개 미만
    "FEW_IN_COMMUTE",  # 그중 통근 상한 안인 건물이 5개 미만
]

MIN_CANDIDATES = 5  # plan S6b 수락 기준: 동마다 예산 안 후보 5개 이상. 모자라면 이유를 붙인다
SMALL_SAMPLE = 10  # 건물 표본이 이보다 적으면 small_sample(동 시세와 나란히 본다, 설정값)
QUANTILE_SAMPLE = 5  # 예상 월세 단계 상한(#95): 표본이 이보다 적으면 보증금 p75 대신 p50
BUILDING_TYPES: dict[BuildingType, str] = {
    "apartment": "아파트",
    "officetel": "오피스텔",
    "rowhouse": "연립다세대",
}
TYPE_IDS: dict[str, BuildingType] = {name: tid for tid, name in BUILDING_TYPES.items()}
_STAGES: tuple[tuple[str, ShortageReason], ...] = (
    ("buildings", "FEW_BUILDINGS"),
    ("area_band", "FEW_IN_AREA_BAND"),
    ("budget", "FEW_IN_BUDGET"),
    ("build_year", "FEW_IN_BUILD_YEAR"),
    ("commute", "FEW_IN_COMMUTE"),
)


@dataclass(frozen=True)
class Scores:
    amenity_score: float | None
    transit_score: float | None
    amenity_counts: dict[str, int | None]


@dataclass(frozen=True)
class BandStats:
    """건물 × 요청 면적 구간 통계(building_stats)."""

    rent_p25: float
    rent_p50: float
    rent_p75: float
    deposit_p50: float
    deposit_p75: float
    n: int
    latest_contract: date
    build_year: int | None
    area_m2: float | None


@dataclass(frozen=True)
class BuildingRow:
    """대상 동 하나에 속한 건물 하나. shared_beop 건물은 후보 동마다 한 행이다."""

    adm_cd10: str
    key: str
    name: str
    housing_type: str  # 아파트·오피스텔·연립다세대
    address: str  # 지번 주소. 좌표 없는 건물의 지도 핀은 프런트가 이 주소로 지오코딩한다
    beop_cd10: str
    san: bool
    main_no: int
    sub_no: int
    point: tuple[float, float] | None  # (위도, 경도). D1: OA-15818 아파트만
    stats: BandStats | None  # 요청 면적 구간 통계가 없으면 None
    walk: DongWalk | None  # 지금 그래프로 계산한 가까운 역 도보. 있으면 통근을 건물 기준으로
    stale_walk: bool  # 좌표·도보는 있지만 그래프가 달라 쓰지 않았다(동 기준으로 내려감)
    scores: Scores | None  # building_score(좌표 건물만)


@dataclass(frozen=True)
class DongRent:
    median_rent: float
    median_deposit: float
    n: int
    fallback: Fallback


@dataclass(frozen=True)
class DongRow:
    adm_cd10: str
    name: str
    rent: DongRent | None
    scores: Scores | None


@dataclass(frozen=True)
class FunnelCounts:
    buildings: int
    area_band: int
    budget: int
    build_year: int
    commute: int


@dataclass(frozen=True)
class Filters:
    max_deposit: int
    max_rent: int
    min_build_year: int | None
    max_commute_min: int


@dataclass(frozen=True)
class Candidate:
    """하드 필터를 모두 통과한 건물(통계·통근 값이 반드시 있다)."""

    row: BuildingRow
    stats: BandStats
    commute: CommuteResult
    basis: Basis  # 통근·역 거리 기준
    scores: Scores | None
    score_basis: Basis  # 교통·생활편의 점수 기준
    safety_score: float | None = None  # S10b 순위용 원점수(좌표 건물은 건물 값, 나머지는 동 값)


@dataclass(frozen=True)
class RankedBuilding:
    candidate: Candidate
    breakdown: dict[str, float | None]
    score: float
    safety: float | None = None  # 안심 백분위. breakdown과 따로 둔다


# ── 순수 함수 ──────────────────────────────────────────────


def shortage_reason(counts: FunnelCounts, *, building_types: bool) -> ShortageReason | None:
    """후보가 MIN_CANDIDATES 미만이면 처음으로 그 밑이 된 퍼널 단계. 넉넉하면 None."""
    if not building_types:
        return "NO_BUILDING_TYPE"
    if counts.commute >= MIN_CANDIDATES:
        return None
    for stage, reason in _STAGES:
        if getattr(counts, stage) < MIN_CANDIDATES:
            return reason
    raise AssertionError("퍼널은 단계마다 줄기만 한다")  # pragma: no cover


def in_budget(stats: BandStats, f: Filters) -> bool:
    return stats.rent_p50 <= f.max_rent and stats.deposit_p50 <= f.max_deposit


def run_funnel(
    rows: Sequence[BuildingRow],
    commutes: Mapping[str, CommuteResult],
    dong_commute: CommuteResult | None,
    dong_scores: Scores | None,
    f: Filters,
) -> tuple[list[Candidate], FunnelCounts]:
    """한 동의 건물을 하드 필터 순서대로 거른다. commutes는 건물 키 → 건물 기준 통근."""
    banded = [(r, r.stats) for r in rows if r.stats is not None]
    budget = [(r, s) for r, s in banded if in_budget(s, f)]
    built = [
        (r, s)
        for r, s in budget
        if f.min_build_year is None
        or (s.build_year is not None and s.build_year >= f.min_build_year)
    ]
    passed = []
    for r, s in built:
        own = commutes.get(r.key) if r.walk is not None else None
        commute, basis = (own, "building") if own is not None else (dong_commute, "dong")
        if commute is None or commute.minutes > f.max_commute_min:  # 닿지 않음(inf) 포함
            continue
        use_own = basis == "building" and r.scores is not None
        scores, score_basis = (r.scores, "building") if use_own else (dong_scores, "dong")
        passed.append(Candidate(r, s, commute, basis, scores, score_basis))
    counts = FunnelCounts(len(rows), len(banded), len(budget), len(built), len(passed))
    return passed, counts


def converted_rent(stats: BandStats, rate_pct: float | None) -> float:
    """환산월세 = 월세 중앙값 + 보증금 중앙값 × 전환율 / 12(중앙값끼리, S4와 같은 방식)."""
    if rate_pct is None:
        return stats.rent_p50
    return stats.rent_p50 + stats.deposit_p50 * rate_pct / 1200


def pooled_percentiles(keys: Sequence[str], values: Sequence[float | None]) -> list[float | None]:
    """중간 순위 백분위(sari.recommend.percentile_ranks와 같은 식)를 (건물 키, 값) 중복 없이 센다.

    공유 법정동 건물은 후보 동마다 한 번씩 나온다. 같은 건물·같은 값(주거비, 건물 기준 점수)을
    두 번 세면 다른 건물의 백분위가 밀린다(리뷰 MEDIUM). 동 기준 값이 동마다 다르면 둘 다 센다.
    모르는 값(None)은 빼고 None으로 둔다.
    """
    pool = sorted({(k, v) for k, v in zip(keys, values, strict=True) if v is not None})
    ref = sorted(v for _, v in pool)
    return [
        None if v is None else 100.0 * (bisect_left(ref, v) + bisect_right(ref, v)) / 2 / len(ref)
        for v in values
    ]


def rank_buildings(
    candidates: Sequence[Candidate],
    weights: Mapping[str, float],
    rate_pct: float | None,
    safety_weight: float = 0.0,
) -> list[RankedBuilding]:
    """모든 대상 동의 후보 건물 안 백분위를 가중합한다. 같은 점수는 건물 키 순.

    safety_weight는 S10b 안심 중요도다(0이면 기존). 안심 백분위도 (건물 키, 값) 중복 없이 센다.
    """
    if not candidates:
        return []
    keys = [c.row.key for c in candidates]
    cost = pooled_percentiles(keys, [-converted_rent(c.stats, rate_pct) for c in candidates])
    commute = pooled_percentiles(keys, [-c.commute.minutes for c in candidates])
    station = pooled_percentiles(
        keys, [None if c.scores is None else c.scores.transit_score for c in candidates]
    )
    amenity = pooled_percentiles(
        keys, [None if c.scores is None else c.scores.amenity_score for c in candidates]
    )
    safety = pooled_percentiles(keys, [c.safety_score for c in candidates])
    ranked = []
    for c, a, b, s, m, p in zip(candidates, cost, commute, station, amenity, safety, strict=True):
        breakdown: dict[str, float | None] = {"cost": a, "commute": b, "station": s, "amenity": m}
        score = safety_weighted_score(breakdown, p, weights, safety_weight)
        ranked.append(RankedBuilding(c, breakdown, score, p))
    return sort_by_score(ranked, lambda r: r.candidate.row.key)


def shown_step(
    source: ExpectedSource, steps: Sequence[tuple[float, float]], stats: BandStats, max_deposit: int
) -> tuple[float, float] | None:
    """화면에 표시할 예상 월세 단계 하나(#95, PRD 5.5). steps는 (보증금, 월세) 오름차순.

    model·baseline은 이유 문장에도 이 단계를 쓴다.
    model·baseline은 min(보증금 상한, 건물 보증금 p75) 이하에서 가장 높은 단계다. 거래된 적 없는
    높은 보증금으로 외삽하지 않으려는 상한이고, 표본이 QUANTILE_SAMPLE건보다 적으면 p50을 쓴다.
    그런 단계가 없으면 상한 이하에서 가장 낮은 단계(보증금이 낮은 원룸이 흔하다), 그것도 없으면
    None.
    recent_median은 단계 하나라 상한 이하면 그 단계다.
    같은 보증금 단계가 여럿이면 "가장 높은 단계"와 recent_median은 마지막 것(월세가 가장 높은 것),
    "가장 낮은 단계"는 첫 것(월세가 가장 낮은 것)이다.
    """
    affordable = [s for s in steps if s[0] <= max_deposit]
    if not affordable:
        return None
    if source == "recent_median":
        return affordable[-1]
    q = stats.deposit_p75 if stats.n >= QUANTILE_SAMPLE else stats.deposit_p50
    under = [s for s in affordable if s[0] <= q]
    return under[-1] if under else affordable[0]


_SCOPE = {"dong": "동", "gu": "구", "seoul": "서울"}
_SCORE_NAME = {"station": "교통", "amenity": "생활편의"}
_EXPECTED_NAME = {"model": "학습 모델", "baseline": "기준선(환산월세 중앙값)"}


def reason_text(
    r: RankedBuilding,
    station_name: str,
    dong_rent: DongRent | None,
    expected: tuple[ExpectedSource, tuple[float, float] | None],
) -> str:
    """계산된 수치만으로 만든 문장. 수치 밖의 판단(좋다·싸다 등)은 넣지 않는다."""
    c = r.candidate
    s, cm = c.stats, c.commute
    station = station_name if station_name.endswith("역") else f"{station_name}역"
    parts = [
        f"최근 12개월 월세 신규 계약 {s.n}건의 중앙값은 월세 {fmt_num(s.rent_p50)}만원"
        f"(보증금 {fmt_num(s.deposit_p50)}만원)입니다."
    ]
    if s.n < SMALL_SAMPLE:
        if dong_rent is None:
            parts.append(f"표본이 {s.n}건뿐이라 중앙값이 흔들릴 수 있습니다.")
        else:
            scope = _SCOPE[dong_rent.fallback]
            rent, deposit = fmt_num(dong_rent.median_rent), fmt_num(dong_rent.median_deposit)
            parts.append(
                f"표본이 {s.n}건뿐이라 {scope} 시세(월세 중앙값 {rent}만원,"
                f" 보증금 {deposit}만원, {dong_rent.n}건)와 함께 보세요."
            )
    source, shown = expected  # shown = shown_step(...)
    if source in _EXPECTED_NAME and shown is not None:
        deposit, rent = shown
        # 패널의 Intl.NumberFormat처럼 보증금은 십진수 기준으로 반올림한다.
        shown_deposit = Decimal(str(deposit)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        deposit_text = f"{shown_deposit:,f}".removesuffix(".0")
        rent_text = f"{rent:,.1f}".removesuffix(".0")
        parts.append(
            f"보증금 {deposit_text}만원이면 예상 월세는 {rent_text}만원입니다"
            f"({_EXPECTED_NAME[source]})."
        )
    if cm.mode == "subway":
        trip = f"목적지까지 지하철로 {round(cm.minutes)}분(환승 {cm.transfers}회) 걸립니다."
    else:
        trip = f"목적지까지 걸어서 {round(cm.minutes)}분 걸립니다."
    parts.append(f"{station}까지 걸어서 {round(cm.nearest_walk_min)}분, {trip}")
    if c.basis == "dong" and c.row.point is None:
        parts.append("이 건물은 저장된 좌표가 없어 역 거리와 통근시간은 동 대표점 기준입니다.")
    elif c.basis == "dong":  # 좌표는 있지만 도보가 없거나 지금 지하철 그래프로 계산되지 않았다
        parts.append(
            "역 거리와 통근시간은 동 대표점 기준입니다(건물 도보 자료를 다시 계산하는 중)."
        )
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

# 대상 동 → 건물 키는 building_dong_adm_idx(adm_cd10, building_key)만 읽는다(S6a 리뷰 MEDIUM 7).
# 건물·통계·점수는 기본 키로 찾는다. 역 도보와 점수는 같은 트랜잭션에서 함께 쓰이고 그 그래프
# 버전은 building_score.graph_sha256 하나다(#51). 지금 그래프(sha)와 같을 때만(fresh) 둘 다 쓴다.
# 주소의 법정동 이름은 (그 동, 그 법정동) 매핑에서 읽는다(기본 키 조회).
BUILDING_SQL = """
SELECT bd.adm_cd10, b.building_key, b.display_name, b.housing_type, b.beop_cd10, b.san,
       b.main_no, b.sub_no, d.gu_name, m.beop_name, ST_Y(b.geom), ST_X(b.geom),
       s.rent_p25, s.rent_p50, s.rent_p75, s.deposit_p50, s.deposit_p75, s.n, s.latest_contract,
       s.build_year, s.area_m2_p50,
       w.ids, w.mins, w.km, coalesce(sc.graph_sha256 = %(sha)s, false),
       sc.building_key IS NOT NULL, sc.amenity_score, sc.transit_score, sc.amenity_counts
FROM building_dong bd
JOIN building b ON b.building_key = bd.building_key
JOIN adm_dong d ON d.adm_cd10 = bd.adm_cd10
LEFT JOIN adm_beop_map m ON m.adm_cd10 = bd.adm_cd10 AND m.beop_cd10 = b.beop_cd10
LEFT JOIN building_stats s ON s.building_key = b.building_key AND s.area_band = %(band)s
LEFT JOIN LATERAL (
  SELECT array_agg(x.station_id ORDER BY x.rank) AS ids,
         array_agg(x.walk_min ORDER BY x.rank) AS mins,
         min(x.straight_km) AS km
  FROM building_station_walk x WHERE b.geom IS NOT NULL AND x.building_key = b.building_key
) w ON true
LEFT JOIN building_score sc ON sc.building_key = b.building_key
WHERE bd.adm_cd10 = ANY(%(dongs)s) AND b.housing_type = ANY(%(types)s)
ORDER BY bd.adm_cd10, b.building_key
"""

# 동 시세(같은 유형 부분집합·면적 구간의 S1b rent_stats, 대체 포함)와 S3 동 점수.
DONG_SQL = """
SELECT d.adm_cd10, d.gu_name || ' ' || d.dong_name, s.rent_p50, s.deposit_p50, s.n, s.fallback,
       ds.adm_cd10 IS NOT NULL, ds.amenity_score, ds.transit_score, ds.amenity_counts
FROM adm_dong d
LEFT JOIN rent_stats s
  ON s.adm_cd10 = d.adm_cd10 AND s.type_mask = %(mask)s AND s.area_band = %(band)s
LEFT JOIN dong_score ds ON ds.adm_cd10 = d.adm_cd10
WHERE d.adm_cd10 = ANY(%(dongs)s)
"""


def _float(value: Decimal | float | None) -> float | None:
    return None if value is None else float(value)


def amenity_counts(raw: dict[str, int | None] | None) -> dict[str, int | None]:
    """점수 행이 없으면 6개 카테고리 모두 null(S4와 같다)."""
    return {c: None for c in CATEGORIES} if raw is None else dict(raw)


def address(gu_name: str, beop_name: str | None, beop_cd10: str, jibun: Jibun) -> str:
    """지번 주소(우리 데이터로 만든 문자열이다. 지오코딩 결과가 아니다)."""
    return f"서울특별시 {gu_name} {beop_name or beop_cd10} {jibun.text}"


def fetch_dong_rows(
    conn: psycopg.Connection, dongs: Sequence[str], band: str, mask: int
) -> dict[str, DongRow]:
    rows = conn.execute(DONG_SQL, {"dongs": list(dongs), "band": band, "mask": mask}).fetchall()
    out = {}
    for code, name, rent, dep, n, fallback, has_score, amenity, transit, counts in rows:
        dong_rent = None
        if fallback is not None:
            dong_rent = DongRent(float(rent), float(dep), n, fallback)
        scores = (
            Scores(_float(amenity), _float(transit), amenity_counts(counts)) if has_score else None
        )
        out[code] = DongRow(code, name, dong_rent, scores)
    return out


def fetch_building_rows(
    conn: psycopg.Connection,
    dongs: Sequence[str],
    housing_types: Sequence[str],
    band: str,
    graph_sha256: str | None,
    known_stations: Container[str],
) -> dict[str, list[BuildingRow]]:
    """대상 동마다 요청 유형의 후보 건물(필터 전). 동 코드 → 건물 키 순 목록."""
    params = {"dongs": list(dongs), "types": list(housing_types), "band": band,
              "sha": graph_sha256}  # fmt: skip
    out: dict[str, list[BuildingRow]] = defaultdict(list)
    for row in conn.execute(BUILDING_SQL, params).fetchall():
        (adm, key, name, htype, beop, san, main_no, sub_no, gu, beop_name, lat, lng,
         r25, r50, r75, d50, d75, n, latest, build_year, area, ids, mins, km, fresh,
         has_score, amenity, transit, counts) = row  # fmt: skip
        point = None if lat is None else (float(lat), float(lng))
        stats = None
        if n is not None:
            stats = BandStats(float(r25), float(r50), float(r75), float(d50), float(d75), n,
                              latest, build_year, _float(area))  # fmt: skip
        walk = None
        usable = point is not None and ids and fresh and all(i in known_stations for i in ids)
        if usable and point is not None:
            walk = DongWalk(point[0], point[1], tuple(zip(ids, mins, strict=True)), float(km))
        # 예전 그래프로 낸 점수(교통 점수가 역에 기댄다)는 쓰지 않고 동 점수로 내려간다.
        scores = (
            Scores(_float(amenity), _float(transit), amenity_counts(counts))
            if has_score and fresh
            else None
        )
        out[adm].append(
            BuildingRow(
                adm_cd10=adm,
                key=key,
                name=name,
                housing_type=htype,
                address=address(gu, beop_name, beop, Jibun(san, main_no, sub_no)),
                beop_cd10=beop,
                san=san,
                main_no=main_no,
                sub_no=sub_no,
                point=point,
                stats=stats,
                walk=walk,
                stale_walk=point is not None and walk is None,
                scores=scores,
            )
        )
    return out


def unknown_dongs(conn: psycopg.Connection, dongs: Sequence[str]) -> list[int]:
    """adm_dong에 없는 코드의 요청 위치(0부터)."""
    known = {
        r[0]
        for r in conn.execute(
            "SELECT adm_cd10 FROM adm_dong WHERE adm_cd10 = ANY(%s)", (list(dongs),)
        ).fetchall()
    }
    return [i for i, code in enumerate(dongs) if code not in known]
