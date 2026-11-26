"""S8b 보고서 차트 명세(Vega-Lite v5). 여기서는 그리지 않고 JSON만 만든다.

시뮬레이션(chart_specs)과 참가자(participant_chart_specs) 모두 같은 _spec을 쓴다.

dataviz 규칙: 차트마다 수치 축 하나(단위가 다른 KPI는 차트를 나눈다, 이중 축 금지), 계열은 하나라
범례 없이 제목이 무엇인지 말한다, 추정값마다 직접 라벨, 격자·축은 실선 헤어라인, 텍스트는 계열색이
아닌 글자색. 계열색은 dataviz 기본 팔레트 1번(라이트 #2a78d6 · 다크 #3987e5)이고
validate_palette.js로 두 모드 모두 통과했다(대비 3:1 이상). 표 보기는 summary.json·outcomes.csv다.
"""

from collections.abc import Callable, Mapping
from typing import Any

from sari.eval.baselines import BASELINES, LABELS

SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'
THEMES = {
    "light": {
        "surface": "#fcfcfb",
        "series": "#2a78d6",
        "ink": "#0b0b0b",
        "ink2": "#52514e",
        "muted": "#898781",
        "grid": "#e1e0d9",
        "axis": "#c3c2b7",
    },
    "dark": {
        "surface": "#1a1a19",
        "series": "#3987e5",
        "ink": "#f0efec",
        "ink2": "#c3c2b7",
        "muted": "#898781",
        "grid": "#2c2c2a",
        "axis": "#383835",
    },
}

Fmt = Callable[[float], str]


def _row(
    name: str, stat: Mapping[str, Any] | None, fmt: Fmt, scale: float = 1.0, key: str = "mean"
) -> dict | None:
    """값이 없는 행(짝이 하나도 없음, 판정 보류)은 0으로 그리지 않고 뺀다. key = 점 추정값."""
    if stat is None or stat[key] is None:
        return None
    est = stat[key] * scale
    lo, hi = (v * scale for v in stat["ci"])
    label = f"{fmt(est)} ({fmt(lo)}~{fmt(hi)})"
    return {"row": name, "estimate": est, "lo": lo, "hi": hi, "label": label}


def _spec(
    t: Mapping[str, str],
    title: str,
    subtitle: str,
    x_title: str,
    rows: list[dict | None],
    refs: list[float],
    x_scale: dict[str, Any],
    x_format: str | None = None,
    table: str = "summary.json",
) -> dict[str, Any]:
    axis: dict[str, Any] = {"title": x_title, "grid": True}
    if x_format:
        axis["format"] = x_format
    # 행 축은 데이터 층에만 둔다. 위에 두면 기준선 층이 물려받아 행마다 짧게 끊겨 그려진다.
    y = {
        "field": "row",
        "type": "nominal",
        "sort": None,
        "title": None,
        "axis": {"labelLimit": 260},
    }
    layers: list[dict[str, Any]] = [
        {  # 95% 신뢰구간
            "mark": {"type": "rule", "color": t["series"], "strokeWidth": 2},
            "encoding": {
                "x": {
                    "field": "lo",
                    "type": "quantitative",
                    "title": x_title,
                    "scale": x_scale,
                    "axis": axis,
                },
                "x2": {"field": "hi"},
                "y": y,
            },
        },
        {  # 평균(점 + 2px 바탕색 테두리)
            "mark": {
                "type": "point",
                "filled": True,
                "size": 80,
                "opacity": 1,
                "color": t["series"],
                "stroke": t["surface"],
                "strokeWidth": 2,
            },
            "encoding": {"x": {"field": "estimate", "type": "quantitative", "axis": None}, "y": y},
        },
        {  # 직접 라벨(글자색)
            "mark": {"type": "text", "dy": -14, "fontSize": 12, "color": t["ink2"]},
            "encoding": {
                "x": {"field": "estimate", "type": "quantitative", "axis": None},
                "y": y,
                "text": {"field": "label"},
            },
        },
        *(
            {
                "mark": {"type": "rule", "strokeWidth": 1, "color": t["muted"]},
                "encoding": {"x": {"datum": ref}},
            }
            for ref in refs
        ),
    ]
    return {
        "$schema": SCHEMA,
        "title": {"text": title, "subtitle": subtitle},
        "description": f"{title}. 값과 신뢰구간은 {table}(표 보기)에도 있다.",
        "background": t["surface"],
        "width": 480,
        "height": {"step": 44},
        "data": {"values": [r for r in rows if r is not None]},
        "layer": layers,
        "config": {
            "font": FONT,
            "view": {"stroke": None},
            "title": {"color": t["ink"], "subtitleColor": t["ink2"], "anchor": "start"},
            "axis": {
                "gridColor": t["grid"],
                "gridWidth": 1,
                "domainColor": t["axis"],
                "tickColor": t["axis"],
                "labelColor": t["ink2"],
                "titleColor": t["ink2"],
            },
        },
    }


def _pct(v: float) -> str:
    return f"{v:.0%}"


def _man(v: float) -> str:
    return f"{v:+.1f}만원"


def _minutes(v: float) -> str:
    return f"{v:+.1f}분"


def _pp(v: float) -> str:
    return f"{v:+.0f}%p"


def chart_specs(summary: Mapping[str, Any], theme: str = "light") -> dict[str, dict[str, Any]]:
    """기준 시나리오(R-ONE 고정 전환율)의 지배 비율과 KPI 1·2·조건 충족률 차이(엔진 − 기준선①~④)
    차트 4개. 보조 기준선 ⑤⑥은 보고서 표로만 낸다(판정 없음)."""
    t = THEMES[theme]
    rone = summary["rone"]
    n = summary["n_personas"]
    margin = summary["settings"]["kpi1_margin_man"]
    sub = (
        f"페르소나 {n}명 · 점은 평균, 선은 부트스트랩 95% 신뢰구간"
        " · 엔진 동작 확인용(효과 입증 아님)"
    )

    def rows(kpi: str, fmt: Fmt, scale: float = 1.0) -> list[dict | None]:
        return [_row(LABELS[b], rone[b][kpi], fmt, scale) for b in BASELINES]

    zero_scale = {"zero": True}
    return {
        "dominance": _spec(
            t,
            "엔진 1위가 기준선보다 KPI 1·2·조건 충족률 어느 것도 나쁘지 않은 페르소나 비율",
            sub + " · 빈 추천은 실패로 센다",
            "지배 비율",
            rows("dominance", _pct) + [_row("네 기준선 모두", rone["all"]["dominance"], _pct)],
            [],
            {"domain": [0, 1]},
            ".0%",
        ),
        "kpi1": _spec(
            t,
            "KPI 1 월 추정 주거비 차이(엔진 − 기준선)",
            sub + f" · 오른쪽 기준선은 허용 폭 +{margin}만원",
            "월 추정 주거비 차이(만원, 음수면 엔진이 싸다)",
            rows("kpi1", _man) + [_row("가장 싼 기준선", rone["cheapest"]["kpi1"], _man)],
            [0, *([margin] if margin is not None else [])],
            zero_scale,
        ),
        "kpi2": _spec(
            t,
            "KPI 2 편도 통근시간 차이(엔진 − 기준선)",
            sub,
            "편도 통근시간 차이(분, 음수면 엔진이 짧다)",
            rows("kpi2", _minutes),
            [0],
            zero_scale,
        ),
        "cond_rate": _spec(
            t,
            "조건 충족률 차이(엔진 − 기준선, 시뮬레이션 보조 지표)",
            sub + " · 통근 조건 제외(엔진 자신의 필터라서)",
            "조건 충족률 차이(%p, 양수면 엔진이 더 많이 충족)",
            rows("cond_rate", _pp, 100.0),
            [0],
            zero_scale,
        ),
    }


PARTICIPANT_TABLE = "보고서 3장 표"
TOOL_NAMES = {"b": "우리 서비스", "a": "기존 방식"}


def _score(v: float) -> str:
    return f"{v:.2f}점"


def _sus(v: float) -> str:
    return f"{v:.1f}점"


def participant_chart_specs(
    analysis: Mapping[str, Any], theme: str = "light"
) -> dict[str, dict[str, Any]]:
    """참가자 분석(participant_kpi.analyze) 차트 4개: K1 단축률, K2 과제 성공률, 만족도, SUS.

    목표(K1 50%, K2 90%)와 기준값(X_s·X_sus)이 정해져 있으면 그 자리에 기준선을 긋고, 미정이면
    긋지 않는다. K2 스크립트 판정이 보류면 그 행을 그리지 않는다.
    """
    t = THEMES[theme]
    sub = (
        f"참가자 {analysis['n']}명 · 점은 평균, 선은 부트스트랩 95% 신뢰구간 · 설명적 결과"
        " (참가자 수가 적어 구간이 넓다)"
    )
    st = analysis["settings"]
    sat, sus, k2 = analysis["satisfaction"], analysis["sus"], analysis["k2"]
    sat_min, sus_min = st["satisfaction_min"], st["sus_min"]
    return {
        "k1": _spec(
            t,
            "K1 탐색 시간 단축률(1 − 서비스 시간 ÷ 기존 방식 시간)",
            f"참가자 {analysis['n']}명 · 점은 참가자별 단축률의 중앙값, 선은 부트스트랩 95% 구간"
            f"(부록) · 기준선은 목표 {st['k1_target']:.0%}",
            "단축률 중앙값(양수면 서비스가 빠르다)",
            [_row("단축률 중앙값", analysis["k1"]["reduction"], _pct, key="median")],
            [0, st["k1_target"]],
            {"zero": True},
            ".0%",
            table=PARTICIPANT_TABLE,
        ),
        "k2": _spec(
            t,
            "K2 과제 성공률: 고른 후보 3곳 가운데 예산·통근 조건을 모두 맞는 비율",
            sub + f" · 기준선은 서비스 목표 {st['k2_target']:.0%}",
            "과제 성공률",
            [
                _row(f"{TOOL_NAMES[tool]}({who})", k2[key][tool], _pct)
                for key, who in (("script", "스크립트 판정"), ("self", "참가자 판정"))
                for tool in TOOL_NAMES
            ],
            [st["k2_target"]],
            {"domain": [0, 1]},
            ".0%",
            table=PARTICIPANT_TABLE,
        ),
        "satisfaction": _spec(
            t,
            "고른 결과 만족도(5점 척도)",
            sub + ("" if sat_min is None else f" · 기준선은 X_s = {sat_min}"),
            "만족도 평균(1~5점)",
            [
                _row("우리 서비스", sat["service"], _score),
                _row("기존 방식", sat["existing"], _score),
            ],
            [] if sat_min is None else [sat_min],
            {"domain": [1, 5]},
            table=PARTICIPANT_TABLE,
        ),
        "sus": _spec(
            t,
            "K4 우리 서비스 SUS 점수",
            sub + ("" if sus_min is None else f" · 기준선은 X_sus = {sus_min}"),
            "SUS 평균(0~100)",
            [_row("SUS", sus, _sus)],
            [] if sus_min is None else [sus_min],
            {"domain": [0, 100]},
            table=PARTICIPANT_TABLE,
        ),
    }
