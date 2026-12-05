"""S7a 예상 월세 모델 수락 기준(plan S7a·D5). 데이터는 seed를 고정한 합성 데이터다."""

import io
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
import pytest
from threadpoolctl import threadpool_limits

from sari.data.snapshot import read_snapshot
from sari.model import rent_model
from sari.model.dataset import (
    CONTRACT_COLUMNS,
    build_frame,
    building_key,
    building_match,
    load_contracts,
    load_rates,
    require_rates,
    split,
    split_periods,
)
from sari.model.rent_model import (
    BASELINE,
    DEPOSIT_STEPS,
    MODEL,
    ModelConfig,
    building_slices_that_regress,
    decide,
    evaluate,
    export,
    fit_baseline,
    fit_model,
    main,
    metrics,
    predict_model,
)
from sari.model.synthetic import DROP_DATE, make_synthetic

_real_grid = rent_model._grid
_real_predict = rent_model.predict_model

# 수집일 2026-10-19 → 제외 2026-09~10(미완성), 시험 2026-07~08, 학습 ~2026-06-30
AS_OF = date(2026, 10, 19)
BANDS = ("le30", "30to60", "gt60")
# 2024-01~2026-12 매달 6%. 전환율은 3개월까지만 이어 쓴다(M4)
RATES = {(date(y, m, 1), b): 6.0 for y in (2024, 2025, 2026) for m in range(1, 13) for b in BANDS}
BACKEND = Path(__file__).resolve().parents[1]
MAY_END = date(2026, 5, 31)  # contracts() 기본 계약일(2026-05-12)이 속한 달의 끝


def contracts(*rows: dict) -> pd.DataFrame:
    """rent_contract 월세 행 모양. 기본값은 관악구 신림동 연립다세대 23㎡."""
    base = {
        "beop_cd10": "1162010200",
        "housing_type": "연립다세대",
        "jibun_main": "0123",
        "jibun_sub": "0004",
        "lot_kind": "1",
        "floor": 3,
        "build_year": 2015,
        "area_m2": 23.0,
        "deposit_man": 1000,
        "rent_man": 50,
        "contract_date": date(2026, 5, 12),
    }
    return pd.DataFrame([base | r for r in rows])


@pytest.fixture(scope="module", autouse=True)
def _one_thread():
    """합성 데이터는 작아서 OpenMP 스레드 기동이 학습보다 비싸다(16스레드 4.6초 → 1스레드 0.9초)."""
    with threadpool_limits(limits=1):
        yield


@pytest.fixture(scope="module")
def syn():
    return make_synthetic(7, as_of=AS_OF)


@pytest.fixture(scope="module")
def frame(syn):
    return build_frame(syn.contracts, syn.rates, syn.buildings)


@pytest.fixture(scope="module")
def evaluation(syn, frame):
    return evaluate(frame, AS_OF, rates=syn.rates)


# --- 합성 데이터 ---


def test_synthetic_rows_look_like_rent_contract(syn):
    c = syn.contracts

    assert set(CONTRACT_COLUMNS) <= set(c.columns)
    assert c["beop_cd10"].str.fullmatch(r"11\d{8}").all()
    assert set(c["housing_type"]) == {"아파트", "오피스텔", "연립다세대", "단독다가구"}
    assert (c["rent_man"] > 0).all() and (c["deposit_man"] >= 0).all()
    assert c.loc[c["housing_type"] == "단독다가구", "jibun_main"].isna().all()
    assert pd.to_datetime(c["contract_date"]).max() <= pd.Timestamp(AS_OF)


def test_synthetic_counts_drop_to_about_half_from_2025_09_30(syn):
    months = pd.to_datetime(syn.contracts["contract_date"]).dt.to_period("M")
    monthly = months.value_counts()
    before = monthly[monthly.index < pd.Period(DROP_DATE, "M")].mean()
    after = monthly[(monthly.index > pd.Period(DROP_DATE, "M")) & (monthly.index < "2026-10")]

    assert 0.4 < after.mean() / before < 0.6  # 공개 건수가 전년의 45~60%


def test_synthetic_generator_is_seeded(syn):
    pd.testing.assert_frame_equal(make_synthetic(7, as_of=AS_OF).contracts, syn.contracts)


# --- 데이터셋 ---


@pytest.mark.parametrize(
    ("main_no", "sub_no", "expected"),
    [
        ("0123", "0004", "1162010200101230004-row"),
        ("123", "4", "1162010200101230004-row"),
        ("0123", None, "1162010200101230000-row"),
        (" 0123 ", "", "1162010200101230000-row"),
    ],
)
def test_building_key_zero_pads_jibun(main_no, sub_no, expected):
    assert building_key("1162010200", main_no, sub_no, "연립다세대", "1") == expected


def test_detached_houses_and_missing_jibun_have_no_building_key():
    assert building_key("1162010200", "0123", "0004", "단독다가구", "1") is None
    assert building_key("1162010200", None, None, "오피스텔", "1") is None


def test_frame_converts_rent_with_last_known_rate_by_area_band():
    rates = {(date(2026, 1, 1), "le30"): 6.0, (date(2026, 4, 1), "le30"): 4.8}

    f = build_frame(contracts({"rent_man": 50, "deposit_man": 1000}), rates)

    # 2026-05 계약은 2026-04 값(4.8%)을 쓴다: 50 + 1000 × 4.8% ÷ 12 = 54
    assert f.loc[0, "rate_band"] == "le30" and f.loc[0, "area_band"] == "le33"
    assert f.loc[0, "conv_rent"] == pytest.approx(54.0)
    assert f.loc[0, "gu"] == "11620" and f.loc[0, "building_key"].startswith("11620102001")


def test_frame_rejects_months_without_a_known_rate():
    f = build_frame(contracts({}), {(date(2026, 6, 1), "le30"): 6.0})

    assert f["rate_pct"].isna().all()  # 쓰지 않을 수도 있는 행이라 표를 만들 때는 두고
    with pytest.raises(ValueError, match="전환율"):
        require_rates(f)  # 쓰는 창(학습~시험 끝)에서 실패한다


def test_frame_rejects_non_wolse_rows():
    with pytest.raises(ValueError, match="월세"):
        build_frame(contracts({"rent_man": 0}), RATES)


def test_frame_takes_s6a_building_features():
    c = contracts({}, {"build_year": None, "jibun_main": "0999"})
    keys = [building_key("1162010200", "0123", "0004", "연립다세대", "1")]
    keys.append(building_key("1162010200", "0999", "0004", "연립다세대", "1"))
    buildings = pd.DataFrame({"station_walk_min": [4.0, 12.0], "build_year": [2001, 1999]}, keys)

    f = build_frame(c, RATES, buildings).set_index("building_key")

    assert f.loc[keys, "station_walk_min"].tolist() == [4.0, 12.0]
    assert f.loc[keys, "build_year"].tolist() == [2015, 1999]  # 비었던 건축연도만 채운다


def test_frame_without_building_features_keeps_walk_minutes_missing():
    assert build_frame(contracts({}), RATES)["station_walk_min"].isna().all()


# --- 시간 분할·누설 ---


def test_time_split_tests_two_complete_months_and_skips_incomplete_recent_two():
    p = split_periods(AS_OF)

    assert (p.train_end, p.test_start, p.test_end) == (
        date(2026, 6, 30),
        date(2026, 7, 1),
        date(2026, 8, 31),
    )


def test_split_keeps_test_and_recent_rows_out_of_training(frame):
    p = split_periods(AS_OF)

    train, test = split(frame, p)

    assert train["contract_date"].max() <= pd.Timestamp(p.train_end)
    assert test["contract_date"].min() >= pd.Timestamp(p.test_start)
    assert test["contract_date"].max() <= pd.Timestamp(p.test_end)
    assert len(train) + len(test) == (frame["contract_date"] <= pd.Timestamp(p.test_end)).sum()
    assert (frame["contract_date"] > pd.Timestamp(p.test_end)).any()  # 제외할 행이 실제로 있었다


def test_split_fails_loudly_without_test_rows(frame):
    with pytest.raises(ValueError, match="시험"):
        split(frame, split_periods(date(2027, 6, 1)))


def test_test_period_and_later_data_cannot_change_predictions(syn, frame):
    """시험 기간 이후의 월세·전환율을 망가뜨려도 학습한 모델·기준선의 예측이 같다(누설 없음)."""
    p = split_periods(AS_OF)
    late = pd.to_datetime(syn.contracts["contract_date"]) >= pd.Timestamp(p.test_start)
    poisoned = syn.contracts.assign(rent_man=syn.contracts["rent_man"].mask(late, 999))
    future_rates = {k: (99.0 if k[0] >= p.test_start else v) for k, v in syn.rates.items()}
    train1, test1 = split(frame, p)
    train2, test2 = split(build_frame(poisoned, future_rates, syn.buildings), p)
    config = ModelConfig(max_iter=50)

    np.testing.assert_array_equal(
        predict_model(fit_model(train1, config), test1),
        predict_model(fit_model(train2, config), test2),
    )
    np.testing.assert_array_equal(
        fit_baseline(train1, p.train_end, rates=syn.rates).predict(test1),
        fit_baseline(train2, p.train_end, rates=future_rates).predict(test2),
    )


# --- 기준선·지표·결정 규칙 ---


def test_baseline_matches_hand_computation():
    # 환산월세(전환율 6%) = 50 + 5 = 55, 60 + 2.5 = 62.5, 40 + 10 = 50 → 중앙값 55
    train = build_frame(
        contracts(
            {"rent_man": 50, "deposit_man": 1000},
            {"rent_man": 60, "deposit_man": 500},
            {"rent_man": 40, "deposit_man": 2000},
        ),
        RATES,
    )
    later = {**RATES, (date(2026, 7, 1), "le30"): 9.0}
    test = build_frame(contracts({"deposit_man": 3000, "contract_date": date(2026, 7, 3)}), later)

    # 시험 달 전환율(9%)이 아니라 학습 끝에 알던 전환율(6%)로 뺀다: 55 − 3000 × 6% ÷ 12 = 40
    assert fit_baseline(train, MAY_END, min_n=3, rates=RATES).predict(test) == pytest.approx([40.0])


def test_baseline_falls_back_to_gu_then_seoul_then_overall():
    a, b, c, d = "1162010200", "1162010100", "1168010100", "1168010300"
    train = build_frame(
        contracts(
            {"beop_cd10": a, "rent_man": 50, "deposit_man": 0},
            {"beop_cd10": a, "rent_man": 60, "deposit_man": 0},
            {"beop_cd10": b, "rent_man": 70, "deposit_man": 0},
            {"beop_cd10": c, "rent_man": 100, "deposit_man": 0},
            {
                "beop_cd10": c,
                "housing_type": "오피스텔",
                "area_m2": 84,
                "rent_man": 200,
                "deposit_man": 0,
            },
        ),
        RATES,
    )
    test = build_frame(
        contracts(
            {"beop_cd10": a, "deposit_man": 0},  # 법정동 2건 < 3 → 관악구 3건 중앙값 60
            {"beop_cd10": d, "deposit_man": 0},  # 강남구 1건 < 3 → 서울 4건 중앙값 65
            {"housing_type": "아파트", "deposit_man": 0},  # 처음 보는 유형 → 전체 5건 중앙값 70
        ),
        RATES,
    )

    assert fit_baseline(train, MAY_END, min_n=3, rates=RATES).predict(test) == pytest.approx(
        [60.0, 65.0, 70.0]
    )


def test_baseline_uses_only_the_last_12_months_of_training():
    # 규칙 4: 12개월 롤링 중앙값. 2025-05 계약은 학습 끝(2026-05)에서 12개월 밖이라 뺀다
    old = {"rent_man": 500, "deposit_man": 0, "contract_date": date(2025, 5, 31)}
    train = build_frame(
        contracts(
            old,
            old,
            {"rent_man": 50, "deposit_man": 1000},
            {"rent_man": 60, "deposit_man": 500},
            {"rent_man": 40, "deposit_man": 2000, "contract_date": date(2025, 6, 1)},
        ),
        RATES,
    )
    test = build_frame(contracts({"deposit_man": 3000, "contract_date": date(2026, 7, 3)}), RATES)

    # 12개월 안의 환산월세 55·62.5·50 → 중앙값 55 − 3000 × 6% ÷ 12 = 40
    assert fit_baseline(train, MAY_END, min_n=3, rates=RATES).predict(test) == pytest.approx([40.0])


def test_baseline_window_ends_at_train_end_even_if_the_last_month_is_empty():
    # 학습 끝은 2026-06인데 6월 계약이 없다. 창은 2025-07~2026-06이라 2025-06 계약은 빠진다
    old = {"rent_man": 500, "deposit_man": 0, "contract_date": date(2025, 6, 30)}
    train = build_frame(
        contracts(
            old,
            old,
            {"rent_man": 50, "deposit_man": 1000},
            {"rent_man": 60, "deposit_man": 500},
            {"rent_man": 40, "deposit_man": 2000},
        ),
        RATES,
    )
    test = build_frame(contracts({"deposit_man": 3000, "contract_date": date(2026, 7, 3)}), RATES)

    assert fit_baseline(train, date(2026, 6, 30), min_n=3, rates=RATES).predict(
        test
    ) == pytest.approx([40.0])


@pytest.mark.parametrize("missing", [date(2025, 3, 1), date(2026, 6, 1), date(2026, 7, 1)])
def test_evaluation_fails_when_a_contract_month_has_no_rows(syn, frame, missing):
    """적재되지 않은 달(학습 첫 달~시험 끝)이 학습·기준선 창·결정에 말없이 섞이지 않게 한다."""
    when = frame["contract_date"]
    hole = frame.loc[(when.dt.year != missing.year) | (when.dt.month != missing.month)]

    with pytest.raises(ValueError, match=f"계약이 0건인 달: {missing:%Y-%m}"):
        evaluate(hole, AS_OF, rates=syn.rates)


def test_decision_fails_closed_when_model_mae_is_not_finite():
    with pytest.raises(ValueError, match="모델"):
        decide(float("nan"), 10.0)


def test_cli_requires_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        main(["evaluate", "--as-of", "2026-10-19"])


def test_decision_fails_closed_without_a_positive_baseline_mae():
    with pytest.raises(ValueError, match="기준선"):
        decide(0.0, 0.0)


def test_evaluation_fails_closed_with_too_few_test_rows(syn, frame):
    p = split_periods(AS_OF)
    in_test = frame["contract_date"].between(pd.Timestamp(p.test_start), pd.Timestamp(p.test_end))
    thin = frame.loc[~in_test | (frame.index % 10 == 0)]  # 시험 약 40건만 남긴다

    with pytest.raises(ValueError, match="시험"):
        evaluate(thin, AS_OF, rates=syn.rates)


def test_evaluation_fails_closed_when_data_stops_long_before_as_of(syn, frame):
    stale = frame.loc[frame["contract_date"] <= pd.Timestamp(split_periods(AS_OF).test_end)]

    with pytest.raises(ValueError, match="as-of"):
        evaluate(stale, AS_OF, rates=syn.rates)


def test_mae_and_mape_match_hand_computation():
    result = metrics(np.array([50.0, 100.0]), np.array([40.0, 110.0]))

    assert result == pytest.approx({"mae": 10.0, "mape": (10 / 50 + 10 / 100) / 2})


@pytest.mark.parametrize(
    ("model_mae", "baseline_mae", "expected"),
    [
        (89.0, 100.0, MODEL),
        (90.0, 100.0, MODEL),  # 정확히 10% 낮으면 모델("10% 이상")
        (90.01, 100.0, BASELINE),
        (100.0, 100.0, BASELINE),
        (120.0, 100.0, BASELINE),
    ],
)
def test_model_is_used_only_when_test_mae_is_at_least_10_percent_lower(
    model_mae, baseline_mae, expected
):
    assert decide(model_mae, baseline_mae) == expected


def test_structured_world_adopts_the_model(evaluation):
    assert evaluation.decision == MODEL
    assert evaluation.model["mae"] <= 0.9 * evaluation.baseline["mae"]
    # 결정은 내보내는 모집단(건물 키가 있는 행)으로 잰다. 단독다가구는 건물 예측이 없다(D2).
    assert "단독다가구" not in evaluation.by_type
    assert evaluation.n_gate == sum(s["n"] for s in evaluation.by_type.values()) < evaluation.n_test
    assert evaluation.regressed == []


def test_a_housing_type_where_the_model_loses_is_reported():
    by_type = {
        "아파트": {"n": 50, "model_mae": 11.0, "baseline_mae": 10.0},
        "오피스텔": {"n": 10, "model_mae": 20.0, "baseline_mae": 10.0},  # 표본이 작아 보지 않는다
        "연립다세대": {"n": 80, "model_mae": 5.0, "baseline_mae": 10.0},
    }

    assert building_slices_that_regress(by_type) == ["아파트"]


def _baseline_world():
    # 기준선은 12개월만 본다. 달 400건이면 구 × 유형 × 구간 표본이 30건에 못 미쳐 서울 값(구 수준을
    # 모름)으로 내려가 기준선이 최적이 아니게 된다. 기준선이 최적인 세계를 만들려고 건수를 늘린다.
    return make_synthetic(7, as_of=AS_OF, structured=False, per_month=800)


def test_group_median_world_keeps_the_baseline():
    """월세가 구·유형·구간 수준과 보증금 환산만으로 정해지면 모델이 10%를 못 줄인다."""
    s = _baseline_world()

    result = evaluate(build_frame(s.contracts, s.rates, s.buildings), AS_OF, rates=s.rates)

    assert result.decision == BASELINE
    assert result.model["mae"] > 0 and result.baseline["mae"] > 0  # 어느 쪽이든 수치를 남긴다


# --- 단조 제약·재현성 ---


def test_raising_deposit_never_raises_predicted_rent(frame):
    train, test = split(frame, split_periods(AS_OF))
    model = fit_model(train)
    sample = test.sample(100, random_state=0)
    steps = [0, 300, *DEPOSIT_STEPS, 10000, 30000]

    preds = np.column_stack([predict_model(model, sample.assign(deposit_man=d)) for d in steps])

    assert (np.diff(preds, axis=1) <= 0).all()
    assert (preds[:, 0] > preds[:, -1]).all()  # 보증금이 실제로 예측을 움직인다


def test_same_data_and_seed_give_identical_metrics(syn, frame):
    config = ModelConfig(seed=3)

    first = evaluate(frame, AS_OF, config, rates=syn.rates)
    assert first == evaluate(frame, AS_OF, config, rates=syn.rates)


# --- 내보내기·CLI ---


def test_export_writes_snapshot_manifest_with_building_band_deposit_grid(
    syn, frame, evaluation, tmp_path
):
    folder = export(frame, AS_OF, tmp_path, rates=syn.rates)

    assert folder == tmp_path / "derived" / "rent-model" / "2026-10-19"
    manifest, files = read_snapshot(folder)  # sha256까지 확인한다
    assert manifest["source"] == "rent-model" and manifest["base_date"] == "2026-08-31"
    assert set(files) == {"predictions.csv", "evaluation.json"}
    preds = pd.read_csv(io.BytesIO(files["predictions.csv"]), dtype=str).astype(
        {"deposit_man": int, "rent_pred_man": float}
    )
    assert manifest["row_count"] == len(preds) > 0
    report = json.loads(files["evaluation.json"])
    assert report["decision"] == evaluation.decision
    assert set(preds["source"]) == {evaluation.decision}  # 응답이 출처를 밝힐 수 있다(D5)
    assert (preds["housing_type"] != "단독다가구").all() and preds["building_key"].notna().all()
    for _, g in preds.groupby(["building_key", "area_band"]):
        g = g.sort_values("deposit_man")
        assert g["deposit_man"].tolist() == list(DEPOSIT_STEPS)
        assert g["rent_pred_man"].is_monotonic_decreasing


def test_export_ignores_incomplete_recent_months_and_refits_on_all_complete_months(
    syn, frame, evaluation, tmp_path
):
    """최근 미완성 달은 내보내기에 영향이 없고, 다시 학습은 시험 기간까지 쓴다(H1)."""
    p = split_periods(AS_OF)
    config = ModelConfig(max_iter=50)
    late = pd.to_datetime(syn.contracts["contract_date"]) > pd.Timestamp(p.test_end)
    poisoned = syn.contracts.assign(rent_man=syn.contracts["rent_man"].mask(late, 999))
    clean = read_snapshot(export(frame, AS_OF, tmp_path / "a", config, rates=syn.rates))
    dirty = read_snapshot(export(build_frame(poisoned, syn.rates, syn.buildings), AS_OF,
                                 tmp_path / "b", config, rates=syn.rates))  # fmt: skip

    assert clean[0]["files"] == dirty[0]["files"]
    report = json.loads(clean[1]["evaluation.json"])
    assert report["input"]["rows"] == evaluation.n_train + evaluation.n_test
    assert report["input"]["last_contract"] == "2026-08-31"
    window = frame["contract_date"].between(pd.Timestamp("2025-09-01"), pd.Timestamp(p.test_end))
    expected = set(frame.loc[window & frame["building_key"].notna(), "building_key"])
    preds = pd.read_csv(io.BytesIO(clean[1]["predictions.csv"]), dtype=str)
    assert set(preds["building_key"]) == expected  # 최근 12개월에 계약이 있는 건물만


def test_baseline_decision_exports_baseline_predictions(tmp_path):
    s = _baseline_world()

    _, files = read_snapshot(
        export(build_frame(s.contracts, s.rates, s.buildings), AS_OF, tmp_path, rates=s.rates)
    )

    preds = pd.read_csv(io.BytesIO(files["predictions.csv"]), dtype={"rent_pred_man": float})
    assert set(preds["source"]) == {BASELINE}  # D5 기본 경로
    for _, g in preds.groupby(["building_key", "area_band"]):
        assert g.sort_values("deposit_man")["rent_pred_man"].is_monotonic_decreasing


def test_export_refuses_to_overwrite_a_different_snapshot(syn, frame, tmp_path):
    """적재기가 이미 읽었을 수 있는 스냅샷을 조용히 바꾸지 않는다(H3). 같은 내용이면 그대로 둔다."""
    export(frame, AS_OF, tmp_path, ModelConfig(max_iter=50), rates=syn.rates)
    export(frame, AS_OF, tmp_path, ModelConfig(max_iter=50), rates=syn.rates)

    with pytest.raises(FileExistsError, match="force"):
        export(frame, AS_OF, tmp_path, ModelConfig(max_iter=50, seed=1), rates=syn.rates)
    folder = export(
        frame, AS_OF, tmp_path, ModelConfig(max_iter=50, seed=1), force=True, rates=syn.rates
    )
    assert json.loads((folder / "evaluation.json").read_text("utf-8"))["config"]["seed"] == 1


def test_export_records_an_input_fingerprint(syn, frame, tmp_path):
    _, files = read_snapshot(
        export(frame, AS_OF, tmp_path, ModelConfig(max_iter=50), rates=syn.rates)
    )

    report = json.loads(files["evaluation.json"])
    assert set(report["input"]) >= {"rows", "first_contract", "last_contract", "sha256"}
    assert set(report["versions"]) >= {"sklearn", "numpy", "pandas"}


def test_export_is_reproducible(syn, frame, tmp_path):
    config = ModelConfig(max_iter=50)

    first, _ = read_snapshot(export(frame, AS_OF, tmp_path / "a", config, rates=syn.rates))
    second, _ = read_snapshot(export(frame, AS_OF, tmp_path / "b", config, rates=syn.rates))

    assert first["files"] == second["files"]


def test_cli_runs_train_evaluate_export_on_synthetic_data(tmp_path, caplog):
    caplog.set_level("INFO")
    args = ["--as-of", "2026-10-19", "--synthetic", "7"]

    main(["train", *args])
    main(["evaluate", *args])
    main(["export", *args, "--root", str(tmp_path)])

    assert '"decision": "model"' in caplog.text
    assert (tmp_path / "derived" / "rent-model" / "2026-10-19" / "manifest.json").exists()


def test_api_does_not_import_the_model_stack():
    """scikit-learn·pandas는 로컬 배치 전용이다. API Lambda 패키지에는 없다(plan 3장)."""
    code = "import sys, sari.api.main; sys.exit(bool({'sklearn', 'pandas'} & sys.modules.keys()))"

    assert subprocess.run([sys.executable, "-c", code], cwd=BACKEND).returncode == 0  # noqa: S603


# --- DB(rent_contract·conversion_rate) ---

_INSERT = (
    "INSERT INTO rent_contract (natural_key, contract_month, beop_cd10, housing_type, jibun_main,"
    " jibun_sub, floor, building_name, build_year, area_m2, deposit_man, rent_man, contract_date,"
    " new_renewal) VALUES (%s, '2026-05', '1162010200', '연립다세대', '0123', '0004', 3,"
    " '샘플빌라', 2015, 23.14, 1000, %s, '2026-05-12', %s)"
)


def test_db_reader_returns_wolse_contracts_and_rates(migrated_db):
    with psycopg.connect(migrated_db) as conn:
        conn.execute(_INSERT, ("a" * 64, 55, "신규"))
        conn.execute(_INSERT, ("b" * 64, 0, "신규"))  # 전세는 빼고 읽는다
        conn.execute(_INSERT, ("c" * 64, 60, "갱신"))  # 갱신·빈 값도 뺀다(데이터 규칙 4)
        conn.execute(_INSERT, ("d" * 64, 65, None))
        conn.execute(
            "INSERT INTO conversion_rate (month, size_band, rate_pct, snapshot)"
            " VALUES ('2026-05-01', 'le30', 4.59, 'raw/r-one/2026-10-19')"
        )
        df = load_contracts(conn)
        rates = load_rates(conn)

    assert df["rent_man"].tolist() == [55]
    assert set(CONTRACT_COLUMNS) <= set(df.columns)
    assert rates == {(date(2026, 5, 1), "le30"): pytest.approx(4.59)}


def test_cli_fails_loudly_when_conversion_rate_is_not_loaded(migrated_db, monkeypatch):
    with psycopg.connect(migrated_db) as conn:
        conn.execute(_INSERT, ("a" * 64, 55, "신규"))
    monkeypatch.setenv("DATABASE_URL", migrated_db)

    with pytest.raises(ValueError, match="전환율"):
        main(["evaluate", "--as-of", "2026-10-19"])


# --- 리뷰 후속(S7a 남은 일) ---


def _export_files(frame, rates, root, config=None) -> tuple[pd.DataFrame, dict]:
    _, files = read_snapshot(
        export(frame, AS_OF, root, config or ModelConfig(max_iter=50), rates=rates)
    )
    preds = pd.read_csv(
        io.BytesIO(files["predictions.csv"]),
        dtype={"rent_pred_man": float, "baseline_level": str},
        keep_default_na=False,
    )
    return preds, json.loads(files["evaluation.json"])


def test_export_fails_on_an_empty_grid(syn, frame, tmp_path, monkeypatch):
    # M1: 내보낼 건물이 없으면 빈 예측 파일을 성공처럼 쓰지 않는다
    monkeypatch.setattr(rent_model, "_grid", lambda full, as_of: _real_grid(full, as_of).iloc[:0])

    with pytest.raises(ValueError, match="내보낼"):
        export(frame, AS_OF, tmp_path, ModelConfig(max_iter=50), rates=syn.rates)
    assert not (tmp_path / "derived").exists()


@pytest.mark.parametrize("bad", [np.nan, np.inf])
def test_export_fails_on_non_finite_predictions(syn, frame, tmp_path, monkeypatch, bad):
    # M1: 평가(첫 호출)는 그대로 두고 내보내기 예측(두 번째 호출)만 망가뜨린다
    calls = []

    def broken(model, grid, **kw):
        calls.append(1)
        pred = _real_predict(model, grid, **kw)
        if len(calls) == 2:
            pred[0] = bad
        return pred

    monkeypatch.setattr(rent_model, "predict_model", broken)

    with pytest.raises(ValueError, match="유한"):
        export(frame, AS_OF, tmp_path, ModelConfig(max_iter=50), rates=syn.rates)
    assert len(calls) == 2
    assert not (tmp_path / "derived").exists()


def test_baseline_export_marks_zero_clipped_rows_and_the_fallback_level(tmp_path, monkeypatch):
    # M1: 아주 큰 보증금은 기준선이 음수가 되어 0으로 잘린다. 그 행은 extrapolated로 밝힌다
    monkeypatch.setattr(rent_model, "DEPOSIT_STEPS", (500, 1000, 100_000))
    s = _baseline_world()

    preds, _ = _export_files(build_frame(s.contracts, s.rates, s.buildings), s.rates, tmp_path)

    assert set(preds["source"]) == {BASELINE}
    huge = preds["deposit_man"] == 100_000
    assert (preds.loc[huge, "rent_pred_man"] == 0).all()
    assert preds["extrapolated"].tolist() == huge.tolist()
    assert set(preds["baseline_level"]) <= {"beop", "gu", "seoul", "overall"}
    assert "seoul" in set(preds["baseline_level"])  # 12개월 표본이 모자란 칸은 서울 값으로 내려간다


def test_model_export_has_no_baseline_level(syn, frame, tmp_path):
    preds, _ = _export_files(frame, syn.rates, tmp_path)

    assert set(preds["source"]) == {MODEL}
    assert set(preds["baseline_level"]) == {""}
    assert preds["extrapolated"].dtype == bool


def test_training_uses_at_most_the_last_24_months(tmp_path):
    # M3: 36개월 데이터에서 학습 끝까지 24개월보다 앞의 계약은 평가·내보내기를 바꾸지 못한다
    s = make_synthetic(7, as_of=AS_OF, months=36)
    p = split_periods(AS_OF)
    when = pd.to_datetime(s.contracts["contract_date"])
    old = when < pd.Timestamp(2024, 7, 1)  # 학습 끝 2026-06 → 2024-07부터 24개월
    poisoned = s.contracts.assign(rent_man=s.contracts["rent_man"].mask(old, 999))
    config = ModelConfig(max_iter=50)

    clean = evaluate(build_frame(s.contracts, s.rates, s.buildings), AS_OF, config, rates=s.rates)
    dirty_frame = build_frame(poisoned, s.rates, s.buildings)
    dirty = evaluate(dirty_frame, AS_OF, config, rates=s.rates)

    assert clean == dirty
    in_window = (when >= pd.Timestamp(2024, 7, 1)) & (when <= pd.Timestamp(p.train_end))
    assert clean.n_train == int(in_window.sum())
    full = build_frame(s.contracts, s.rates, s.buildings)
    a, report = _export_files(full, s.rates, tmp_path / "a")
    b, _ = _export_files(dirty_frame, s.rates, tmp_path / "b")
    assert a.equals(b)
    assert report["input"]["first_contract"].startswith("2024-09")  # 시험 끝 2026-08 → 24개월


def test_frame_rejects_a_conversion_rate_older_than_three_months():
    # M4: 전환율 수집이 멈춘 채 오래된 값을 계속 이어 쓰지 않는다
    with pytest.raises(ValueError, match="전환율"):
        require_rates(build_frame(contracts({}), {(date(2026, 1, 1), "le30"): 6.0}))  # 4개월 전

    f = build_frame(contracts({}), {(date(2026, 2, 1), "le30"): 6.0})  # 3개월 전까지는 쓴다
    assert f.loc[0, "rate_pct"] == 6.0


def test_baseline_takes_its_rate_from_the_conversion_rate_table():
    # M4: 학습 계약은 2026-03뿐이지만 기준선은 표에서 학습 끝 달(2026-05) 전환율 9%를 쓴다
    rates = {**RATES, (date(2026, 5, 1), "le30"): 9.0}
    march = {"contract_date": date(2026, 3, 10)}
    train = build_frame(
        contracts(
            {"rent_man": 50, "deposit_man": 1000} | march,
            {"rent_man": 60, "deposit_man": 500} | march,
            {"rent_man": 40, "deposit_man": 2000} | march,
        ),
        rates,
    )
    test = build_frame(contracts({"deposit_man": 3000, "contract_date": date(2026, 7, 3)}), rates)

    baseline = fit_baseline(train, MAY_END, min_n=3, rates=rates)

    assert baseline.predict(test) == pytest.approx([55 - 3000 * 9 / 1200])
    assert baseline.rate_months == {"le30": "2026-05", "30to60": "2026-05", "gt60": "2026-05"}


def test_baseline_refuses_a_stale_table_rate():
    rates = {(date(2026, 1, 1), b): 6.0 for b in BANDS}
    train = build_frame(contracts({"contract_date": date(2026, 1, 10)}), rates)

    with pytest.raises(ValueError, match="전환율"):
        fit_baseline(train, MAY_END, min_n=3, rates=rates)  # 학습 끝 2026-05, 4개월 전 값


def test_report_records_the_conversion_rate_months_used(syn, frame, evaluation, tmp_path):
    _, report = _export_files(frame, syn.rates, tmp_path)

    assert evaluation.baseline_rate_months == {b: "2026-06" for b in BANDS}
    used = report["conversion_rate"]
    assert used["contract_months"] == {"first": "2024-11", "last": "2026-08"}
    assert used["export_baseline_months"] is None  # 모델로 결정해 기준선을 내보내지 않았다


def test_frame_records_the_s6a_building_match_and_fails_near_zero():
    # M6: 건물 키 형식이 어긋나면(예: S6a PNU 키) 역 도보 특징이 말없이 모두 빈 값이 된다
    c = contracts({}, {"jibun_main": "0999"}, {"housing_type": "단독다가구"})
    key = building_key("1162010200", "0123", "0004", "연립다세대", "1")
    table = pd.DataFrame({"station_walk_min": [4.0], "build_year": [2001]}, [key])
    f = build_frame(c, RATES, table)

    assert f["building_matched"].tolist() == [True, False, False]
    assert building_match(f) == {"rows": 2, "matched": 1, "rate": 0.5}
    assert building_match(build_frame(c, RATES)) is None

    s6a_keys = pd.DataFrame({"station_walk_min": [4.0]}, ["1162010200-0123-0004-row"])
    with pytest.raises(ValueError, match="매칭"):
        build_frame(c, RATES, s6a_keys)


def test_report_records_the_building_match(syn, frame, tmp_path):
    _, report = _export_files(frame, syn.rates, tmp_path)

    assert report["building_match"]["rate"] == 1.0  # 합성 건물 표는 모든 건물을 담는다


def test_report_records_the_code_sha(syn, frame, tmp_path):
    _, report = _export_files(frame, syn.rates, tmp_path)
    head = subprocess.run(  # noqa: S603
        ["git", "rev-parse", "HEAD"],  # noqa: S607
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=True,
    )

    assert report["code"]["git_sha"] == head.stdout.strip()
    assert isinstance(report["code"]["dirty"], bool)


def test_cli_train_shows_test_metrics(tmp_path, caplog):
    # L1: train은 학습 적합도만이 아니라 시험 기간 지표도 보인다
    caplog.set_level("INFO")

    main(["train", "--as-of", "2026-10-19", "--synthetic", "7"])

    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("trained"))
    summary = json.loads(line.removeprefix("trained: "))
    assert set(summary["test"]) == {"mae", "mape"} and summary["n_test"] > 0


def test_old_rows_outside_the_window_need_no_conversion_rate(syn):
    # 리뷰 후속: 24개월 창 밖의 옛 계약은 쓰지 않으므로 그 달의 전환율이 없어도 된다
    old = syn.contracts.iloc[:5].assign(contract_date=date(2020, 1, 15))
    f = build_frame(pd.concat([old, syn.contracts], ignore_index=True), syn.rates, syn.buildings)

    assert evaluate(f, AS_OF, ModelConfig(max_iter=50), rates=syn.rates).decision == MODEL


def test_reexport_after_a_new_commit_is_a_no_op(syn, frame, tmp_path, monkeypatch):
    # 리뷰 후속: 코드 SHA만 다르면 같은 내용으로 보고 덮어쓰기 가드에 걸리지 않는다
    config = ModelConfig(max_iter=50)
    folder = export(frame, AS_OF, tmp_path, config, rates=syn.rates)
    before = (folder / "evaluation.json").read_bytes()
    monkeypatch.setattr(rent_model, "code_version", lambda: {"git_sha": "f" * 40, "dirty": True})

    assert export(frame, AS_OF, tmp_path, config, rates=syn.rates) == folder
    assert (folder / "evaluation.json").read_bytes() == before


def test_rounded_zero_predictions_are_flagged(tmp_path, monkeypatch):
    # 반올림해 0.0으로 보이는 행도 extrapolated다
    monkeypatch.setattr(rent_model, "DEPOSIT_STEPS", (500, 1000, 100_000))
    s = _baseline_world()
    preds, report = _export_files(build_frame(s.contracts, s.rates, s.buildings), s.rates, tmp_path)

    assert (preds["extrapolated"] == (preds["rent_pred_man"] <= 0)).all()
    assert report["extrapolated_rows"] == int(preds["extrapolated"].sum())


def test_baseline_needs_every_rate_band_in_the_table():
    rates = {(date(2026, 5, 1), "le30"): 6.0}
    train = build_frame(contracts({}), rates)

    with pytest.raises(ValueError, match="30to60"):
        fit_baseline(train, MAY_END, min_n=1, rates=rates)


def test_cli_train_test_metrics_use_the_decision_population(caplog):
    caplog.set_level("INFO")
    main(["train", "--as-of", "2026-10-19", "--synthetic", "7"])
    main(["evaluate", "--as-of", "2026-10-19", "--synthetic", "7"])

    trained = json.loads(_log(caplog, "trained: "))
    evaluated = json.loads(_log(caplog, "evaluation: "))
    assert trained["n_test"] == evaluated["n_gate"]
    assert trained["test"]["mae"] == pytest.approx(evaluated["model"]["mae"])


def _log(caplog, prefix: str) -> str:
    return next(
        r.getMessage().removeprefix(prefix)
        for r in caplog.records
        if r.getMessage().startswith(prefix)
    )
