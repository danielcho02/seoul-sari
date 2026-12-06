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
import subprocess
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
    Rates,
    attach_lot_kinds,
    build_frame,
    building_match,
    load_contracts,
    load_rates,
    model_matrix,
    month_idx,
    month_label,
    rate_band,
    rates_as_of,
    require_rates,
    split,
    split_periods,
)
from sari.model.production import prepare_frame
from sari.model.synthetic import make_synthetic

logger = logging.getLogger(__name__)

SOURCE = "rent-model"
MODEL, BASELINE = "model", "baseline"
MIN_GAIN = 0.10  # 시험 MAE가 기준선보다 이만큼 이상 낮아야 모델을 쓴다(plan S7a)
DEPOSIT_STEPS = (500, 1000, 2000, 3000, 5000)  # 내보내는 기준 보증금(만원)
MIN_TEST_ROWS = 100  # 결정에 쓰는 시험 건수 하한. 몇 건으로 결정이 뒤집히지 않게 한다
MIN_SLICE_N = 30  # 유형별로 모델이 기준선보다 나쁜지 볼 표본 하한(S1b 대체 기준과 같다)
MAX_DATA_LAG = timedelta(days=31)  # 마지막 계약일이 as_of보다 이보다 이르면 오래된 DB다
# 학습은 학습 끝(내보내기는 시험 끝)까지 최근 이만큼만 쓴다. 오래된 시장을 끌고 오지 않는다.
MAX_TRAIN_MONTHS = 24
# extrapolated: 잘리기 전 예측이 0 이하라 0으로 잘린 행(높은 보증금 단계에서 생긴다).
# baseline_level: 기준선 값이 나온 수준(beop·gu·seoul·overall). 모델 예측이면 빈 값.
EXPORT_COLUMNS = (
    "building_key", "beop_cd10", "housing_type", "area_band", DEPOSIT, "rent_pred_man", "source",
    "extrapolated", "baseline_level",
)  # fmt: skip
# 기준선 대체 순서: 법정동 → 구 → 서울(유형·구간). 서울 값은 표본이 모자라도 쓴다(S1b와 같은 규칙).
_CONV = "_baseline_conv"
_LEVELS = (
    ("beop_cd10", "housing_type", "area_band"),
    ("gu", "housing_type", "area_band"),
    ("housing_type", "area_band"),
)
_LEVEL_NAMES = ("beop", "gu", "seoul")
OVERALL = "overall"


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
    matrix = model_matrix(train).dropna(axis=1, how="all")
    return model.fit(matrix, np.log1p(train[TARGET]))


def predict_model(
    model: HistGradientBoostingRegressor, frame: pd.DataFrame, *, clip: bool = True
) -> np.ndarray:
    matrix = model_matrix(frame).loc[:, list(model.feature_names_in_)]
    pred = np.expm1(model.predict(matrix))
    return np.clip(pred, 0, None) if clip else pred


@dataclass(frozen=True)
class Baseline:
    """법정동 × 유형 × 면적 구간 환산월세 중앙값 − 보증금 × 전환율 ÷ 12(plan S7a 기준선, D5).

    표본이 min_n보다 적으면 구 → 서울 값으로, 서울에도 없는 유형·구간이면 전체 중앙값으로 대체한다.
    전환율은 학습 마지막 달에 알던 conversion_rate 표의 값이다(예측할 달의 전환율은 미래 정보다).
    rate_months는 규모 구간마다 그 전환율의 달이다(보고서용).
    """

    tables: tuple[pd.DataFrame, ...]
    overall: float
    rates: dict[str, float]
    rate_months: dict[str, str]

    def _conv(self, frame: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
        """(환산월세 중앙값, 그 값이 나온 수준 이름)."""
        conv = pd.Series(np.nan, index=frame.index)
        level = pd.Series(OVERALL, index=frame.index, dtype=object)
        for keys, table, name in zip(_LEVELS, self.tables, _LEVEL_NAMES, strict=True):
            found = frame.join(table, on=list(keys))[_CONV]
            level = level.mask(conv.isna() & found.notna(), name)
            conv = conv.fillna(found)
        return conv.fillna(self.overall), level

    def predict(self, frame: pd.DataFrame, *, clip: bool = True) -> np.ndarray:
        conv, _ = self._conv(frame)
        rate = frame["rate_band"].map(self.rates.get)
        if bool(rate.isna().any()):
            raise ValueError(f"전환율 표에 없는 규모 구간: {sorted(set(frame['rate_band']))}")
        pred = (conv - frame[DEPOSIT] * rate / 1200).to_numpy(dtype="float64")
        return np.clip(pred, 0, None) if clip else pred

    def levels(self, frame: pd.DataFrame) -> np.ndarray:
        """행마다 기준선 값이 나온 수준(beop·gu·seoul·overall)."""
        return self._conv(frame)[1].to_numpy(dtype=object)


def fit_baseline(
    train: pd.DataFrame, end: date, min_n: int = MIN_SAMPLE, *, rates: Rates
) -> Baseline:
    """end(학습 끝)가 속한 달까지 WINDOW_MONTHS개월(12개월 롤링 중앙값, 데이터 규칙 4)만 쓴다.

    창은 데이터의 마지막 달이 아니라 end에 맞춘다. 마지막 달이 비어도 창이 밀리지 않는다.
    전환율은 학습 행이 아니라 rates(conversion_rate 표)에서 end가 속한 달까지의 마지막 값이다.
    """
    train = train.loc[train["month_idx"] > month_idx(end) - WINDOW_MONTHS]
    tables = []
    for i, keys in enumerate(_LEVELS):
        grouped = train.groupby(list(keys))["conv_rent"]
        median = grouped.median().to_frame(_CONV)
        tables.append(median if i == len(_LEVELS) - 1 else median.loc[grouped.size() >= min_n])
    known = rates_as_of(rates, end)
    overall = float(np.median(train["conv_rent"].to_numpy(dtype="float64")))
    return Baseline(
        tuple(tables),
        overall,
        {band: rate for band, (_, rate) in known.items()},
        {band: month_label(m) for band, (m, _) in known.items()},
    )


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
    missing = [i for i in range(min(have), month_idx(end) + 1) if i not in have]
    if missing:
        months = ", ".join(month_label(i) for i in missing)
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
    baseline_rate_months: dict[str, str]  # 평가 기준선이 쓴 전환율의 달(규모 구간별)


def _train_window(frame: pd.DataFrame, periods: Periods) -> pd.DataFrame:
    """학습 끝까지 최근 MAX_TRAIN_MONTHS개월과 그 뒤(시험·미완성 달, split이 나눈다)의 행."""
    return frame.loc[frame["month_idx"] > month_idx(periods.train_end) - MAX_TRAIN_MONTHS]


def _recent(frame: pd.DataFrame, end: date, months: int = MAX_TRAIN_MONTHS) -> pd.DataFrame:
    """end가 속한 달까지 최근 months개월의 행."""
    idx = frame["month_idx"]
    return frame.loc[(idx > month_idx(end) - months) & (idx <= month_idx(end))]


def evaluate(
    frame: pd.DataFrame,
    as_of: date,
    config: ModelConfig = DEFAULT_CONFIG,
    *,
    rates: Rates,
    verify_monotonic: bool = False,
) -> Evaluation:
    """학습 기간으로 모델·기준선을 학습해 시험 기간 MAE·MAPE를 재고 결정 규칙을 적용한다.

    학습은 학습 끝까지 최근 MAX_TRAIN_MONTHS개월만 쓴다. 결정은 내보내는 모집단(건물 키가 있는
    시험 행)으로 잰다. 데이터가 as_of보다 한참 앞에서 끝나거나, 학습 창 첫 달~시험 끝 사이에
    계약이 0건인 달이 있거나, 시험 건수가 MIN_TEST_ROWS보다 적으면 결정하지 않고 실패한다.
    export도 이 함수를 거치므로 같은 검사를 받는다. rates는 conversion_rate 표(기준선 전환율)다.
    """
    latest = str(frame["contract_date"].to_numpy().max())[:10]
    if latest < (as_of - MAX_DATA_LAG).isoformat():
        raise ValueError(f"마지막 계약일 {latest}이 --as-of {as_of}보다 한 달 넘게 이르다")
    periods = split_periods(as_of)
    window = _train_window(frame, periods)
    _require_every_month(window, periods.test_end)
    train, test = split(window, periods)
    require_rates(pd.concat([train, test]))
    gate = test.loc[test["building_key"].notna()]
    if len(gate) < MIN_TEST_ROWS:
        raise ValueError(f"결정에 쓸 시험 건수 {len(gate)}가 {MIN_TEST_ROWS}보다 적다")
    y = gate[TARGET].to_numpy(dtype="float64")
    model = fit_model(train, config)
    by_model = predict_model(model, gate)

    if verify_monotonic:
        sample = gate.sample(100, random_state=config.seed)
        steps = (0, 300, *DEPOSIT_STEPS, 10000, 30000)
        values = np.column_stack(
            [
                predict_model(
                    model,
                    sample.assign(deposit_man=d),
                )
                for d in steps
            ]
        )

        if not np.isfinite(values).all() or (np.diff(values, axis=1) > 0).any():
            raise ValueError("Real-data monotonicity check failed")
    baseline = fit_baseline(train, periods.train_end, config.baseline_min_n, rates=rates)
    by_baseline = baseline.predict(gate)
    scored = gate.assign(model=np.abs(y - by_model), baseline=np.abs(y - by_baseline))
    by_type = {
        str(t): {"n": len(g), "model_mae": g["model"].mean(), "baseline_mae": g["baseline"].mean()}
        for t, g in scored.groupby("housing_type")
    }
    m, b = metrics(y, by_model), metrics(y, by_baseline)
    regressed = building_slices_that_regress(by_type)
    decision = BASELINE if regressed else decide(m["mae"], b["mae"])
    return Evaluation(
        periods,
        len(train),
        len(test),
        len(gate),
        m,
        b,
        decision,
        by_type,
        regressed,
        baseline.rate_months,
    )


def _fingerprint(full: pd.DataFrame) -> dict[str, object]:
    """다시 학습에 쓴 입력의 지문. rent_contract는 바뀌므로 같은 입력이었는지 나중에 확인한다."""
    cols = [
        *CONTRACT_COLUMNS,
        "building_key",
        "adm_code",
        "rate_pct",
        "station_walk_min",
    ]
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
    if "export_eligible" in recent:
        recent = recent.loc[recent["export_eligible"]]

    rep = (
        recent.groupby(["building_key", "area_band"])
        .agg(
            beop_cd10=("beop_cd10", "first"),
            gu=("gu", "first"),
            adm_code=("adm_code", "first"),
            beop_code=("beop_code", "first"),
            housing_type=("housing_type", "first"),
            area_m2=("area_m2", "median"),
            floor=("floor", "median"),
            build_year=("build_year", "median"),
            station_walk_min=("station_walk_min", "first"),
        )
        .reset_index()
    )
    rep = rep.assign(rate_band=rate_band(rep["area_m2"].to_numpy()), month_idx=month_idx(end))
    return rep.merge(pd.DataFrame({DEPOSIT: DEPOSIT_STEPS}), how="cross")


def code_version() -> dict[str, object]:
    """보고서에 남길 코드 버전(git HEAD와 추적 파일 수정 여부). git이 없으면 None."""

    def git(*args: str) -> str:
        done = subprocess.run(  # noqa: S603 - 고정 인자
            ["git", *args],  # noqa: S607 - PATH의 git
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    try:
        sha = git("rev-parse", "HEAD")
        dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    except (OSError, subprocess.CalledProcessError):
        return {"git_sha": None, "dirty": None}
    return {"git_sha": sha, "dirty": dirty}


def _contract_rate_months(full: pd.DataFrame) -> dict[str, str]:
    months = full["rate_month_idx"].to_numpy(dtype="int64")
    return {"first": month_label(int(months.min())), "last": month_label(int(months.max()))}


def _without_code(evaluation_json: bytes) -> dict[str, object]:
    report = json.loads(evaluation_json)
    report.pop("code", None)
    return report


def _same_content(folder: Path, files: dict[str, bytes]) -> bool:
    """예측 파일과 보고서(코드 버전 제외)가 같은지. 이전 파일은 manifest sha256으로 확인한다."""
    old = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))["files"]
    if set(old) != set(files):
        return False
    stored = {name: (folder / name).read_bytes() for name in old}
    if any(hashlib.sha256(data).hexdigest() != old[n] for n, data in stored.items()):
        return False  # 폴더가 manifest와 어긋났다. 같은 내용으로 보지 않는다
    return stored["predictions.csv"] == files["predictions.csv"] and _without_code(
        stored["evaluation.json"]
    ) == _without_code(files["evaluation.json"])


def export(
    frame: pd.DataFrame,
    as_of: date,
    root: Path,
    config: ModelConfig = DEFAULT_CONFIG,
    *,
    rates: Rates,
    force: bool = False,
) -> Path:
    """평가로 고른 쪽을 시험 끝까지 최근 MAX_TRAIN_MONTHS개월로 다시 학습해
    `<root>/derived/rent-model/<as_of>/`에 쓴다.

    격자가 비었거나 예측에 NaN·inf가 있으면 아무것도 쓰지 않고 실패한다. 0으로 잘린 예측은
    extrapolated, 기준선 예측은 대체 수준(baseline_level)을 함께 쓴다.
    같은 폴더에 내용이 다른 스냅샷이 있으면 force 없이는 덮어쓰지 않는다(적재기가 읽었을 수 있다).
    """
    production = frame.attrs.get("production")

    result = evaluate(
        frame,
        as_of,
        config,
        rates=rates,
        verify_monotonic=production is not None,
    )

    if production is not None:
        repeated = evaluate(frame, as_of, config, rates=rates)

        if result != repeated:
            raise ValueError("Repeated evaluation produced different metrics")

    full = _recent(frame, result.periods.test_end)
    require_rates(full)
    grid = _grid(full, as_of)
    if grid.empty:
        raise ValueError("내보낼 건물 × 면적 구간이 없다. 최근 12개월 계약·건물 키를 확인한다")
    baseline = None
    if result.decision == MODEL:
        raw = predict_model(fit_model(full, config), grid, clip=False)
        level = np.full(len(grid), "", dtype=object)
    else:
        baseline = fit_baseline(full, result.periods.test_end, config.baseline_min_n, rates=rates)
        raw, level = baseline.predict(grid, clip=False), baseline.levels(grid)
    if not np.isfinite(raw).all():
        raise ValueError(f"예측에 유한값이 아닌 값이 {int((~np.isfinite(raw)).sum())}개 있다")
    rent = np.round(np.clip(raw, 0, None), 1)
    # 0 이하라 잘렸거나 반올림해 0.0으로 보이는 행. 월세 계약에서 나올 수 없는 값이다.
    extrapolated = rent <= 0
    out = grid.assign(
        rent_pred_man=rent,
        source=result.decision,
        extrapolated=extrapolated,
        baseline_level=level,
    )
    csv = out.loc[:, list(EXPORT_COLUMNS)].to_csv(index=False, lineterminator="\n")
    report = {
        **asdict(result),
        "config": asdict(config),
        "features": list(FEATURES),
        "deposit_steps": list(DEPOSIT_STEPS),
        "max_train_months": MAX_TRAIN_MONTHS,
        "input": _fingerprint(full),
        "conversion_rate": {
            "contract_months": _contract_rate_months(full),
            "export_baseline_months": baseline.rate_months if baseline else None,
        },
        "building_match": building_match(full),
        "extrapolated_rows": int(extrapolated.sum()),
        "code": code_version(),
        "versions": {
            "sklearn": sklearn.__version__,
            "numpy": np.__version__,
            "pandas": pd.__version__,
        },
    }
    if production is not None:
        expected_rows = production["building_bands"] * len(DEPOSIT_STEPS)

        if len(out) != expected_rows:
            raise ValueError("Prediction grid does not cover current building statistics")

        report["production"] = production
        report["verification"] = {
            "same_seed_metrics": True,
            "monotonic_samples": 100,
        }

    files = {
        "predictions.csv": csv.encode(),
        "evaluation.json": json.dumps(report, ensure_ascii=False, indent=2, default=str).encode(),
    }
    folder = root / "derived" / SOURCE / as_of.isoformat()
    if (folder / MANIFEST).exists():
        if _same_content(folder, files):
            return folder  # 코드 버전만 다르면 같은 내보내기다(덮어쓰지 않는다)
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


def _load(args: argparse.Namespace) -> tuple[pd.DataFrame, Rates]:
    if args.synthetic is not None:
        data = make_synthetic(args.synthetic, as_of=args.as_of)
        return build_frame(data.contracts, data.rates, data.buildings), data.rates

    url = os.environ.get("DATABASE_URL")

    if not url:
        raise RuntimeError("DATABASE_URL이 없다. 학습할 DB를 지정하거나 --synthetic을 쓴다")

    with psycopg.connect(url) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")

        contracts = load_contracts(conn)
        rates = load_rates(conn)

        if not rates:
            raise ValueError("전환율(conversion_rate)이 비었다. R-ONE 전환율을 먼저 적재한다")

        contracts = attach_lot_kinds(
            conn,
            contracts,
            args.rent_raw,
        )

        frame = prepare_frame(conn, contracts, rates, args.as_of)

    return frame, rates


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m sari.model.rent_model")
    parser.add_argument("cmd", choices=("train", "evaluate", "export"))
    parser.add_argument("--as-of", type=date.fromisoformat, required=True, help="원본 수집일")
    parser.add_argument("--synthetic", type=int, metavar="SEED", help="DB 대신 합성 데이터")
    parser.add_argument("--seed", type=int, default=DEFAULT_CONFIG.seed)
    parser.add_argument("--root", type=Path, default=REPO_ROOT / "data")
    parser.add_argument(
        "--rent-raw",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "data",
        help="전월세 원본 raw/ 디렉터리가 있는 데이터 루트",
    )
    parser.add_argument("--force", action="store_true", help="다른 내보내기를 덮어쓴다")
    args = parser.parse_args(argv)
    config = replace(DEFAULT_CONFIG, seed=args.seed)
    frame, rates = _load(args)
    if args.cmd == "train":
        # 모델만 학습해 학습 적합도와 시험 기간 지표를 보인다(결정·내보내기는 evaluate·export).
        periods = split_periods(args.as_of)
        train, test = split(_train_window(frame, periods), periods)
        require_rates(pd.concat([train, test]))
        model = fit_model(train, config)
        fit = metrics(train[TARGET].to_numpy(dtype="float64"), predict_model(model, train))
        test = test.loc[test["building_key"].notna()]  # evaluate의 결정 모집단과 같다
        held_out = metrics(test[TARGET].to_numpy(dtype="float64"), predict_model(model, test))
        summary = {
            "train_end": periods.train_end,
            "n_train": len(train),
            "train_fit": fit,
            "n_test": len(test),
            "test": held_out,
        }
        logger.info("trained: %s", json.dumps(summary, default=str))
    elif args.cmd == "evaluate":
        result = asdict(evaluate(frame, args.as_of, config, rates=rates))
        logger.info("evaluation: %s", json.dumps(result, ensure_ascii=False, default=str))
    else:
        folder = export(frame, args.as_of, args.root, config, rates=rates, force=args.force)
        logger.info("exported: %s", folder)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
