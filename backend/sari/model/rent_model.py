"""예상 월세 모델(S7a): 기준선(환산월세 중앙값)과 HGB 회귀 모델을 시간 분할로 비교한다.

uv sync --group model
uv run python -m sari.model.rent_model train|evaluate|export --as-of <수집일> [--synthetic SEED]

- 평가: 수집일이 속한 달과 전달(미완성)은 버리고, 그 앞의 완전한 2개월을 시험에 쓴다.
- 결정(D5): 시험 MAE가 기준선보다 10% 이상 낮을 때만 모델, 아니면 기준선. 어느 쪽인지 결과에 남긴다.
- 내보내기: 고른 쪽을 완전한 달 전체로 다시 학습해 건물 × 면적 구간 × 기준 보증금 예측을
  `derived/rent-model/<수집일>/`에 쓴다. DB 적재기는 후속이다. API Lambda는 sklearn이 없다.
"""

import argparse
import hashlib
import json
import logging
import os
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
import sklearn
from sklearn.ensemble import HistGradientBoostingRegressor

from sari.data.adm_dong import REPO_ROOT
from sari.data.rent import EXCLUDE_RECENT_MONTHS, MIN_SAMPLE, WINDOW_MONTHS, stats_period
from sari.data.snapshot import MANIFEST, write_snapshot
from sari.model.dataset import (
    CONTRACT_COLUMNS,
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
MIN_TEST_ROWS = 100  # 결정에 쓰는 시험 건수 하한. 몇 건으로 결정이 뒤집히지 않게 한다
MIN_SLICE_N = 30  # 유형별로 모델이 기준선보다 나쁜지 볼 표본 하한(S1b 대체 기준과 같다)
MAX_DATA_LAG = timedelta(days=31)  # 마지막 계약일이 as_of보다 이보다 이르면 오래된 DB다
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


def _month_idx(d: date) -> int:
    return d.year * 12 + d.month - 1


def fit_baseline(train: pd.DataFrame, end: date, min_n: int = MIN_SAMPLE) -> Baseline:
    """end(학습 끝)가 속한 달까지 WINDOW_MONTHS개월(12개월 롤링 중앙값, 데이터 규칙 4)만 쓴다.

    창은 데이터의 마지막 달이 아니라 end에 맞춘다. 마지막 달이 비어도 창이 밀리지 않는다.
    """
    train = train.loc[train["month_idx"] > _month_idx(end) - WINDOW_MONTHS]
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
    if not baseline_mae > 0:  # NaN도 걸린다
        raise ValueError(f"기준선 MAE가 양수가 아니다({baseline_mae}). 시험 데이터를 확인한다")
    if not np.isfinite(model_mae):  # NaN <= x는 False라 말없이 기준선이 골라지지 않게 한다
        raise ValueError(f"모델 MAE가 유한값이 아니다({model_mae}). 모델 예측을 확인한다")
    return MODEL if model_mae <= (1 - min_gain) * baseline_mae else BASELINE


def _require_every_month(frame: pd.DataFrame, end: date) -> None:
    """첫 계약월부터 end가 속한 달까지 계약이 0건인 달이 있으면 실패한다.

    적재되지 않은 달이 학습·기준선 창·결정에 말없이 섞이지 않게 한다.
    """
    have = set(frame["month_idx"].tolist())
    missing = [i for i in range(min(have), _month_idx(end) + 1) if i not in have]
    if missing:
        months = ", ".join(f"{i // 12}-{i % 12 + 1:02d}" for i in missing)
        raise ValueError(f"계약이 0건인 달: {months}. rent_contract 적재를 확인한다")


def building_slices_that_regress(
    by_type: dict[str, dict[str, float]], min_n: int = MIN_SLICE_N
) -> list[str]:
    """표본이 min_n 이상인데 모델 MAE가 기준선보다 큰 유형. 하나라도 있으면 기준선을 쓴다."""
    return sorted(
        t for t, s in by_type.items() if s["n"] >= min_n and s["model_mae"] > s["baseline_mae"]
    )


@dataclass(frozen=True)
class Evaluation:
    periods: Periods
    n_train: int
    n_test: int
    n_gate: int  # 결정에 쓴 시험 건수: 건물 키가 있는 행(내보내는 모집단, 단독다가구 제외)
    model: dict[str, float]
    baseline: dict[str, float]
    decision: str
    by_type: dict[str, dict[str, float]]  # 결정 모집단의 유형별 n·MAE
    regressed: list[str]  # 모델이 기준선보다 나쁜 유형(있으면 결정은 기준선)


def evaluate(frame: pd.DataFrame, as_of: date, config: ModelConfig = DEFAULT_CONFIG) -> Evaluation:
    """학습 기간으로 모델·기준선을 학습해 시험 기간 MAE·MAPE를 재고 결정 규칙을 적용한다.

    결정은 내보내는 모집단(건물 키가 있는 시험 행)으로 잰다. 데이터가 as_of보다 한참 앞에서
    끝나거나, 첫 달~시험 끝 사이에 계약이 0건인 달이 있거나, 시험 건수가 MIN_TEST_ROWS보다
    적으면 결정하지 않고 실패한다. export도 이 함수를 거치므로 같은 검사를 받는다.
    """
    latest = str(frame["contract_date"].to_numpy().max())[:10]
    if latest < (as_of - MAX_DATA_LAG).isoformat():
        raise ValueError(f"마지막 계약일 {latest}이 --as-of {as_of}보다 한 달 넘게 이르다")
    periods = split_periods(as_of)
    _require_every_month(frame, periods.test_end)
    train, test = split(frame, periods)
    gate = test.loc[test["building_key"].notna()]
    if len(gate) < MIN_TEST_ROWS:
        raise ValueError(f"결정에 쓸 시험 건수 {len(gate)}가 {MIN_TEST_ROWS}보다 적다")
    y = gate[TARGET].to_numpy(dtype="float64")
    by_model = predict_model(fit_model(train, config), gate)
    by_baseline = fit_baseline(train, periods.train_end, config.baseline_min_n).predict(gate)
    scored = gate.assign(model=np.abs(y - by_model), baseline=np.abs(y - by_baseline))
    by_type = {
        str(t): {"n": len(g), "model_mae": g["model"].mean(), "baseline_mae": g["baseline"].mean()}
        for t, g in scored.groupby("housing_type")
    }
    m, b = metrics(y, by_model), metrics(y, by_baseline)
    regressed = building_slices_that_regress(by_type)
    decision = BASELINE if regressed else decide(m["mae"], b["mae"])
    return Evaluation(periods, len(train), len(test), len(gate), m, b, decision, by_type, regressed)


def _fingerprint(full: pd.DataFrame) -> dict[str, object]:
    """다시 학습에 쓴 입력의 지문. rent_contract는 바뀌므로 같은 입력이었는지 나중에 확인한다."""
    cols = [*CONTRACT_COLUMNS, "rate_pct", "station_walk_min"]
    data = full.loc[:, cols].to_csv(index=False, lineterminator="\n").encode()
    return {
        "rows": len(full),
        "first_contract": str(full["contract_date"].to_numpy().min())[:10],
        "last_contract": str(full["contract_date"].to_numpy().max())[:10],
        "sha256": hashlib.sha256(data).hexdigest(),
    }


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
    rep = rep.assign(rate_band=rate_band(rep["area_m2"].to_numpy()), month_idx=_month_idx(end))
    return rep.merge(pd.DataFrame({DEPOSIT: DEPOSIT_STEPS}), how="cross")


def export(
    frame: pd.DataFrame,
    as_of: date,
    root: Path,
    config: ModelConfig = DEFAULT_CONFIG,
    *,
    force: bool = False,
) -> Path:
    """평가로 고른 쪽을 완전한 달 전체로 다시 학습해 `<root>/derived/rent-model/<as_of>/`에 쓴다.

    같은 폴더에 내용이 다른 스냅샷이 있으면 force 없이는 덮어쓰지 않는다(적재기가 읽었을 수 있다).
    """
    result = evaluate(frame, as_of, config)
    full = frame.loc[frame["contract_date"] <= pd.Timestamp(result.periods.test_end)]
    grid = _grid(full, as_of)
    if result.decision == MODEL:
        rent = predict_model(fit_model(full, config), grid)
    else:
        rent = fit_baseline(full, result.periods.test_end, config.baseline_min_n).predict(grid)
    out = grid.assign(rent_pred_man=np.round(rent, 1), source=result.decision)
    csv = out.loc[:, list(EXPORT_COLUMNS)].to_csv(index=False, lineterminator="\n")
    report = {
        **asdict(result),
        "config": asdict(config),
        "features": list(FEATURES),
        "deposit_steps": list(DEPOSIT_STEPS),
        "input": _fingerprint(full),
        "versions": {
            "sklearn": sklearn.__version__,
            "numpy": np.__version__,
            "pandas": pd.__version__,
        },
    }
    files = {
        "predictions.csv": csv.encode(),
        "evaluation.json": json.dumps(report, ensure_ascii=False, indent=2, default=str).encode(),
    }
    folder = root / "derived" / SOURCE / as_of.isoformat()
    if (folder / MANIFEST).exists():
        old = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))["files"]
        if old == {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}:
            return folder
        if not force:
            raise FileExistsError(f"{folder}에 다른 예측이 있다. 바꾸려면 --force")
    return write_snapshot(
        root,
        SOURCE,
        as_of,
        files,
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
    url = os.environ.get("DATABASE_URL")
    if not url:  # 빈 값이면 libpq 기본값(PGHOST 등)으로 엉뚱한 DB에 붙을 수 있다
        raise RuntimeError("DATABASE_URL이 없다. 학습할 DB를 지정하거나 --synthetic을 쓴다")
    with psycopg.connect(url) as conn:
        contracts, rates = load_contracts(conn), load_rates(conn)
    return build_frame(contracts, rates)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.model.rent_model")
    parser.add_argument("cmd", choices=("train", "evaluate", "export"))
    parser.add_argument("--as-of", type=date.fromisoformat, required=True, help="원본 수집일")
    parser.add_argument("--synthetic", type=int, metavar="SEED", help="DB 대신 합성 데이터")
    parser.add_argument("--seed", type=int, default=DEFAULT_CONFIG.seed)
    parser.add_argument("--root", type=Path, default=REPO_ROOT / "data")
    parser.add_argument("--force", action="store_true", help="다른 내보내기를 덮어쓴다")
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
        folder = export(frame, args.as_of, args.root, config, force=args.force)
        logger.info("exported: %s", folder)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
