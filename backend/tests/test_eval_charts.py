"""S8a 보고서 차트 명세(Vega-Lite, 아직 그리지 않는다): 축 하나, 검증된 색, 직접 라벨."""

import json

import pytest

from sari.eval.charts import THEMES, chart_specs, participant_chart_specs
from sari.eval.fare import FareConfig
from sari.eval.kpi import Outcome, PersonaResult, summarize
from sari.eval.personas import Persona
from sari.eval.protocol import Settings

P = Persona("tuning-000", "GN", "강남", 37.4979, 127.0276, 1000, 60, 40, "le33")
S = Settings(
    rate_pct={"le33": 6.0, "33to60": 5.0, "gt60": 4.0},
    rate_month="2026-07",
    legal_cap_pct=4.5,
    max_commute_choices=(40,),
    kpi1_margin_man=5.0,
    fare=FareConfig(1000, 10.0, ((50.0, 5.0, 100), (None, 8.0, 100))),
    n_boot=200,
)


def _o(cost, minutes, met=(True, True, True, True)):
    return Outcome("X", cost, cost, minutes, met, 0.0, 0)


def _summary(b3_empty=False):
    rows = [
        {
            "engine": _o(50, 30),
            "B1": _o(55, 35),
            "B2": _o(52, 40),
            "B3": _o(60, 30),
            "B4": _o(50, 30),
        },
        {
            "engine": _o(60, 20),
            "B1": _o(55, 35),
            "B2": _o(70, 40),
            "B3": _o(49, 25),
            "B4": _o(52, 25),
        },
        {"engine": None, "B1": _o(55, 35), "B2": _o(52, 40), "B3": _o(60, 30), "B4": None},
    ]
    rows = [{**r, "B5": _o(45, 50), "B6": None} for r in rows]  # 보조 기준선은 차트에 없다
    if b3_empty:
        rows = [{**r, "B3": None} for r in rows]
    return summarize([PersonaResult(P, arms) for arms in rows], S)


def _layers(spec):
    return spec["layer"]


def _colors(spec):
    found = set()
    for layer in _layers(spec):
        mark = layer["mark"]
        found |= {mark[k] for k in ("color", "stroke") if k in mark}
    return found


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_chart_has_one_quantitative_axis_and_a_nominal_row_axis(theme):
    specs = chart_specs(_summary(), theme)

    assert set(specs) == {"dominance", "kpi1", "kpi2", "cond_rate"}
    for spec in specs.values():
        assert "resolve" not in spec  # 축을 나누지 않는다(이중 축 금지)
        x_types = {layer["encoding"]["x"].get("type", "datum") for layer in _layers(spec)}
        assert x_types <= {"quantitative", "datum"}
        titled = [ly for ly in _layers(spec) if ly["encoding"]["x"].get("title")]
        assert len(titled) == 1  # 축 제목도 하나
        data = [ly for ly in _layers(spec) if "datum" not in ly["encoding"]["x"]]
        refs = [ly for ly in _layers(spec) if "datum" in ly["encoding"]["x"]]
        rows = {json.dumps(ly["encoding"]["y"], sort_keys=True) for ly in data}
        assert len(rows) == 1  # 행 축도 모든 데이터 층이 같은 것 하나
        assert data[0]["encoding"]["y"]["type"] == "nominal"
        # 기준선(0, 허용 폭)은 행 축을 물려받지 않아야 차트 높이 전체에 그어진다.
        assert "encoding" not in spec
        assert all("y" not in ly["encoding"] for ly in refs)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_colors_come_only_from_the_validated_theme(theme):
    for spec in chart_specs(_summary(), theme).values():
        assert _colors(spec) <= set(THEMES[theme].values())
        assert spec["background"] == THEMES[theme]["surface"]


def test_estimates_are_directly_labeled_and_titled():
    for spec in chart_specs(_summary()).values():
        texts = [ly for ly in _layers(spec) if ly["mark"]["type"] == "text"]
        assert texts and texts[0]["encoding"]["text"]["field"] == "label"
        assert spec["title"]["text"]
        assert all(row["label"] for row in spec["data"]["values"])


def test_dominance_rows_name_baselines_in_words_and_include_all_baselines():
    rows = chart_specs(_summary())["dominance"]["data"]["values"]

    assert [r["row"] for r in rows][-1] == "네 기준선 모두"
    assert all(0 <= r["lo"] <= r["estimate"] <= r["hi"] <= 1 for r in rows)
    assert not any(r["row"].startswith(("⑤", "⑥")) for r in rows)  # 헤드라인 차트는 ①~④만


def test_kpi1_is_named_the_estimated_housing_cost():
    # PRD 8장 문구("추정 주거비")로 이름을 맞춘다
    spec = chart_specs(_summary())["kpi1"]

    assert "월 추정 주거비" in spec["title"]["text"]
    assert "조건 충족률" in chart_specs(_summary())["cond_rate"]["title"]["text"]


def test_kpi1_marks_zero_and_the_preregistered_margin():
    spec = chart_specs(_summary())["kpi1"]

    rules = [ly["encoding"]["x"]["datum"] for ly in _layers(spec) if "datum" in ly["encoding"]["x"]]
    assert sorted(rules) == [0, 5.0]


def test_rows_without_pairs_are_left_out_not_drawn_as_zero():
    rows = chart_specs(_summary(b3_empty=True))["kpi2"]["data"]["values"]

    assert "③" not in "".join(r["row"] for r in rows)


def test_specs_are_plain_json():
    json.dumps(chart_specs(_summary()), ensure_ascii=False, allow_nan=False)


# ── S8b 참가자 차트 ─────────────────────────────────────────


def _analysis(satisfaction_min=3.5, sus_min=None):
    from test_eval_participant_kpi import _analyze

    return _analyze(satisfaction_min=satisfaction_min, sus_min=sus_min)


def _refs(spec):
    return sorted(
        ly["encoding"]["x"]["datum"] for ly in _layers(spec) if "datum" in ly["encoding"]["x"]
    )


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_participant_charts_follow_the_same_rules(theme):
    specs = participant_chart_specs(_analysis(), theme)

    assert set(specs) == {"k1", "k2", "satisfaction", "sus"}
    for spec in specs.values():
        assert "resolve" not in spec and "encoding" not in spec
        titled = [ly for ly in _layers(spec) if ly["encoding"]["x"].get("title")]
        assert len(titled) == 1
        assert _colors(spec) <= set(THEMES[theme].values())
        assert spec["background"] == THEMES[theme]["surface"]
        assert all(r["label"] for r in spec["data"]["values"])
        assert "보고서" in spec["description"]  # 표 보기는 보고서 표다
    json.dumps(specs, ensure_ascii=False, allow_nan=False)


def test_participant_charts_mark_zero_and_the_preregistered_thresholds():
    specs = participant_chart_specs(_analysis(satisfaction_min=3.5, sus_min=None))

    assert _refs(specs["k1"]) == [0, 0.5]  # K1 목표: 단축률 중앙값 50%
    assert _refs(specs["k2"]) == [0.9]  # K2 목표: 서비스 90%
    assert _refs(specs["satisfaction"]) == [3.5]
    assert _refs(specs["sus"]) == []  # X_sus 미정이면 기준선을 긋지 않는다
    rows = [r["row"] for r in specs["satisfaction"]["data"]["values"]]
    assert rows == ["우리 서비스", "기존 방식"]
    assert specs["k2"]["layer"][0]["encoding"]["x"]["scale"] == {"domain": [0, 1]}
    # K1 점은 평균이 아니라 중앙값이다
    [k1] = specs["k1"]["data"]["values"]
    assert k1["estimate"] == _analysis()["k1"]["reduction"]["median"]


def test_k2_chart_leaves_out_the_pending_script_judgement():
    from test_eval_participant_kpi import _analyze

    rows = participant_chart_specs(_analyze(validity=None, valid_dongs=None))["k2"]
    names = [r["row"] for r in rows["data"]["values"]]

    assert names == ["우리 서비스(참가자 판정)", "기존 방식(참가자 판정)"]
