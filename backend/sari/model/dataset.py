"""예상 월세 모델(S7a) 학습 데이터: rent_contract 월세 계약 → 특징 표, 계약일 기준 시간 분할.

특징은 plan S7a를 따른다: 구·법정동, 유형, 전용면적, 건축연도, 층, 보증금, 계약월,
가까운 역까지 도보시간(S6a가 건물 키로 넘긴다. 없으면 빈 값). 목표는 월세(만원)다.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd
import psycopg

from sari.data.rent import EXCLUDE_RECENT_MONTHS, stats_period
from sari.data.rent_clean import DETACHED

TEST_MONTHS = 2  # 제외하는 최근 2개월 바로 앞의 완전한 2개월이 시험 기간이다(plan S7a)
CONTRACT_COLUMNS = (
    "beop_cd10", "housing_type", "jibun_main", "jibun_sub", "floor", "build_year",
    "area_m2", "deposit_man", "rent_man", "contract_date",
)  # fmt: skip
TARGET = "rent_man"
DEPOSIT = "deposit_man"
CATEGORICAL = ("gu", "housing_type")
# 법정동(서울 약 470개)은 HGB 범주 상한 255를 넘어 코드 숫자(beop_code)로 넣는다.
NUMERIC = ("beop_code", "area_m2", "build_year", "floor", DEPOSIT, "month_idx", "station_walk_min")
FEATURES = CATEGORICAL + NUMERIC
BUILDING_FEATURES = ("station_walk_min", "build_year")  # S6a가 건물 키별로 넘기는 값

_CONTRACTS = (
    "SELECT beop_cd10, housing_type, jibun_main, jibun_sub, floor, build_year, area_m2::float8,"
    " deposit_man, rent_man, contract_date FROM rent_contract"
    " WHERE rent_kind = 'wolse' AND new_renewal = '신규'"
    " ORDER BY contract_date, natural_key"
)
_RATES = "SELECT month, size_band, rate_pct::float8 FROM conversion_rate WHERE region = '서울'"


def load_contracts(conn: psycopg.Connection) -> pd.DataFrame:
    """신규 월세 계약만 읽는다. 전세·갱신·신규갱신 빈 값은 뺀다(데이터 규칙 4)."""
    return pd.DataFrame(conn.execute(_CONTRACTS).fetchall(), columns=list(CONTRACT_COLUMNS))


def load_rates(conn: psycopg.Connection) -> dict[tuple[date, str], float]:
    """R-ONE 서울 전월세전환율(%). 키는 (달 첫날, 규모 구간 le30·30to60·gt60)."""
    return {(month, band): rate for month, band, rate in conn.execute(_RATES).fetchall()}


def _jibun(value: object) -> str:
    """본번·부번을 4자리로 맞춘다("123"·"0123" → "0123"). 빈 값(None·NaN)은 ""."""
    text = "" if value is None or bool(pd.isna(value)) else str(value).strip()
    return f"{int(text):04d}" if text.isdigit() else text


def building_key(
    beop_cd10: str, jibun_main: object, jibun_sub: object, housing_type: str
) -> str | None:
    """건물 키 = 법정동코드-본번-부번-유형(D1·D2, 지번 0채움). 단독다가구·지번 없는 행은 None."""
    # shortcut: rent_contract에 산 여부(LOTNO_SE)가 없어 키에서 뺐다. S6a 키가 정해지면 바꾼다.
    main = _jibun(jibun_main)
    if housing_type == DETACHED or not main:
        return None
    return f"{beop_cd10}-{main}-{_jibun(jibun_sub) or '0000'}-{housing_type}"


def area_band(area: np.ndarray) -> np.ndarray:
    """rent_contract.area_band 생성 열과 같은 경계(≤33㎡, 33~60㎡, >60㎡)."""
    return np.select([area <= 33, area <= 60], ["le33", "33to60"], "gt60")


def rate_band(area: np.ndarray) -> np.ndarray:
    """R-ONE 전환율 규모 구간(≤30㎡, 30~60㎡, >60㎡). 면적 구간과 경계가 다르다."""
    return np.select([area <= 30, area <= 60], ["le30", "30to60"], "gt60")


def _attach_rates(frame: pd.DataFrame, rates: Mapping[tuple[date, str], float]) -> pd.DataFrame:
    """계약월 이전의 마지막 전환율을 붙인다(S1b: 수집이 실패하면 마지막 값). 없으면 실패한다."""
    if not rates:
        raise ValueError("전환율(conversion_rate)이 비었다. R-ONE 전환율을 먼저 적재한다")
    table = pd.DataFrame(
        [(m.year * 12 + m.month - 1, band, float(v)) for (m, band), v in rates.items()],
        columns=["month_idx", "rate_band", "rate_pct"],
    ).astype({"month_idx": "int64"})
    merged = pd.merge_asof(frame, table.sort_values("month_idx"), on="month_idx", by="rate_band")
    missing = merged["rate_pct"].isna()
    if bool(missing.any()):
        months = sorted(merged.loc[missing, "contract_date"].dt.strftime("%Y-%m").unique())
        raise ValueError(
            f"전환율이 없는 달의 계약이 있다: {months[:5]}. conversion_rate를 확인한다"
        )
    return merged


def build_frame(
    contracts: pd.DataFrame,
    rates: Mapping[tuple[date, str], float],
    buildings: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """월세 계약에 특징과 환산월세(월세 + 보증금 × 전환율 ÷ 12)를 붙인다. 계약일 순으로 정렬한다.

    buildings: S6a 건물 표(인덱스 = building_key). station_walk_min은 특징이 되고, build_year는
    계약의 건축연도가 비었을 때만 채운다. 입력은 바꾸지 않는다.
    """
    if contracts.empty:
        raise ValueError("월세 계약이 없다")
    numeric = ("floor", "build_year", "area_m2", DEPOSIT, TARGET)
    c = contracts.loc[:, list(CONTRACT_COLUMNS)].astype(dict.fromkeys(numeric, "float64"))
    if (c[TARGET] <= 0).any():
        raise ValueError("월세 계약(월세 > 0)만 받는다. 전세 행이 섞였다")
    when = pd.to_datetime(c["contract_date"])
    keys = zip(c["beop_cd10"], c["jibun_main"], c["jibun_sub"], c["housing_type"], strict=True)
    frame = c.assign(
        contract_date=when,
        gu=c["beop_cd10"].str[:5],
        beop_code=c["beop_cd10"].astype("int64"),
        month_idx=(when.dt.year * 12 + when.dt.month - 1).astype("int64"),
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
    extra = frame[["building_key"]].join(
        buildings.reindex(columns=list(BUILDING_FEATURES)), on="building_key"
    )
    return frame.assign(
        station_walk_min=extra["station_walk_min"].astype("float64"),
        build_year=frame["build_year"].fillna(extra["build_year"]),
    )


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
