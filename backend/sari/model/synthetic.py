"""S7a 테스트·데모용 합성 월세 계약(seed 고정). rent_contract 월세 행과 같은 모양이다.

실데이터가 아니다. 여기서 나온 지표는 모델 카드에 "합성"으로만 적는다.
- 2025-09-30 계약분부터 공개 건수가 절반 수준이다(CLAUDE.md 데이터 규칙 4).
- structured=True: 법정동·면적·건축연도·층·역 도보·월별 추세가 월세를 바꾼다.
- structured=False: 구 × 유형 × 면적 구간 수준과 보증금 환산만 있다(기준선이 최적인 세계).
"""

import hashlib
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from sari.model.dataset import area_band, building_key, rate_band

DROP_DATE = date(2025, 9, 30)
DROP_KEEP = 0.5
SYNTHETIC_AS_OF = date(2026, 10, 19)
# 종로·중구·광진·동대문·마포·관악·강남구의 상대 수준
_GU_LEVEL = {"11110": 1.15, "11140": 1.1, "11215": 0.95, "11230": 0.9, "11440": 1.05,
             "11620": 0.85, "11680": 1.35}  # fmt: skip
_BEOPS_PER_GU = 4
_TYPES = ("연립다세대", "오피스텔", "아파트", "단독다가구")  # 단독다가구(지번 없음)는 마지막
_APT, _DETACHED = 2, 3
_TYPE_SHARE = (0.35, 0.3, 0.15, 0.2)
_TYPE_LEVEL = np.array([1.0, 1.1, 1.6, 0.9])
_TYPE_AREA = np.array([32.0, 26.0, 70.0, 30.0])  # 유형별 면적 중앙값(㎡)
_BUILDINGS = 8  # 법정동 × 유형(단독다가구 제외)마다
_BASE_RATES = {"le30": 6.0, "30to60": 5.4, "gt60": 4.7}  # 연 %. 달마다 0.02씩 내린다
_DEPOSITS = np.array([300, 500, 1000, 1000, 2000, 3000, 5000])  # 만원. 아파트는 3배
_NOISE = 0.12  # 로그 정규 잡음 σ


@dataclass(frozen=True)
class SyntheticData:
    contracts: pd.DataFrame  # rent_contract 월세 행 모양
    rates: dict[tuple[date, str], float]  # (달 첫날, 전환율 구간) → 연 %
    buildings: pd.DataFrame  # S6a 건물 표 흉내: building_key → station_walk_min, build_year


def _beops(rng: np.random.Generator, structured: bool) -> pd.DataFrame:
    rows = [(f"{gu}{101 + i:03d}00", level) for gu, level in _GU_LEVEL.items()
            for i in range(_BEOPS_PER_GU)]  # fmt: skip
    beops = pd.DataFrame(rows, columns=["beop_cd10", "gu_level"])
    spread = rng.lognormal(0, 0.15, len(beops)) if structured else 1.0
    return beops.assign(level=beops["gu_level"] * spread)


def _buildings(rng: np.random.Generator, n_beops: int) -> pd.DataFrame:
    """법정동 × 유형(단독다가구 제외) × _BUILDINGS개. 지번은 법정동 안에서 겹치지 않는다."""
    per_beop = _DETACHED * _BUILDINGS
    n = n_beops * per_beop
    j = np.tile(np.arange(per_beop), n_beops)
    type_i = j // _BUILDINGS
    return pd.DataFrame(
        {
            "beop_i": np.repeat(np.arange(n_beops), per_beop),
            "type_i": type_i,
            "jibun_main": [f"{10 + 13 * x:04d}" for x in j],
            "jibun_sub": [f"{x % 3:04d}" for x in j],
            "build_year": rng.integers(1985, 2025, n),
            "max_floor": np.where(type_i == _APT, rng.integers(5, 26, n), rng.integers(2, 8, n)),
            "walk": rng.uniform(1, 25, n),
            "effect": rng.lognormal(0, 0.05, n),
        }
    )


def _rates(as_of: date, months: int) -> dict[tuple[date, str], float]:
    periods = pd.period_range(end=pd.Period(as_of, "M"), periods=months, freq="M")
    return {
        (p.start_time.date(), band): round(base - 0.02 * k, 2)
        for k, p in enumerate(periods)
        for band, base in _BASE_RATES.items()
    }


def _dates(
    rng: np.random.Generator, as_of: date, months: int, per_month: int
) -> tuple[np.ndarray, np.ndarray]:
    """달마다 per_month건, DROP_DATE부터는 DROP_KEEP만 남긴다. (계약일, 첫 달부터 센 번호)."""
    days: list[date] = []
    month_k: list[int] = []
    periods = pd.period_range(end=pd.Period(as_of, "M"), periods=months, freq="M")
    for k, p in enumerate(periods):
        start = p.start_time.date()
        span = (min(p.end_time.date(), as_of) - start).days + 1
        days += [start + timedelta(days=int(o)) for o in rng.integers(0, span, per_month)]
        month_k += [k] * per_month
    dates, ks = np.array(days), np.array(month_k)
    keep = (dates < DROP_DATE) | (rng.random(len(dates)) < DROP_KEEP)
    return dates[keep], ks[keep]


def _true_conv(rng: np.random.Generator, x: dict[str, np.ndarray], structured: bool) -> np.ndarray:
    """보증금 0일 때의 월세(환산월세, 만원)."""
    noise = rng.lognormal(0, _NOISE, len(x["area"]))
    if not structured:
        band = np.select([x["area"] <= 33, x["area"] <= 60], [1.0, 1.5], 2.3)
        return 55 * x["gu_level"] * _TYPE_LEVEL[x["type_i"]] * band * noise
    floor = x["floor"]
    return (
        55
        * x["level"]
        * _TYPE_LEVEL[x["type_i"]]
        * (x["area"] / 30) ** 0.75
        * (0.85 + 0.35 * np.exp(-(2026 - x["build_year"]) / 12))
        * np.select([floor < 0, floor == 1], [0.8, 0.93], 1 + 0.004 * np.minimum(floor, 20))
        * (1.1 - 0.008 * x["walk"])
        * 1.003 ** x["month_k"]
        * x["effect"]
        * noise
    )


def _draw(
    rng: np.random.Generator, beops: pd.DataFrame, buildings: pd.DataFrame, month_k: np.ndarray
) -> dict[str, np.ndarray]:
    """계약마다 유형·법정동·건물과 숨은 값(진짜 층·건축연도·역 도보)을 뽑는다."""
    n = len(month_k)
    type_i = rng.choice(len(_TYPES), n, p=_TYPE_SHARE)
    beop_i = rng.integers(0, len(beops), n)
    detached = type_i == _DETACHED
    slot = (beop_i * _DETACHED + np.minimum(type_i, _DETACHED - 1)) * _BUILDINGS
    b = buildings.iloc[slot + rng.integers(0, _BUILDINGS, n)]
    floor = np.where(detached, rng.choice([-1, 1, 2, 3], n), rng.integers(1, b["max_floor"] + 1))
    basement = (type_i == 0) & (rng.random(n) < 0.05)
    return {
        "type_i": type_i,
        "beop_i": beop_i,
        "detached": detached,
        "building": b.index.to_numpy(),
        "level": beops["level"].to_numpy()[beop_i],
        "gu_level": beops["gu_level"].to_numpy()[beop_i],
        "area": np.clip(_TYPE_AREA[type_i] * rng.lognormal(0, 0.35, n), 12, 150).round(2),
        "floor": np.where(basement, -1, floor),
        "build_year": np.where(detached, rng.integers(1975, 2021, n), b["build_year"]),
        "walk": np.where(detached, rng.uniform(1, 25, n), b["walk"]),
        "effect": np.where(detached, 1.0, b["effect"]),
        "month_k": month_k,
    }


def _contracts(
    rng: np.random.Generator,
    seed: int,
    beops: pd.DataFrame,
    buildings: pd.DataFrame,
    rates: dict[tuple[date, str], float],
    dates: np.ndarray,
    x: dict[str, np.ndarray],
    structured: bool,
) -> pd.DataFrame:
    n = len(dates)
    area = x["area"]
    conv = _true_conv(rng, x, structured)
    rate = np.array(
        [rates[(d.replace(day=1), r)] for d, r in zip(dates, rate_band(area), strict=True)]
    )
    deposit = _DEPOSITS[rng.integers(0, len(_DEPOSITS), n)] * np.where(x["type_i"] == _APT, 3, 1)
    # 보증금 환산분이 환산월세의 60%를 넘지 않게 해 월세가 양수로 남게 한다.
    deposit = np.minimum(deposit, np.floor(0.6 * conv * 1200 / rate / 100) * 100)
    rent = np.maximum(np.round(conv - deposit * rate / 1200), 1)
    b = buildings.loc[x["building"]]
    detached = x["detached"]
    return pd.DataFrame(
        {
            "natural_key": [hashlib.sha256(f"{seed}-{i}".encode()).hexdigest() for i in range(n)],
            "contract_month": [d.strftime("%Y-%m") for d in dates],
            "beop_cd10": beops["beop_cd10"].to_numpy()[x["beop_i"]],
            "housing_type": np.array(_TYPES)[x["type_i"]],
            "jibun_main": np.where(detached, None, b["jibun_main"]),
            "jibun_sub": np.where(detached, None, b["jibun_sub"]),
            "lot_kind": [None if d else "1" for d in detached],
            # 정제(rent_clean)는 못 읽은 층·건축연도를 빈 값으로 둔다. 2~3%를 비운다.
            "floor": np.where(rng.random(n) < 0.02, np.nan, x["floor"]),
            "building_name": [
                None if d else f"합성{i}" for d, i in zip(detached, x["building"], strict=True)
            ],
            "build_year": np.where(rng.random(n) < 0.03, np.nan, x["build_year"]),
            "area_m2": x["area"],
            "area_band": area_band(area),
            "deposit_man": deposit.astype("int64"),
            "rent_man": rent.astype("int64"),
            "rent_kind": "wolse",
            "contract_date": dates,
            "new_renewal": "신규",
        }
    )


def _building_features(beops: pd.DataFrame, buildings: pd.DataFrame) -> pd.DataFrame:
    """역 도보시간은 좌표를 저장할 수 있는 아파트만 있다(D1). 건축연도는 모든 건물에 있다."""
    types = np.array(_TYPES)[buildings["type_i"]]
    beop = beops["beop_cd10"].to_numpy()[buildings["beop_i"]]
    parts = zip(beop, buildings["jibun_main"], buildings["jibun_sub"], types, strict=True)
    return pd.DataFrame(
        {
            "station_walk_min": np.where(types == "아파트", buildings["walk"], np.nan),
            "build_year": buildings["build_year"].to_numpy(),
        },
        index=pd.Index(
            [building_key(*p, "1") for p in parts],
            name="building_key",
        ),
    )


def make_synthetic(
    seed: int,
    *,
    as_of: date = SYNTHETIC_AS_OF,
    months: int = 24,
    per_month: int = 400,
    structured: bool = True,
) -> SyntheticData:
    """seed가 같으면 같은 데이터다. as_of까지 months개월, 달마다 per_month건(급감 전 기준)."""
    rng = np.random.default_rng(seed)
    beops = _beops(rng, structured)
    buildings = _buildings(rng, len(beops))
    rates = _rates(as_of, months)
    dates, month_k = _dates(rng, as_of, months, per_month)
    x = _draw(rng, beops, buildings, month_k)
    contracts = _contracts(rng, seed, beops, buildings, rates, dates, x, structured)
    return SyntheticData(contracts, rates, _building_features(beops, buildings))
