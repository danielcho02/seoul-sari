"""예상 월세 모델(S7a): 기준선(환산월세 중앙값)과 HGB 회귀 모델을 시간 분할로 비교한다.

uv sync --group model
uv run python -m sari.model.rent_model train|evaluate|export --as-of <수집일> [--synthetic SEED]

- 평가: 수집일이 속한 달과 전달(미완성)은 버리고, 그 앞의 완전한 2개월을 시험에 쓴다.
- 결정(D5): 시험 MAE가 기준선보다 10% 이상 낮을 때만 모델, 아니면 기준선. 어느 쪽인지 결과에 남긴다.
- 내보내기: 고른 쪽을 완전한 달 전체로 다시 학습해 건물 × 면적 구간 × 기준 보증금 예측을
  `derived/rent-model/<수집일>/`에 쓴다. 적재 Lambda가 DB에 넣는다. API Lambda는 sklearn이 없다.
"""

import argparse
import json
import logging
import os
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
import sklearn
from sklearn.ensemble import HistGradientBoostingRegressor

from sari.data.adm_dong import REPO_ROOT
from sari.data.rent import EXCLUDE_RECENT_MONTHS, MIN_SAMPLE, WINDOW_MONTHS, stats_period
from sari.data.snapshot import write_snapshot
from sari.model.dataset import (
    DEPOSIT,
    FEATURES,
    TARGET,
    Periods,
    build_frame,
    load_contracts,
    load_rates,
    model_matrix,
    rate_band,
    split,
    split_periods,
)
from sari.model.synthetic import make_synthetic

logger = logging.getLogger(__name__)

SOURCE = "rent-model"
MODEL, BASELINE = "model", "baseline"
MIN_GAIN = 0.10  # 시험 MAE가 기준선보다 이만큼 이상 낮아야 모델을 쓴다(plan S7a)
DEPOSIT_STEPS = (500, 1000, 2000, 3000, 5000)  # 내보내는 기준 보증금(만원)
EXPORT_COLUMNS = (
    "building_key", "beop_cd10", "housing_type", "area_band", DEPOSIT, "rent_pred_man", "source",
)  # fmt: skip
# 기준선 대체 순서: 법정동 → 구 → 서울(유형·구간). 서울 값은 표본이 모자라도 쓴다(S1b와 같은 규칙).
_CONV = "_baseline_conv"
_LEVELS = (
    ("beop_cd10", "housing_type", "area_band"),
    ("gu", "housing_type", "area_band"),
    ("housing_type", "area_band"),
)


@dataclass(frozen=True)
class ModelConfig:
    """학습 설정. 시험 기간을 보고 고치지 않는다(시험 기간에 맞춘 조정은 누설이다)."""

    seed: int = 42
    max_iter: int = 300
    learning_rate: float = 0.05
    max_leaf_nodes: int = 31
    min_samples_leaf: int = 20
    l2_regularization: float = 1.0
    baseline_min_n: int = MIN_SAMPLE


DEFAULT_CONFIG = ModelConfig()


def fit_model(
    train: pd.DataFrame, config: ModelConfig = DEFAULT_CONFIG
) -> HistGradientBoostingRegressor:
    model = HistGradientBoostingRegressor(
        monotonic_cst={DEPOSIT: -1},  # 보증금을 올리면 예측 월세가 오르지 않는다
        categorical_features="from_dtype",
        max_iter=config.max_iter,
        learning_rate=config.learning_rate,
        max_leaf_nodes=config.max_leaf_nodes,
        min_samples_leaf=config.min_samples_leaf,
        l2_regularization=config.l2_regularization,
        random_state=config.seed,
    ).set_params(early_stopping=False)  # 조기 종료는 무작위 검증 분할이라 끈다
    # 월세는 오른쪽 꼬리가 길어 log1p로 배운다. 증가 변환이라 보증금 단조 제약이 그대로 남는다.
    return model.fit(model_matrix(train), np.log1p(train[TARGET]))


def predict_model(model: HistGradientBoostingRegressor, frame: pd.DataFrame) -> np.ndarray:
    return np.clip(np.expm1(model.predict(model_matrix(frame))), 0, None)


@dataclass(frozen=True)
class Baseline:
    """법정동 × 유형 × 면적 구간 환산월세 중앙값 − 보증금 × 전환율 ÷ 12(plan S7a 기준선, D5).

    표본이 min_n보다 적으면 구 → 서울 값으로, 서울에도 없는 유형·구간이면 전체 중앙값으로 대체한다.
    전환율은 학습 마지막 달에 알던 값이다(예측할 달의 전환율은 미래 정보다).
    """

    tables: tuple[pd.DataFrame, ...]
    overall: float
    rates: dict[str, float]

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        conv = pd.Series(np.nan, index=frame.index)
        for keys, table in zip(_LEVELS, self.tables, strict=True):
            conv = conv.fillna(frame.join(table, on=list(keys))[_CONV])
        rate = frame["rate_band"].map(self.rates.get)
        if bool(rate.isna().any()):
            raise ValueError(f"학습에 없던 전환율 구간: {sorted(set(frame['rate_band']))}")
        pred = conv.fillna(self.overall) - frame[DEPOSIT] * rate / 1200
        return np.clip(pred.to_numpy(dtype="float64"), 0, None)


def fit_baseline(train: pd.DataFrame, min_n: int = MIN_SAMPLE) -> Baseline:
    tables = []
    for i, keys in enumerate(_LEVELS):
        grouped = train.groupby(list(keys))["conv_rent"]
        median = grouped.median().to_frame(_CONV)
        tables.append(median if i == len(_LEVELS) - 1 else median.loc[grouped.size() >= min_n])
    last = train.sort_values("month_idx", kind="stable").groupby("rate_band")["rate_pct"].last()
    rates = {str(band): float(rate) for band, rate in last.to_dict().items()}
    overall = float(np.median(train["conv_rent"].to_numpy(dtype="float64")))
    return Baseline(tuple(tables), overall, rates)


def metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    """MAE(만원)와 MAPE(비율). 월세 계약만 쓰므로 y_true > 0이다."""
    err = np.abs(y_true - y_pred)
    return {"mae": float(err.mean()), "mape": float((err / y_true).mean())}


def decide(model_mae: float, baseline_mae: float, min_gain: float = MIN_GAIN) -> str:
    """시험 MAE가 기준선보다 min_gain 이상 낮을 때만 모델을 쓴다. 아니면 기준선(D5 기본 경로)."""
    return MODEL if model_mae <= (1 - min_gain) * baseline_mae else BASELINE


@dataclass(frozen=True)
class Evaluation:
    periods: Periods
    n_train: int
    n_test: int
    model: dict[str, float]
    baseline: dict[str, float]
    decision: str
    by_type: dict[str, dict[str, float]]  # 유형별 n·MAE(오류 분석용. 결정에는 전체 MAE만 쓴다)


def evaluate(frame: pd.DataFrame, as_of: date, config: ModelConfig = DEFAULT_CONFIG) -> Evaluation:
    """학습 기간으로 모델·기준선을 학습해 시험 기간 MAE·MAPE를 재고 결정 규칙을 적용한다."""
    periods = split_periods(as_of)
    train, test = split(frame, periods)
    y = test[TARGET].to_numpy(dtype="float64")
    by_model = predict_model(fit_model(train, config), test)
    by_baseline = fit_baseline(train, config.baseline_min_n).predict(test)
    scored = test.assign(model=np.abs(y - by_model), baseline=np.abs(y - by_baseline))
    by_type = {
        str(t): {"n": len(g), "model_mae": g["model"].mean(), "baseline_mae": g["baseline"].mean()}
        for t, g in scored.groupby("housing_type")
    }
    m, b = metrics(y, by_model), metrics(y, by_baseline)
    return Evaluation(periods, len(train), len(test), m, b, decide(m["mae"], b["mae"]), by_type)


def _grid(full: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """최근 12개월에 신규 계약이 있는 건물 × 면적 구간마다 대표값(중앙값)에 기준 보증금을 붙인다.

    단독다가구는 건물 키가 없어 빠진다(D2: 동 시세에만 쓴다). 계약월은 마지막 완전한 달로 둔다.
    """
    start, end = stats_period(as_of, EXCLUDE_RECENT_MONTHS, WINDOW_MONTHS)
    recent = full[(full["contract_date"] >= pd.Timestamp(start)) & full["building_key"].notna()]
    rep = (
        recent.groupby(["building_key", "area_band"])
        .agg(
            beop_cd10=("beop_cd10", "first"),
            gu=("gu", "first"),
            beop_code=("beop_code", "first"),
            housing_type=("housing_type", "first"),
            area_m2=("area_m2", "median"),
            floor=("floor", "median"),
            build_year=("build_year", "median"),
            station_walk_min=("station_walk_min", "first"),
        )
        .reset_index()
    )
    rep = rep.assign(
        rate_band=rate_band(rep["area_m2"].to_numpy()), month_idx=end.year * 12 + end.month - 1
    )
    return rep.merge(pd.DataFrame({DEPOSIT: DEPOSIT_STEPS}), how="cross")


def export(
    frame: pd.DataFrame, as_of: date, root: Path, config: ModelConfig = DEFAULT_CONFIG
) -> Path:
    """평가로 고른 쪽을 완전한 달 전체로 다시 학습해 `<root>/derived/rent-model/<as_of>/`에 쓴다."""
    result = evaluate(frame, as_of, config)
    full = frame.loc[frame["contract_date"] <= pd.Timestamp(result.periods.test_end)]
    grid = _grid(full, as_of)
    if result.decision == MODEL:
        rent = predict_model(fit_model(full, config), grid)
    else:
        rent = fit_baseline(full, config.baseline_min_n).predict(grid)
    out = grid.assign(rent_pred_man=np.round(rent, 1), source=result.decision)
    csv = out.loc[:, list(EXPORT_COLUMNS)].to_csv(index=False, lineterminator="\n")
    report = {
        **asdict(result),
        "config": asdict(config),
        "features": list(FEATURES),
        "deposit_steps": list(DEPOSIT_STEPS),
        "sklearn": sklearn.__version__,
    }
    return write_snapshot(
        root,
        SOURCE,
        as_of,
        {
            "predictions.csv": csv.encode(),
            "evaluation.json": json.dumps(
                report, ensure_ascii=False, indent=2, default=str
            ).encode(),
        },
        source_url="sari.model.rent_model (rent_contract, conversion_rate)",
        base_date=result.periods.test_end.isoformat(),
        row_count=len(out),
        area="derived",
    )


def _load(args: argparse.Namespace) -> pd.DataFrame:
    if args.synthetic is not None:
        data = make_synthetic(args.synthetic, as_of=args.as_of)
        return build_frame(data.contracts, data.rates, data.buildings)
    # shortcut: S6a 건물 표(역 도보시간)가 아직 없어 buildings 없이 읽는다. S6a 병합 뒤 붙인다.
    with psycopg.connect(os.environ.get("DATABASE_URL", "")) as conn:
        contracts, rates = load_contracts(conn), load_rates(conn)
    return build_frame(contracts, rates)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.model.rent_model")
    parser.add_argument("cmd", choices=("train", "evaluate", "export"))
    parser.add_argument("--as-of", type=date.fromisoformat, required=True, help="원본 수집일")
    parser.add_argument("--synthetic", type=int, metavar="SEED", help="DB 대신 합성 데이터")
    parser.add_argument("--seed", type=int, default=DEFAULT_CONFIG.seed)
    parser.add_argument("--root", type=Path, default=REPO_ROOT / "data")
    args = parser.parse_args(argv)
    config = replace(DEFAULT_CONFIG, seed=args.seed)
    frame = _load(args)
    if args.cmd == "train":
        periods = split_periods(args.as_of)
        train, _ = split(frame, periods)
        model = fit_model(train, config)
        fit = metrics(train[TARGET].to_numpy(dtype="float64"), predict_model(model, train))
        summary = {"train_end": periods.train_end, "n_train": len(train), "train_fit": fit}
        logger.info("trained: %s", json.dumps(summary, default=str))
    elif args.cmd == "evaluate":
        result = asdict(evaluate(frame, args.as_of, config))
        logger.info("evaluation: %s", json.dumps(result, ensure_ascii=False, default=str))
    else:
        logger.info("exported: %s", export(frame, args.as_of, args.root, config))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
