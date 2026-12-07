"""POST /v1/recommendations/buildings (S6b). 계산은 sari.recommend_buildings, 여기는 입출력만.

통근 그래프는 S4와 같은 CommuteStore를 쓴다. 대상 동 대표점과 좌표 건물을 한 번의 다익스트라로
함께 계산한다. 예상 월세는 S7a 내보내기(SARI_RENT_MODEL_DIR)가 있으면 그 값, 없으면 최근 중앙값이다.
"""

import csv
import logging
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends

from sari.api.areas import CommuteData, CommuteDep, CommuteStore, build_sources, round_or_none
from sari.api.errors import AppError, validation_error
from sari.api.predictions import (
    RentPredictions,
    load_predictions,
    load_published_predictions,
    s7a_key,
)
from sari.api.safety_ranking import plan_ranking
from sari.api.safety_source import UNKNOWN, SafetyDep, SafetySource, SafetyValue
from sari.api.schemas import (
    Building,
    BuildingAmenity,
    BuildingBreakdown,
    BuildingCommute,
    BuildingCommuteMeta,
    BuildingData,
    BuildingDong,
    BuildingEnvelope,
    BuildingMeta,
    BuildingRequest,
    BuildingSafety,
    BuildingSources,
    BuildingStation,
    DongCommute,
    DongRent,
    ErrorEnvelope,
    Expected,
    ExpectedStep,
    Funnel,
    Point,
    Reason,
    Recent,
    RentModelSource,
    RentModelStatus,
    SafetyRanking,
)
from sari.commute.calc import CommuteResult, DongWalk, commute_minutes
from sari.data.rent import type_mask
from sari.recommend import FACTORS, HOUSING_TYPES, connect_read_only, fetch_source_meta
from sari.recommend_buildings import (
    BUILDING_TYPES,
    MIN_CANDIDATES,
    SMALL_SAMPLE,
    TYPE_IDS,
    BuildingRow,
    Candidate,
    DongRow,
    ExpectedSource,
    Filters,
    FunnelCounts,
    RankedBuilding,
    amenity_counts,
    fetch_building_rows,
    fetch_dong_rows,
    rank_buildings,
    reason_text,
    run_funnel,
    shortage_reason,
    shown_step,
    unknown_dongs,
)
from sari.recommend_buildings import DongRent as DongRentFacts

logger = logging.getLogger(__name__)
router = APIRouter()

PREDICTION_RETRY_S = 300  # 예측 파일 읽기에 실패하면 이만큼 기다렸다 다시 읽는다
Steps = tuple[tuple[float, float], ...]
Estimate = tuple[ExpectedSource, Steps]


# ── S7a 예측: 처음 쓸 때 읽어 두고 재사용한다 ───────────────────


class PredictionStore:
    """SARI_RENT_MODEL_DIR(derived/rent-model/<수집일>/)의 예측을 처음 쓸 때 읽어 둔다.

    없거나 읽지 못하면 최근 중앙값으로 답하고(expected.source = recent_median, 응답에 드러난다)
    오류 로그를 남긴다. 실패는 PREDICTION_RETRY_S 동안 기억한다. 깨진 큰 파일을 요청마다 다시
    읽고 파싱하면 지연·메모리가 요청마다 들고 오류 로그가 쌓인다(보안 리뷰 MEDIUM 1).
    shortcut: 로컬 경로만 읽는다. S3 derived/에서 받는 방법은 통근 그래프와 같이 인프라에서 정한다.
    """

    def __init__(
        self, data: RentPredictions | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._data = data
        self._clock = clock
        self._failed_at: float | None = None

    def load(self) -> tuple[RentPredictions | None, RentModelStatus]:
        """(예측, 상태). 상태는 meta.sources.rent_model_status로 응답에 드러난다."""
        if self._data is not None:
            return self._data, "ok"
        folder = os.environ.get("SARI_RENT_MODEL_DIR")
        if not folder:
            return None, "not_configured"
        now = self._clock()
        if self._failed_at is not None and now - self._failed_at < PREDICTION_RETRY_S:
            return None, "unavailable"
        try:
            self._data = load_predictions(Path(folder))
        except (OSError, ValueError, KeyError, TypeError, csv.Error) as e:
            self._failed_at = now
            # 운영 설정 경로의 파일 이야기라 요청 값이 섞이지 않는다. 종류만 남긴다(경로 없음).
            logger.error("rent model load failed: %s", type(e).__name__)
            return None, "unavailable"
        self._failed_at = None
        return self._data, "ok"

    def get(self) -> RentPredictions | None:
        return self.load()[0]


_predictions = PredictionStore()


def get_prediction_store() -> PredictionStore:
    return _predictions


PredictionDep = Annotated[PredictionStore, Depends(get_prediction_store)]


# ── 응답 조립 ──────────────────────────────────────────────


def _expected(row: BuildingRow, band: str, predictions: RentPredictions | None) -> Estimate:
    stats = row.stats
    if stats is None:  # 후보는 통계가 있다(run_funnel). 여기 오면 버그다
        raise RuntimeError(f"통계 없는 건물이 후보에 들어왔다: {row.key}")
    if predictions is not None:
        key = s7a_key(row.beop_cd10, row.san, row.main_no, row.sub_no, row.housing_type)
        found = predictions.by_key.get((key, band))
        if found is not None:
            return found.source, found.steps
    # 보증금 p50은 여기서 소수 1자리로 반올림한다. shown_step의 상한 비교도 이 반올림값으로 한다
    return "recent_median", ((round(stats.deposit_p50, 1), stats.rent_p50),)


def _walk_of(c: Candidate, commute: CommuteData) -> DongWalk:
    if c.basis == "building" and c.row.walk is not None:
        return c.row.walk
    return commute.dongs[c.row.adm_cd10]


def _building(
    position: int,
    r: RankedBuilding,
    req: BuildingRequest,
    commute: CommuteData,
    dong_rent: DongRentFacts | None,
    predictions: RentPredictions | None,
    safety: SafetyValue = UNKNOWN,
) -> Building:
    c = r.candidate
    row, s, cm = c.row, c.stats, c.commute
    if cm.mode == "unreachable":  # run_funnel이 inf 통근을 빼므로 여기 오면 버그다
        raise RuntimeError(f"닿지 않는 건물이 결과에 들어왔다: {row.key}")
    walk = _walk_of(c, commute)
    station = commute.graph.stations[cm.nearest_station]
    source, steps = _expected(row, req.area_band, predictions)
    shown = shown_step(source, steps, s, req.budget.max_deposit)
    return Building(
        rank=position,
        building_id=row.key,
        name=row.name,
        type=TYPE_IDS[row.housing_type],
        address=row.address,
        location=None if row.point is None else Point(lat=row.point[0], lng=row.point[1]),
        area_band=req.area_band,
        area_m2=round_or_none(s.area_m2),
        build_year=s.build_year,
        recent=Recent(
            median_rent=round(s.rent_p50, 1),
            median_deposit=round(s.deposit_p50, 1),
            rent_p25=round(s.rent_p25, 1),
            rent_p75=round(s.rent_p75, 1),
            n=s.n,
            latest_contract=s.latest_contract.isoformat(),
            small_sample=s.n < SMALL_SAMPLE,
        ),
        expected=Expected(
            source=source,
            # 보증금은 shown_step이 비교한 값 그대로 보내고, 월세만 여기서 반올림한다.
            steps=[ExpectedStep(deposit=d, rent=round(v, 1)) for d, v in steps],
            shown=None
            if shown is None
            else ExpectedStep(deposit=shown[0], rent=round(shown[1], 1)),
        ),
        station=BuildingStation(
            id=station.id,
            name=station.name,
            lines=list(station.lines),
            walk_min=round(cm.nearest_walk_min),
            distance_m=round(walk.nearest_km * 1000),
            far_from_station=cm.far_from_station,
            basis=c.basis,
        ),
        commute=BuildingCommute(
            minutes=round(cm.minutes), transfers=cm.transfers, mode=cm.mode, basis=c.basis
        ),
        amenity=BuildingAmenity(
            counts=amenity_counts(c.scores.amenity_counts if c.scores else None),
            basis=c.score_basis,
        ),
        score=round(r.score, 1),
        breakdown=BuildingBreakdown.model_validate(
            {
                **{k: round_or_none(r.breakdown[k]) for k in FACTORS},
                "safety": round_or_none(r.safety),
            }
        ),
        reason=Reason(
            text=reason_text(r, station.name, dong_rent, (source, shown)),
            source="template",
        ),
        # 표시용 값은 안심 중요도와 무관하게 SafetySource에서 온다. basis는 저장된 좌표가 있으면
        # building(plan S10b)
        safety=BuildingSafety(
            band=safety.band,
            cctv_count=safety.cctv_count,
            bell_count=safety.bell_count,
            basis="dong" if row.point is None else "building",
        ),
    )


def _dong_commute(result: CommuteResult | None) -> DongCommute | None:
    if result is None or result.mode == "unreachable":
        return None
    return DongCommute(minutes=round(result.minutes), transfers=result.transfers, mode=result.mode)


def _dong(
    dong: DongRow,
    counts: FunnelCounts,
    buildings: list[Building],
    commute: CommuteResult | None,
    has_types: bool,
) -> BuildingDong:
    rent = dong.rent
    return BuildingDong(
        adm_cd10=dong.adm_cd10,
        name=dong.name,
        rent=None
        if rent is None
        else DongRent(
            median_rent=round(rent.median_rent, 1),
            median_deposit=round(rent.median_deposit, 1),
            n=rent.n,
            fallback=rent.fallback,
        ),
        commute=_dong_commute(commute),
        candidates=counts.commute,
        funnel=Funnel(**vars(counts)),
        shortage_reason=shortage_reason(counts, building_types=has_types),
        buildings=buildings,
    )


def _log_stale(rows: Mapping[str, Sequence[BuildingRow]]) -> None:
    stale = {r.key for rs in rows.values() for r in rs if r.stale_walk}
    if stale:  # 건물 도보(S6a)를 지금 그래프로 다시 계산해야 한다
        logger.warning(
            "건물 %d개는 좌표가 있지만 도보가 없거나 그래프가 달라 동 기준으로 답했다", len(stale)
        )


def _with_safety(
    candidates: Sequence[Candidate],
    by_building: Mapping[str, SafetyValue],
    by_dong: Mapping[str, SafetyValue],
) -> tuple[list[Candidate], dict[tuple[str, str], SafetyValue]]:
    """후보마다 안심 값을 붙인다. 좌표가 저장된 건물은 건물 값, 나머지는 그 동의 동 값이다.

    같은 건물이 여러 동에 나오면 (건물 키, 동)마다 따로 붙는다(동별로 다른 동 값을 각각 센다).
    """
    values = {
        (c.row.key, c.row.adm_cd10): (
            by_building.get(c.row.key, UNKNOWN)
            if c.row.point is not None
            else by_dong.get(c.row.adm_cd10, UNKNOWN)
        )
        for c in candidates
    }
    scored = [replace(c, safety_score=values[c.row.key, c.row.adm_cd10].score) for c in candidates]
    return scored, values


def _rank_per_dong(
    req: BuildingRequest,
    candidates: Sequence[Candidate],
    rate_pct: float | None,
    values: Mapping[tuple[str, str], SafetyValue],
    commute: CommuteData,
    dongs: Mapping[str, DongRow],
    predictions: RentPredictions | None,
) -> tuple[dict[str, list[Building]], SafetyRanking | None]:
    """안심 값이 붙은 전체 후보로 순위·상태를 판정한 뒤, 동마다 limit개만 자른다."""
    weights, safety_weight, state = plan_ranking(req.weights, [c.safety_score for c in candidates])
    per_dong: dict[str, list[Building]] = {code: [] for code in req.adm_cd10s}
    for r in rank_buildings(candidates, weights, rate_pct, safety_weight):
        code = r.candidate.row.adm_cd10
        if len(per_dong[code]) < req.limit:
            value = values[r.candidate.row.key, code]
            rank = len(per_dong[code]) + 1
            per_dong[code].append(
                _building(rank, r, req, commute, dongs[code].rent, predictions, value)
            )
    return per_dong, state


def _recommend(
    req: BuildingRequest,
    store: CommuteStore,
    prediction_store: PredictionStore,
    safety: SafetySource,
) -> BuildingEnvelope:
    # 목적지는 메모리 그래프 계산에만 쓰고 DB·로그로 보내지 않는다(데이터 규칙 1).
    dest = req.destination
    types = [BUILDING_TYPES[t] for t in req.housing_types if t in BUILDING_TYPES]
    # 동 시세는 건물 후보와 같은 유형으로 본다. 단독다가구만 고르면 그 유형의 동 시세(D2).
    mask = type_mask(types or [HOUSING_TYPES[t] for t in req.housing_types])
    codes = req.adm_cd10s
    with connect_read_only() as conn:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        missing = unknown_dongs(conn, codes)
        if missing:
            raise validation_error([f"adm_cd10s.{i}" for i in missing])
        src = fetch_source_meta(conn, req.area_band)
        start, end, computed = src.period_start, src.period_end, src.rent_computed
        if start is None or end is None or computed is None:
            raise AppError(503, "RENT_DATA_UNAVAILABLE")
        commute = store.get(conn)
        dongs = fetch_dong_rows(conn, codes, req.area_band, mask)
        rows = (
            fetch_building_rows(
                conn, codes, types, req.area_band, commute.graph_sha256, commute.graph.stations
            )
            if types
            else {}
        )
        predictions, model_status = prediction_store.load()

        if model_status == "not_configured":
            predictions, model_status = load_published_predictions(
                conn,
                sorted({r.key for rs in rows.values() for r in rs}),
                req.area_band,
                end,
                commute.graph_sha256,
            )

        dong_safety = safety.dongs(
            conn, [code for code, items in rows.items() if any(row.point is None for row in items)]
        )
        _log_stale(rows)
        no_walk = [c for c in codes if c not in commute.dongs]
        if no_walk:  # S4와 같은 경고(그래프·대표점 재빌드 필요). 그 동의 동 기준 건물은 빠진다
            logger.warning("통근 데이터에 없는 행정동 %d개", len(no_walk))
        walks: dict[str, DongWalk] = {c: commute.dongs[c] for c in codes if c in commute.dongs}
        walks.update({r.key: r.walk for rs in rows.values() for r in rs if r.walk is not None})
        # 결과 dongs에는 동 코드와 건물 키가 함께 들어 있다(형식이 달라 겹치지 않는다).
        batch = commute_minutes(commute.graph, dest.lat, dest.lng, walks)
        by_point = batch.dongs

        filters = Filters(
            req.budget.max_deposit, req.budget.max_rent, req.min_build_year, req.max_commute_min
        )
        funnels: dict[str, FunnelCounts] = {}
        candidates: list[Candidate] = []
        for code in codes:
            passed, funnels[code] = run_funnel(
                rows.get(code, []), by_point, by_point.get(code), dongs[code].scores, filters
            )
            candidates += passed
        building_points = {
            c.row.key: (c.row.adm_cd10, *c.row.point) for c in candidates if c.row.point is not None
        }
        by_building = safety.buildings(conn, building_points)
    candidates, safety_values = _with_safety(candidates, by_building, dong_safety)
    per_dong, safety_ranking = _rank_per_dong(
        req, candidates, src.rate_pct, safety_values, commute, dongs, predictions
    )
    out = [_dong(dongs[c], funnels[c], per_dong[c], batch.dongs.get(c), bool(types)) for c in codes]
    returned = [b for d in out for b in d.buildings]
    sources = build_sources(src, computed.isoformat())
    meta = BuildingMeta(
        rent_period=f"{start:%Y-%m}~{end:%Y-%m}",
        sources=BuildingSources(
            **sources.model_dump(),
            rent_model=None
            if predictions is None
            else RentModelSource(as_of=predictions.as_of, base_date=predictions.base_date),
            rent_model_status=model_status,
        ),
        commute=BuildingCommuteMeta(
            mode="subway",
            dest_far_from_station=batch.dest_far_from_station,
            building_basis=sum(b.commute.basis == "building" for b in returned),
            dong_basis=sum(b.commute.basis == "dong" for b in returned),
        ),
        candidates=len(candidates),
        min_candidates=MIN_CANDIDATES,
        detached_dong_only="detached" in req.housing_types,
        safety_ranking=safety_ranking,
    )
    return BuildingEnvelope(success=True, data=BuildingData(dongs=out), error=None, meta=meta)


_ERRORS: dict[int | str, dict] = {s: {"model": ErrorEnvelope} for s in (413, 422, 500, 503)}


@router.post("/v1/recommendations/buildings", response_model=BuildingEnvelope, responses=_ERRORS)
def recommend_buildings(
    req: BuildingRequest, store: CommuteDep, predictions: PredictionDep, safety: SafetyDep
) -> BuildingEnvelope:
    """대상 행정동 안에서 하드 필터를 통과한 건물·단지를 동마다 적합도 순으로 돌려준다.

    인증 없는 공개 API다. 요청 로그에는 지연시간과 결과 수만 남긴다(목적지 없음).
    """
    started = time.perf_counter()
    result = _recommend(req, store, predictions, safety)
    latency_ms = (time.perf_counter() - started) * 1000
    results = sum(len(d.buildings) for d in result.data.dongs)
    logger.info("buildings ok latency_ms=%.0f results=%d", latency_ms, results)
    return result
