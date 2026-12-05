"""예상 월세 모델(S7a) 학습 데이터: rent_contract 월세 계약 → 특징 표, 계약일 기준 시간 분할.

특징은 plan S7a를 따른다: 구·법정동, 유형, 전용면적, 건축연도, 층, 보증금, 계약월,
가까운 역까지 도보시간(S6a가 건물 키로 넘긴다. 없으면 빈 값). 목표는 월세(만원)다.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg

from sari.data.buildings import load_lot_kinds
from sari.data.jibun import (
    TYPE_CODES,
    JibunError,
    normalize_jibun,
    parse_lot_kind,
)
from sari.data.jibun import (
    building_key as canonical_building_key,
)
from sari.data.rent import EXCLUDE_RECENT_MONTHS, stats_period

TEST_MONTHS = 2  # 제외하는 최근 2개월 바로 앞의 완전한 2개월이 시험 기간이다(plan S7a)
CONTRACT_COLUMNS = (
    "beop_cd10", "housing_type", "jibun_main", "jibun_sub", "floor", "build_year",
    "area_m2", "deposit_man", "rent_man", "contract_date",
)  # fmt: skip
TARGET = "rent_man"
DEPOSIT = "deposit_man"
CATEGORICAL = ("gu", "housing_type")
# 법정동(서울 약 470개)은 HGB 범주 상한 255를 넘어 코드 숫자(beop_code)로 넣는다.
NUMERIC = (
    "adm_code",
    "beop_code",
    "area_m2",
    "build_year",
    "floor",
    DEPOSIT,
    "month_idx",
    "station_walk_min",
)
FEATURES = CATEGORICAL + NUMERIC
BUILDING_FEATURES = ("station_walk_min", "build_year")  # S6a가 건물 키별로 넘기는 값
# 전환율(R-ONE 월간)은 수집이 늦으면 마지막 값을 이어 쓰되(S1b) 이만큼까지만 쓴다. 더 오래된 값은
# 수집이 멈춘 것이라 실패한다.
MAX_RATE_CARRY_MONTHS = 3
# 건물 키가 있는 계약 중 S6a 건물 표와 맞은 비율이 이보다 낮으면 키 형식이 어긋난 것으로 본다.
MIN_BUILDING_MATCH = 0.01

Rates = Mapping[tuple[date, str], float]
RATE_BANDS = ("le30", "30to60", "gt60")  # R-ONE 규모 구간

_CONTRACTS = (
    "SELECT beop_cd10, housing_type, jibun_main, jibun_sub, floor, build_year, area_m2::float8,"
    " deposit_man, rent_man, contract_date, natural_key, contract_month FROM rent_contract"
    " WHERE rent_kind = 'wolse' AND new_renewal = '신규'"
    " ORDER BY contract_date, natural_key"
)
_RATES = "SELECT month, size_band, rate_pct::float8 FROM conversion_rate WHERE region = '서울'"


def load_contracts(conn: psycopg.Connection) -> pd.DataFrame:
    """신규 월세 계약과 원본 복구에 필요한 식별자를 읽는다."""
    return pd.DataFrame(
        conn.execute(_CONTRACTS).fetchall(),
        columns=[*CONTRACT_COLUMNS, "natural_key", "contract_month"],
    )


def attach_lot_kinds(
    conn: psycopg.Connection,
    contracts: pd.DataFrame,
    rent_raw: Path,
) -> pd.DataFrame:
    """S6a와 동일한 원본 스냅샷에서 계약별 지번구분을 복구한다."""
    supported = contracts["housing_type"].isin(TYPE_CODES)
    selected = contracts.loc[supported]

    if selected.empty:
        return contracts.assign(lot_kind=None)

    kinds = load_lot_kinds(
        conn,
        rent_raw,
        set(selected["contract_month"]),
    )

    missing = selected.loc[
        ~selected["natural_key"].isin(kinds),
        "natural_key",
    ]

    if not missing.empty:
        raise ValueError(
            f"원본 스냅샷에서 지번구분을 찾지 못한 계약 "
            f"{len(missing)}건(예: {missing.head(3).tolist()}). "
            "rent_contract와 원본 스냅샷을 확인한다"
        )

    return contracts.assign(
        lot_kind=contracts["natural_key"].map(lambda key: kinds.get(str(key))).where(supported)
    )


def load_rates(conn: psycopg.Connection) -> dict[tuple[date, str], float]:
    """R-ONE 서울 전월세전환율(%). 키는 (달 첫날, 규모 구간 le30·30to60·gt60)."""
    return {(month, band): rate for month, band, rate in conn.execute(_RATES).fetchall()}


def _jibun(value: object) -> str:
    """지번 값을 정규화 함수에 넘길 문자열로 변환한다."""
    return "" if value is None or bool(pd.isna(value)) else str(value).strip()


def building_key(
    beop_cd10: str,
    jibun_main: object,
    jibun_sub: object,
    housing_type: str,
    lot_kind: object,
) -> str | None:
    """S6a와 동일한 PNU 기반 건물 키를 생성한다."""
    if housing_type not in TYPE_CODES:
        return None

    try:
        jibun = normalize_jibun(
            _jibun(jibun_main),
            _jibun(jibun_sub),
            san=parse_lot_kind(_jibun(lot_kind)),
        )
    except JibunError:
        return None

    return canonical_building_key(
        beop_cd10,
        jibun,
        housing_type,
    )


def area_band(area: np.ndarray) -> np.ndarray:
    """rent_contract.area_band 생성 열과 같은 경계(≤33㎡, 33~60㎡, >60㎡)."""
    return np.select([area <= 33, area <= 60], ["le33", "33to60"], "gt60")


def rate_band(area: np.ndarray) -> np.ndarray:
    """R-ONE 전환율 규모 구간(≤30㎡, 30~60㎡, >60㎡). 면적 구간과 경계가 다르다."""
    return np.select([area <= 30, area <= 60], ["le30", "30to60"], "gt60")


def month_idx(d: date) -> int:
    return d.year * 12 + d.month - 1


def month_label(idx: int) -> str:
    return f"{idx // 12}-{idx % 12 + 1:02d}"


def _rate_table(rates: Rates) -> pd.DataFrame:
    if not rates:
        raise ValueError("전환율(conversion_rate)이 비었다. R-ONE 전환율을 먼저 적재한다")
    table = pd.DataFrame(
        [(month_idx(m), band, float(v)) for (m, band), v in rates.items()],
        columns=["month_idx", "rate_band", "rate_pct"],
    ).astype({"month_idx": "int64"})
    return table.assign(rate_month_idx=table["month_idx"]).sort_values("month_idx")


def _attach_rates(frame: pd.DataFrame, rates: Rates) -> pd.DataFrame:
    """계약월 이전의 마지막 전환율을 붙인다(S1b: 수집이 실패하면 마지막 값). 마지막 값은
    MAX_RATE_CARRY_MONTHS개월 전까지만 쓰고, 없거나 더 오래됐으면 rate_pct를 비운다.
    쓰는 창(학습~시험 끝)의 빈 값은 require_rates가 실패시킨다. 창 밖의 옛 계약까지 막지 않게
    여기서는 실패하지 않는다. 쓴 전환율의 달은 rate_month_idx 열에 남긴다(보고서용)."""
    merged = pd.merge_asof(
        frame,
        _rate_table(rates),
        on="month_idx",
        by="rate_band",
        tolerance=MAX_RATE_CARRY_MONTHS,
    )
    return merged.astype({"rate_month_idx": "float64"})


def require_rates(frame: pd.DataFrame) -> None:
    """쓰려는 행에 전환율이 모두 붙었는지 확인한다. 빈 값이 있으면 실패한다."""
    missing = frame["rate_pct"].isna()
    if bool(missing.any()):
        months = sorted(frame.loc[missing, "contract_date"].dt.strftime("%Y-%m").unique())
        raise ValueError(
            f"전환율이 없거나 {MAX_RATE_CARRY_MONTHS}개월보다 오래된 달의 계약이 있다:"
            f" {months[:5]}. conversion_rate를 확인한다"
        )


def rates_as_of(rates: Rates, end: date) -> dict[str, tuple[int, float]]:
    """규모 구간 → (end가 속한 달까지의 마지막 전환율의 달, 값). conversion_rate 표에서 고른다.

    어느 구간이든 그 값이 MAX_RATE_CARRY_MONTHS개월보다 오래됐으면 실패한다.
    """
    table = _rate_table(rates)
    known = table.loc[table["month_idx"] <= month_idx(end)]
    last = known.groupby("rate_band").tail(1)
    out = {
        str(band): (int(m), float(v))
        for band, m, v in zip(last["rate_band"], last["month_idx"], last["rate_pct"], strict=True)
    }
    oldest = month_idx(end) - MAX_RATE_CARRY_MONTHS
    stale = {b: month_label(m) for b, (m, _) in out.items() if m < oldest}
    absent = sorted(set(RATE_BANDS) - set(out))
    if absent:
        raise ValueError(f"전환율 표에 규모 구간이 없다: {absent}. conversion_rate를 확인한다")
    if stale:
        raise ValueError(
            f"{month_label(month_idx(end))} 기준 전환율이 없거나 {MAX_RATE_CARRY_MONTHS}개월보다"
            f" 오래됐다: {stale}. conversion_rate를 확인한다"
        )
    return out


def build_frame(
    contracts: pd.DataFrame,
    rates: Rates,
    buildings: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """월세 계약에 특징과 환산월세(월세 + 보증금 × 전환율 ÷ 12)를 붙인다. 계약일 순으로 정렬한다.

    buildings: S6a 건물 표(인덱스 = building_key). station_walk_min은 특징이 되고, build_year는
    계약의 건축연도가 비었을 때만 채운다. 입력은 바꾸지 않는다. 건물 표와 맞았는지는
    building_matched 열에 남기고(building_match로 센다), 건물 키가 있는 계약 중 맞은 비율이
    MIN_BUILDING_MATCH보다 낮으면 키 형식이 어긋난 것으로 보고 실패한다.
    """
    if contracts.empty:
        raise ValueError("월세 계약이 없다")
    numeric = ("floor", "build_year", "area_m2", DEPOSIT, TARGET)
    c = contracts.loc[:, list(CONTRACT_COLUMNS)].astype(dict.fromkeys(numeric, "float64"))
    if (c[TARGET] <= 0).any():
        raise ValueError("월세 계약(월세 > 0)만 받는다. 전세 행이 섞였다")
    when = pd.to_datetime(c["contract_date"])
    keys = zip(
        c["beop_cd10"],
        c["jibun_main"],
        c["jibun_sub"],
        c["housing_type"],
        contracts["lot_kind"],
        strict=True,
    )
    frame = c.assign(
        contract_date=when,
        gu=c["beop_cd10"].str[:5],
        adm_code=np.nan,
        beop_code=c["beop_cd10"].astype("int64"),
        month_idx=(when.dt.year * 12 + when.dt.month - 1).astype("int64"),  # month_idx()와 같다
        area_band=area_band(c["area_m2"].to_numpy()),
        rate_band=rate_band(c["area_m2"].to_numpy()),
        building_key=[building_key(*k) for k in keys],
    ).sort_values("contract_date", kind="stable", ignore_index=True)
    frame = _attach_rates(frame, rates)
    frame = frame.assign(conv_rent=frame[TARGET] + frame[DEPOSIT] * frame["rate_pct"] / 1200)
    if buildings is None:
        return frame.assign(station_walk_min=np.nan)
    if not buildings.index.is_unique:
        raise ValueError("건물 표의 building_key가 겹친다")
    matched = frame["building_key"].isin(list(buildings.index))
    keyed = int(frame["building_key"].notna().to_numpy(dtype=bool).sum())
    hits = int(matched.to_numpy(dtype=bool).sum())
    if keyed and hits / keyed < MIN_BUILDING_MATCH:
        raise ValueError(
            f"건물 키가 있는 계약 {keyed}건 중 S6a 건물 표와 매칭된 것이 {hits}건이다."
            " 건물 키 형식(산 여부·PNU)을 맞춘다"
        )
    extra = frame[["building_key"]].join(
        buildings.reindex(columns=list(BUILDING_FEATURES)), on="building_key"
    )
    return frame.assign(
        station_walk_min=extra["station_walk_min"].astype("float64"),
        build_year=frame["build_year"].fillna(extra["build_year"]),
        building_matched=matched,
    )


def building_match(frame: pd.DataFrame) -> dict[str, float | int] | None:
    """건물 키가 있는 계약 중 S6a 건물 표와 맞은 수·비율. 건물 표 없이 만든 프레임이면 None."""
    if "building_matched" not in frame:
        return None
    keyed = frame["building_key"].notna().to_numpy(dtype=bool)
    hit_rows = frame["building_matched"].to_numpy(dtype=bool) & keyed
    rows, hit = int(keyed.sum()), int(hit_rows.sum())
    return {"rows": rows, "matched": hit, "rate": hit / rows if rows else 0.0}


@dataclass(frozen=True)
class Periods:
    train_end: date
    test_start: date
    test_end: date


def split_periods(
    as_of: date, test_months: int = TEST_MONTHS, exclude_recent_months: int = EXCLUDE_RECENT_MONTHS
) -> Periods:
    """as_of(원본 수집일)가 속한 달과 그 전달은 신고가 덜 들어와 버리고(S1b와 같은 규칙),
    그 앞의 완전한 test_months개월을 시험, 그보다 앞을 학습으로 쓴다. 무작위 분할은 쓰지 않는다."""
    test_start, test_end = stats_period(as_of, exclude_recent_months, test_months)
    return Periods(test_start - timedelta(days=1), test_start, test_end)


def split(frame: pd.DataFrame, periods: Periods) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(학습, 시험). 시험 기간 뒤의 행(미완성 최근 달)은 어느 쪽에도 넣지 않는다."""
    when = frame["contract_date"]
    train = frame.loc[when <= pd.Timestamp(periods.train_end)]
    test = frame.loc[
        (when >= pd.Timestamp(periods.test_start)) & (when <= pd.Timestamp(periods.test_end))
    ]
    if train.empty or test.empty:
        raise ValueError(
            f"학습 {len(train)}건·시험 {len(test)}건이다. 시험 기간 {periods.test_start}~"
            f"{periods.test_end}에 계약이 있어야 한다. --as-of(원본 수집일)를 확인한다"
        )
    return train, test


def model_matrix(frame: pd.DataFrame) -> pd.DataFrame:
    """HGB 입력 표. 범주는 값으로 인코딩되므로(sklearn) 프레임마다 범주 집합이 달라도 된다."""
    return frame.loc[:, list(FEATURES)].astype(dict.fromkeys(CATEGORICAL, "category"))
