"""S8b 결과 보고서(docs/eval/kpi-report.md) 렌더링.

시뮬레이션 summary.json(kpi.summarize)과 참가자 분석(participant_kpi.analyze)을 받아
Markdown 한 편을 만든다. 판정은 다시 계산하지 않고 두 결과에 들어 있는 decisions
(계획서 2.6·4장 규칙을 코드로 적용한 값)를 그대로 옮긴다. 목표에 못 미쳐도, 값이 없어도
그대로 적는다. 계획서와 달라진 점 가운데 코드가 알 수 있는 것(참가자 수 부족, 순서 어긋남,
미정 기준값, K2 판정 스크립트 보류·제외 과제, 검증용이 아닌 실행, 커밋 안 한 코드)은 자동으로
올리고, 나머지는 팀이 적은 글을 붙인다.

이름: 시뮬레이션 지표는 KPI 1 월 추정 주거비·KPI 2 편도 통근시간·조건 충족률(보조 지표)이고,
참가자 지표는 PRD 8장 번호(K1 탐색 시간, K2 과제 성공률, K3 사용한 앱 수, K4 SUS, K5 통근 정확도,
K9 빈 결과 회복률)를 쓴다.
"""

from collections.abc import Callable, Mapping
from typing import Any

from sari.eval.baselines import AUX_BASELINES, BASELINES, LABELS
from sari.eval.participant_kpi import MIN_GROUP
from sari.eval.participants import K9_PATHS, ORDERS
from sari.eval.protocol import (
    K1_TARGET,
    K2_TARGET,
    K3_TARGET,
    K9_TARGET,
    MIN_K9_N,
    MIN_PARTICIPANTS,
)

BANNER = "합성 데이터 예시 — 실제 결과 아님"
TEAM_PLACEHOLDER = (
    "(팀이 적는다: 병합 뒤 바꾼 `protocol.py`·계획서 값, 검증용 재실행과 그 이유, 과제 문구 변경,"
    " 중단한 참가자 수, 그 밖에 계획서대로 하지 않은 것)"
)
TOOL_NAMES = {"b": "우리 서비스(B)", "a": "기존 방식(A)"}
TOP_NAMES = {
    "engine": "엔진 상위 5",
    "rent": "월세 낮은 순 상위 5",
    "commute": "통근 짧은 순 상위 5",
}

Num = Callable[[float], str]


def _signed1(v: float) -> str:
    text = f"{v:+.1f}"
    return "+0.0" if text == "-0.0" else text  # 반올림해 0이 된 음수를 "-0.0"으로 쓰지 않는다


def _plain2(v: float) -> str:
    return f"{v:.2f}"


def _plain1(v: float) -> str:
    return f"{v:.1f}"


def _pct(v: float) -> str:
    return f"{v:.0%}"


def _pp(v: float) -> str:
    return f"{v * 100:+.1f}"


def _cell(stat: Mapping[str, Any] | None, num: Num, unit: str = "", key: str = "mean") -> str:
    """점 추정값[단위] [하한, 상한]. 값이 없으면 "값 없음"."""
    if stat is None or stat.get(key) is None:
        return "값 없음"
    lo, hi = stat["ci"]
    return f"{num(stat[key])}{unit} [{num(lo)}, {num(hi)}]"


def _cell_n(stat: Mapping[str, Any] | None, num: Num) -> str:
    """_cell 뒤에 그 값을 낸 인원(n)을 붙인다."""
    return _cell(stat, num) if stat is None else f"{_cell(stat, num)} (n={stat['n']})"


def _verdict(value: bool | None, *, pending: str | None = None, short_n: int | None = None) -> str:
    """pending: 판정을 미룬 이유(있으면 "보류(이유)"). short_n: 참가자가 계획 인원보다 적으면
    그 수. 충족·미충족 옆에 함께 적는다."""
    if value is None:
        return f"보류({pending})" if pending else "판정 불가(값 없음)"
    text = "충족" if value else "미충족"
    return text if short_n is None else f"{text} (n={short_n}, 계획 미달)"


_UNSET = "기준값 미정"


def _threshold(name: str, value: float | None) -> str:
    return f"{name} 미정" if value is None else f"{name} = {value}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def _k2_pending(analysis: Mapping[str, Any]) -> bool:
    """판정 스크립트를 돌리지 않았다(과제 목적지 역 미정)."""
    return analysis["k2"]["valid_dongs"] is None


# ── 0. 판정 요약 ─────────────────────────────────────────────

K1_LABEL = "K1 탐색 시간 단축률(참가자별 1 − 서비스 ÷ 기존, 중앙값)"
K2_LABEL = "K2 과제 성공률(판정 스크립트)"
K3_LABEL = "K3 사용한 앱 수(서비스 과제, 중앙값)"
K9_LABEL = "K9 빈 결과 회복률(서비스 과제만)"


def _k3_cell(k3: Mapping[str, Any]) -> str:
    return (
        f"서비스 {k3['b_median']:g}개 · 기존 {k3['a_median']:g}개"
        f" · 서비스 1개인 과제 {k3['b_one_share']:.0%}"
    )


def _k9_cell(k9: Mapping[str, Any], min_n: int) -> str:
    """k/n과 칩·직접 조정·시도 안 함 경로별 k/n. 비율은 판정하는 분모(min_n 이상)에서만 싣는다."""
    n = k9["n_empty"]
    if not n:
        return "빈 결과 0건 (k/n 없음)"
    chip, manual, none = (k9["by_path"][path] for path in K9_PATHS)
    split = (
        f"칩 {chip['recovered']}/{chip['n']}·직접 {manual['recovered']}/{manual['n']}"
        f"·시도 안 함 {none['recovered']}/{none['n']}"
    )
    rate = f" · {k9['rate']:.0%}" if n >= min_n else ""
    return f"{k9['n_recovered']}/{n} ({split}){rate}"


def _k9_verdict(analysis: Mapping[str, Any], short_n: int | None) -> str:
    """분모 0이면 측정 불가, MIN_K9_N 미만이면 판정 없이 보류(빈 결과 건수. 참가자 수 n과 구분)."""
    n = analysis["k9"]["n_empty"]
    if n == 0:
        return "측정 불가"
    if n < analysis["settings"]["min_k9_n"]:
        return f"보류 (빈 결과 {n}건)"
    return _verdict(analysis["decisions"]["k9_met"], short_n=short_n)


def _participant_rows(analysis: Mapping[str, Any] | None) -> list[list[str]]:
    if analysis is None:
        none = ["값 없음", _verdict(None)]
        return [
            [K1_LABEL, f"중앙값 ≥ {K1_TARGET:.0%}", *none],
            [K2_LABEL, f"서비스 ≥ {K2_TARGET:.0%}이고 기존 방식보다 높음", *none],
            [K3_LABEL, f"중앙값 ≤ {K3_TARGET}", *none],
            [K9_LABEL, f"≥ {K9_TARGET:.0%} (빈 결과 {MIN_K9_N}건 이상)", *none],
            ["만족도 (서비스 과제)", "평균 ≥ X_s", *none],
            ["SUS (K4 사용성)", "평균 ≥ X_sus", *none],
        ]
    pd, st, k2 = analysis["decisions"], analysis["settings"], analysis["k2"]
    pending = _k2_pending(analysis)
    short_n = None if pd["min_participants_met"] else analysis["n"]
    # 과제를 하나 빼면 서비스·기존 K2가 서로 다른 참가자에서 나온다. 도구마다 인원을 적는다.
    service, existing = k2["script"]["b"], k2["script"]["a"]
    k2_cell = (
        "판정 스크립트 미실행"
        if pending
        else f"서비스 {_cell_n(service, _pct)} · 기존 {_cell_n(existing, _pct)}"
    )
    return [
        [
            K1_LABEL,
            f"중앙값 ≥ {st['k1_target']:.0%}",
            _cell(analysis["k1"]["reduction"], _pct, key="median"),
            _verdict(pd["k1_met"], short_n=short_n),
        ],
        [
            K2_LABEL,
            f"서비스 ≥ {st['k2_target']:.0%}이고 기존 방식보다 높음",
            k2_cell,
            _verdict(
                pd["k2_met"], pending="과제 목적지 역 미정" if pending else None, short_n=short_n
            ),
        ],
        [
            K3_LABEL,
            f"중앙값 ≤ {st['k3_target']}",
            _k3_cell(analysis["k3"]),
            _verdict(pd["k3_met"], short_n=short_n),
        ],
        [
            K9_LABEL,
            f"≥ {st['k9_target']:.0%} (빈 결과 {st['min_k9_n']}건 이상)",
            _k9_cell(analysis["k9"], st["min_k9_n"]),
            _k9_verdict(analysis, short_n),
        ],
        [
            "만족도 (서비스 과제)",
            f"평균 ≥ {_threshold('X_s', st['satisfaction_min'])}",
            _cell(analysis["satisfaction"]["service"], _plain2, "점"),
            _verdict(
                pd["satisfaction_met"],
                pending=_UNSET if st["satisfaction_min"] is None else None,
                short_n=short_n,
            ),
        ],
        [
            "SUS (K4 사용성)",
            f"평균 ≥ {_threshold('X_sus', st['sus_min'])}",
            _cell(analysis["sus"], _plain1, "점"),
            _verdict(
                pd["sus_met"], pending=_UNSET if st["sus_min"] is None else None, short_n=short_n
            ),
        ],
    ]


def _decision_rows(summary: Mapping[str, Any], analysis: Mapping[str, Any] | None) -> list[str]:
    rone, d = summary["rone"], summary["decisions"]
    margin = summary["settings"]["kpi1_margin_man"]
    rows = [
        [
            "KPI 1 월 추정 주거비(가장 싼 기준선 대비)",
            f"차이 평균 95% CI 상한 ≤ X1 = {margin}만원/월",
            _cell(rone["cheapest"]["kpi1"], _signed1, "만원"),
            _verdict(d["kpi1_within_margin"]),
        ]
    ]
    for b in BASELINES:
        rows.append(
            [
                f"KPI 2 {LABELS[b]}",
                "차이 평균 95% CI 상한 < 0분",
                _cell(rone[b]["kpi2"], _signed1, "분"),
                _verdict(d["kpi2_improved"][b]),
            ]
        )
    for b in BASELINES:
        rows.append(
            [
                f"조건 충족률 {LABELS[b]}",
                "헤드라인(통근 제외) 차이 평균 95% CI 하한 > 0",
                _cell(rone[b]["cond_rate"], _pp, "%p"),
                _verdict(d["cond_rate_improved"][b]),
            ]
        )
    rows += _participant_rows(analysis)
    empty = d["baseline_empty"]
    lines = [
        "## 0. 판정 요약 (계획서 2.6·4장, 사전 등록)",
        "",
        "결과 칸은 평균(K1은 중앙값) [95% 신뢰구간]이다. 판정은 결과 파일의 `decisions`를 그대로"
        " 옮겼다. 시뮬레이션 판정은 기준선 ①~④만 본다(보조 기준선과 상위 5 보조표는 2장).",
        "",
        *_table(["지표", "성공 기준", "결과", "판정"], rows),
        "",
        f"- 엔진 빈 추천: {summary['engine_empty']}명 / {summary['n_personas']}명"
        f" ({d['engine_empty_share']:.0%}). 빈 추천은 지배 비율·조건 충족률에서 실패로 센다."
        " KPI 1·2 판정은 추천이 나온 페르소나만 본다.",
        "- 기준선 빈 결과(엔진이 지지 않은 것으로 센다): "
        + ", ".join(f"{LABELS[b][0]} {empty[b]}명" for b in BASELINES),
        "- 지배 비율은 판정 없이 보고한다(2장).",
    ]
    if analysis is not None:
        met = analysis["decisions"]["min_participants_met"]
        lines.append(
            f"- 참가자 {analysis['n']}명(계획 {MIN_PARTICIPANTS}명 이상):"
            f" {'충족' if met else '미달 — 그대로 보고한다'}."
        )
    return lines


# ── 1. 실행 정보 ─────────────────────────────────────────────


def _run_info(summary: Mapping[str, Any]) -> list[str]:
    s = summary["settings"]
    data = summary.get("data", {})
    return [
        "## 1. 실행 정보",
        "",
        f"- 분할 `{s.get('split', '?')}` · 시드 `{s.get('seed', '?')}`"
        f" · 코드 커밋 `{s.get('git_sha', '?')}`",
        f"- 페르소나 {summary['n_personas']}명 · 부트스트랩 {s['n_boot']}회(시드 {s['boot_seed']})",
        f"- KPI 1 전환율(R-ONE 고정) {s['rate_pct']} · 기준월 {s['rate_month']}"
        f" · 민감도(법정 상한) {s['legal_cap_pct']}%",
        f"- 엔진 중요도 {s['weights']} · 예산 비율 하한 {s.get('min_budget_share', '?')}"
        f" · 기준선 ④ 속도 {s.get('commute_proxy_kmh', '?')}km/h",
        "- 데이터: " + (", ".join(f"{k} `{v}`" for k, v in data.items()) or "기록 없음"),
    ]


# ── 2. 시뮬레이션 ────────────────────────────────────────────


def _aux(summary: Mapping[str, Any]) -> list[str]:
    """보조 기준선 ⑤⑥과 상위 5 보조표(#56 6a). 판정 없음."""
    aux, top = summary.get("aux_baselines"), summary.get("top5")
    if aux is None or top is None:
        return ["### 2.4 보조 기준선·상위 5 보조표", "", "이 결과 파일에는 없다(#57 이전 실행)."]
    aux_rows = [
        [
            LABELS[b],
            _cell(aux[b]["dominance"], _pct),
            _cell(aux[b]["kpi1"], _signed1),
            _cell(aux[b]["kpi2"], _signed1),
            _cell(aux[b]["cond_rate"], _pp),
            str(aux[b]["kpi1"]["n"]),
            str(aux[b]["empty"]),
        ]
        for b in AUX_BASELINES
    ]
    top_rows = [
        [
            name,
            _cell(top[key]["kpi1"], _plain1),
            _cell(top[key]["kpi2"], _plain1),
            str(top[key]["kpi1"]["n"]),
            str(top[key]["short"]),
            str(top[key]["empty"]),
        ]
        for key, name in TOP_NAMES.items()
    ]
    return [
        "### 2.4 보조 기준선 ⑤⑥ (판정 없음)",
        "",
        "PRD 11장의 월세 순·통근 순 비교를 헤드라인과 같은 틀(엔진 1위 − 기준선)에 더한 보조"
        " 기준선이다. 판정 없이 보고하고 0장 판정에 넣지 않는다. ⑥은 엔진의 통근 모델로 고르므로"
        " 순환 비교다(계획서 5장).",
        "",
        *_table(
            [
                "기준선",
                "지배 비율",
                "KPI 1 (만원/월)",
                "KPI 2 (분)",
                "조건 충족률 (%p)",
                "KPI 1·2 짝 수",
                "빈 기준선",
            ],
            aux_rows,
        ),
        "",
        "### 2.5 상위 5 보조표 (판정 없음)",
        "",
        "페르소나마다 목록의 KPI 1·2 평균을 낸 뒤 페르소나에 걸쳐 평균했다(차이가 아니라 값이다)."
        " 월세 순·통근 순 목록은 예산 안(중앙값)이고 통근 값·운임 거리가 있는 동만 담고,"
        " 최대 통근은 보지 않는다. 엔진 목록은 하드 필터를 통과한 동의 순위이고,"
        " 같은 규칙으로 통근 값·운임 거리가 없는 동은 뺐다."
        " 판정 없이 보고한다.",
        "",
        *_table(
            [
                "목록",
                "KPI 1 평균 (만원/월)",
                "KPI 2 평균 (분)",
                "페르소나 수",
                "5개 미만 목록",
                "빈 목록",
            ],
            top_rows,
        ),
    ]


def _simulation(summary: Mapping[str, Any]) -> list[str]:
    rone, cap, nonempty = summary["rone"], summary["legal_cap"], summary["baseline_nonempty"]
    empty = summary["decisions"]["baseline_empty"]
    main_rows = [
        [
            LABELS[b],
            _cell(rone[b]["dominance"], _pct),
            _cell(rone[b]["kpi1"], _signed1),
            _cell(rone[b]["kpi2"], _signed1),
            _cell(rone[b]["cond_rate"], _pp),
            _cell(rone[b]["cond_rate_with_commute"], _pp),
            str(rone[b]["kpi1"]["n"]),
            str(empty[b]),
        ]
        for b in BASELINES
    ]
    main_rows += [
        ["네 기준선 모두", _cell(rone["all"]["dominance"], _pct), "—", "—", "—", "—", "—", "—"],
        [
            "가장 싼 기준선",
            "—",
            _cell(rone["cheapest"]["kpi1"], _signed1),
            "—",
            "—",
            "—",
            str(rone["cheapest"]["kpi1"]["n"]),
            "—",
        ],
    ]
    cap_rows = [
        [LABELS[b], _cell(cap[b]["dominance"], _pct), _cell(cap[b]["kpi1"], _signed1)]
        for b in BASELINES
    ] + [
        ["네 기준선 모두", _cell(cap["all"]["dominance"], _pct), "—"],
        ["가장 싼 기준선", "—", _cell(cap["cheapest"]["kpi1"], _signed1)],
    ]
    nonempty_rows = [
        [
            LABELS[b],
            str(nonempty[b]["dominance"]["n"]),
            _cell(nonempty[b]["dominance"], _pct),
            _cell(nonempty[b]["cond_rate"], _pp),
        ]
        for b in BASELINES
    ]
    return [
        "## 2. 시뮬레이션 (KPI 1·2, 조건 충족률)",
        "",
        "엔진이 의도대로 동작하는지 확인하는 결과이고 효과 입증이 아니다(D6, 계획서 5장).",
        "차이는 모두 엔진 − 기준선이고, 칸은 평균 [95% 신뢰구간]이다.",
        "",
        "### 2.1 기준 시나리오(R-ONE 고정 전환율)",
        "",
        *_table(
            [
                "기준선",
                "지배 비율",
                "KPI 1 (만원/월)",
                "KPI 2 (분)",
                "조건 충족률 헤드라인 (%p)",
                "조건 충족률 보조 4조건 (%p)",
                "KPI 1·2 짝 수",
                "빈 기준선",
            ],
            main_rows,
        ),
        "",
        "### 2.2 민감도: 법정 상한 전환율(부록)",
        "",
        *_table(["기준선", "지배 비율", "KPI 1 (만원/월)"], cap_rows),
        "",
        "### 2.3 민감도: 빈 기준선 제외",
        "",
        *_table(["기준선", "페르소나 수", "지배 비율", "조건 충족률 헤드라인 (%p)"], nonempty_rows),
        "",
        *_aux(summary),
    ]


# ── 3. 참가자 ───────────────────────────────────────────────


def _median_pct(v: float | None) -> str:
    return "값 없음" if v is None else f"{v:.0%}"


def _k2_lines(analysis: Mapping[str, Any]) -> list[str]:
    k2 = analysis["k2"]
    pending = _k2_pending(analysis)
    rows = [
        [
            name,
            "미실행" if pending else _cell(k2["script"][t], _pct),
            _cell(k2["self"][t], _pct),
        ]
        for t, name in TOOL_NAMES.items()
    ]
    disagree = k2["disagree"]
    counts = k2["valid_dongs"]
    st = analysis["settings"]
    period = st.get("k2_rent_period")  # 이 값이 생기기 전 분석에는 없다
    return [
        "### 3.3 K2 과제 성공률",
        "",
        "과제마다 분모는 후보 3칸이고, 못 고른 칸과 빈 결과는 실패다. 판정 스크립트는 그 동의"
        " 보증금·월세 중앙값(12개월)이 둘 다 예산 안이고 통근 모델(S2) ≤ 최대 통근이면 유효로 본다."
        " 참가자 판정은 같은 분모로 따로 낸다. 통근 판정은 우리 통근 모델이라"
        " 순환 평가다(계획서 5장).",
        "",
        *_table(["도구", "판정 스크립트", "참가자 판정"], rows),
        "",
        "- 두 판정이 다른 비율(둘 다 있는 고른 칸 기준): "
        + (
            "판정 스크립트 미실행"
            if _k2_pending(analysis)
            else "값 없음(비교할 칸 0개)"
            if disagree["share"] is None
            else f"{disagree['share']:.0%} (칸 {disagree['n']}개)"
        ),
        "- 과제별 유효 동 수: "
        + (
            "판정 스크립트 미실행"
            if counts is None
            else ", ".join(f"{t} {n}곳" for t, n in counts.items())
        ),
        f"- 유효 동이 {st['min_valid_dongs']}곳 미만이라 뺀 과제: "
        + ("판정 스크립트 미실행" if counts is None else ", ".join(k2["excluded_tasks"]) or "없음"),
        "- 판정 스크립트가 쓴 월세 통계 기간: "
        + (
            "판정 스크립트 미실행"
            if counts is None
            else "기록 없음"
            if period is None
            else f"{period[0]} ~ {period[1]}"
        ),
    ]


def _k3_k9_lines(analysis: Mapping[str, Any]) -> list[str]:
    k3, k9 = analysis["k3"], analysis["k9"]
    chip, manual, none = (k9["by_path"][path] for path in K9_PATHS)
    return [
        "### 3.5 K3 사용한 앱 수",
        "",
        f"서비스 과제의 사용한 앱 수 중앙값은 {k3['b_median']:g}개(기준 중앙값 ≤"
        f" {analysis['settings']['k3_target']}), 기존 방식은 {k3['a_median']:g}개이고,"
        f" 서비스 과제 중 앱이 1개였던 과제는 {k3['b_one_share']:.0%}다."
        " 진행자가 관찰해 센 값이다(녹화 없음)."
        " 기존 방식은 부동산 앱과 지도 앱 두 가지를 안내받으므로,"
        " 두 도구의 차이 일부는 과제 안내에서 나온다.",
        "",
        "### 3.6 K9 빈 결과 회복률",
        "",
        f"빈 결과 화면이 뜬 서비스 과제 {k9['n_empty']}건 가운데 조건을 넓혀 후보를 1곳 이상 얻은"
        f" 과제는 {k9['n_recovered']}건이다. 경로별로는 완화 칩 {chip['n']}건 중"
        f" {chip['recovered']}건, 직접 조정 {manual['n']}건 중 {manual['recovered']}건"
        f"('조건 바꾸기'로 직접), 시도 안 함 {none['n']}건(조건을 바꿔 보지 않고 끝난 과제,"
        " 시간 초과·포기 포함)이다. 시도 안 함은 분모에 들고 회복하지 못한 것으로 센다."
        f" 분모가 {analysis['settings']['min_k9_n']}건 미만이면"
        " k/n만 싣고 판정하지 않는다.",
        "",
        "- K9는 서비스에만 있는 지표라 기존 방식과 비교가 없다.",
        "- 완화 칩은 후보가 늘어날 때만 뜨므로 칩 경로의 회복은 구조적으로 거의 확실하다."
        " 그래서 칩과 직접 조정을 나눠 싣는다.",
        "- K9 회복은 K2 성공이 아니다. 넓힌 조건의 후보는 과제의 조건 밖일 수 있다."
        " 후보 3곳을 골랐는지는 K1·K2가 본다.",
    ]


def _participants(analysis: Mapping[str, Any] | None) -> list[str]:
    head = ["## 3. 참가자 테스트 (K1, K2, K3, K9, 만족도, K4 SUS)", ""]
    if analysis is None:
        return head + [
            "참가자 원자료가 아직 없다. 참가자 테스트를 마친 뒤 다시 만든다(계획서 3장)."
        ]
    o, k1 = analysis["orders"], analysis["k1"]
    order_rows = [
        [
            str(n),
            "-".join(ORDERS[n][0]),
            "-".join(ORDERS[n][1]),
            str(o["counts"][str(n)]),
            _median_pct(o["k1_by_order"][str(n)]),
        ]
        for n in ORDERS
    ]
    tool_rows = [
        [name, f"{k1['minutes'][t]:.1f}분", _cell(k1["completed"][t], _pct)]
        for t, name in TOOL_NAMES.items()
    ]
    sat = analysis["satisfaction"]
    limit = analysis["settings"]["task_limit_min"]
    return head + [
        f"참가자 {analysis['n']}명이다. 참가자가 적어 구간이 넓고 설명적 결과로 보고한다."
        " 도구 A = 기존 방식(부동산 앱 + 지도 앱), B = 우리 서비스. 과제의 끝은 후보 동네 3곳이고"
        f" 시간 제한은 {limit:g}분이다.",
        "",
        "### 3.1 과제·도구 짝과 순서 상쇄",
        "",
        "참가자마다 두 도구를 모두 쓰고 차이를 참가자 안에서 짝짓는다. 순서 4가지를 번호대로 돌려"
        " 과제와 순서의 효과를 상쇄한다. 순서별 값은 설명용이다(판정에 쓰지 않는다).",
        "",
        *_table(["순서", "첫 과제", "둘째 과제", "참가자 수", "K1 단축률 중앙값"], order_rows),
        "",
        f"- 순서별 참가자 수가 같은가: {'예' if o['balanced'] else '아니오'}",
        f"- 서비스를 먼저 쓴 순서(2·4)의 K1 단축률 중앙값 {_median_pct(o['k1_service_first'])},"
        f" 나중에 쓴 순서(1·3) {_median_pct(o['k1_service_second'])}",
        "- 번호대로의 순서와 다르게 진행한 참가자: " + (", ".join(o["deviations"]) or "없음"),
        "",
        "### 3.2 K1 탐색 시간",
        "",
        "참가자별 단축률(1 − 서비스 시간 ÷ 기존 방식 시간)의 중앙값 [부트스트랩 95% 구간, 부록]: "
        + _cell(k1["reduction"], _pct, key="median"),
        f"{limit:g}분 안에 3곳을 다 고르지 못한 과제는 {limit:g}분으로 센다.",
        "",
        *_table(["도구", "시간 중앙값", f"{limit:g}분 안 완료율"], tool_rows),
        "",
        *_k2_lines(analysis),
        "",
        "### 3.4 만족도·K4 SUS",
        "",
        *_table(
            ["항목", "평균 [95% CI]"],
            [
                ["만족도: 우리 서비스", _cell(sat["service"], _plain2, "점")],
                ["만족도: 기존 방식", _cell(sat["existing"], _plain2, "점")],
                ["만족도 차이(서비스 − 기존)", _cell(sat["diff"], _signed1, "점")],
                ["SUS(표준 채점, 0~100)", _cell(analysis["sus"], _plain1, "점")],
            ],
        ),
        "",
        *_k3_k9_lines(analysis),
    ]


# ── 4. 통근 외부 정답 ────────────────────────────────────────


def _commute(analysis: Mapping[str, Any] | None) -> list[str]:
    head = [
        "## 4. 통근 외부 정답 (K5, 참가자 자기 보고, 계획서 3.3)",
        "",
        "오차 = 통근 모델(집 행정동 대표점 → 평소 가는 역) − 참가자 자기 보고(분)."
        " 치우침은 오차 평균,"
        " 평균절대오차는 |오차|의 평균이다. ±5분 이내는 |오차| ≤ 5분인 비율이다."
        " 오차 통계만 싣고 참가자별 값은 남기지 않는다."
        " 카카오맵 대조는 하지 않는다(D6). 판정 없이 보고한다.",
        "",
        "PRD 8장 K5 목표(참고, 판정 없음): MAE 5분 이하, ±5분 이내 80% 이상.",
        "",
    ]
    if analysis is None:
        return head + ["참가자 원자료가 아직 없다."]
    check = analysis["commute_check"]
    if check["n_reported"] == 0:
        return head + ["통근을 적은 참가자가 없다."]

    def num(g: Mapping[str, Any], key: str, fmt: Num) -> str:
        if g.get(key) is not None:
            return fmt(g[key])
        if not g["n"]:
            return "값 없음"
        return "숨김" if check.get("subgroups_suppressed") else f"{MIN_GROUP}명 미만"

    names = {"all": "전체", "subway_only": "버스 안 씀", "bus": "버스 씀(모델은 지하철+도보만)"}
    rows = [
        [
            label,
            str(g["n"]),
            num(g, "bias", _signed1),
            num(g, "mae", _plain1),
            num(g, "within", _pct),
        ]
        for key, label in names.items()
        for g in [check[key]]
    ]
    return head + [
        *_table(["참가자", "n", "치우침(분)", "평균절대오차(분)", "±5분 이내"], rows),
        "",
        f"- 통근을 적은 참가자 {check['n_reported']}명 가운데 모델이 값을 내지 못한 참가자"
        f" {check['n_no_model']}명은 오차 통계에서 뺐다. {MIN_GROUP}명 미만인 묶음은"
        " 한 사람의 값이 드러나지 않게 통계를 싣지 않는다. 버스 묶음 하나라도"
        f" {MIN_GROUP}명 미만이면 두 버스 묶음을 모두 숨긴다(전체와 다른 묶음에서 뺄셈으로"
        " 복원되지 않게).",
    ]


# ── 5. 계획서와 달라진 점 ─────────────────────────────────────


def _participant_changes(analysis: Mapping[str, Any]) -> list[str]:
    found = []
    n = analysis["n"]
    if n < MIN_PARTICIPANTS:
        found.append(
            f"참가자가 {n}명이다(계획 {MIN_PARTICIPANTS}명 이상, PRD 11장 8~12명)."
            f" {MIN_PARTICIPANTS}명보다 {MIN_PARTICIPANTS - n}명 적다."
        )
    o = analysis["orders"]
    # 번호대로 돌린 결과의 불균형(9명이면 3/2/2/2)은 계획서대로라 올리지 않는다
    if o["counts"] != o["rotation_counts"]:
        counts = ", ".join(f"순서 {k} {v}명" for k, v in o["counts"].items())
        found.append(f"순서 4가지의 참가자 수가 번호대로 돌린 수와 다르다({counts}).")
    if o["deviations"]:
        found.append(
            "번호대로의 순서(계획서 3.1)와 다른 순서로 진행한 참가자: " + ", ".join(o["deviations"])
        )
    k2 = analysis["k2"]
    if _k2_pending(analysis):
        found.append(
            "과제 목적지 역(`protocol.TASKS`)을 정하지 않아 K2 판정 스크립트를 돌리지 않았다."
            " K2 판정을 보류하고 참가자 판정만 실었다(계획서 3.3·7장)."
        )
    elif k2["excluded_tasks"]:
        dongs = ", ".join(f"{t}({k2['valid_dongs'][t]}곳)" for t in k2["excluded_tasks"])
        found.append(
            f"유효 동이 {analysis['settings']['min_valid_dongs']}곳 미만이라 K2에서 뺀 과제:"
            f" {dongs}(#56 3행)."
        )
    if analysis["commute_check"].get("subgroups_suppressed"):
        found.append(
            f"버스 이용 여부별 통근 오차(계획서 3.3)를 싣지 않았다. 한 묶음이 {MIN_GROUP}명"
            " 미만이라 공개하면 뺄셈으로 개인 값이 드러난다. 전체 통계만 실었다."
        )
    st = analysis["settings"]
    if st["satisfaction_min"] is None:
        found.append("X_s(만족도 기준)를 정하지 않아 만족도 판정을 보류했다(계획서 4장·7장).")
    if st["sus_min"] is None:
        found.append("X_sus(SUS 기준)를 정하지 않아 SUS 판정을 보류했다(계획서 4장·7장).")
    return found


def _auto_changes(summary: Mapping[str, Any], analysis: Mapping[str, Any] | None) -> list[str]:
    s = summary["settings"]
    found = []
    split = s.get("split")
    if split == "synthetic":
        found.append("합성 데이터 예시다. 실제 실행 결과가 아니다.")
    elif split != "heldout":
        found.append(f"검증용(heldout)이 아닌 `{split}` 실행 결과다(계획서 2.2).")
    sha = str(s.get("git_sha", ""))
    if sha.endswith("-dirty"):
        found.append(f"커밋하지 않은 변경이 있는 코드로 돌렸다(`{sha}`).")
    if analysis is None:
        found.append(f"참가자 테스트 결과가 없다(계획서 3장, PRD 11장 {MIN_PARTICIPANTS}~12명).")
        return found
    return found + _participant_changes(analysis)


def _changes(
    summary: Mapping[str, Any], analysis: Mapping[str, Any] | None, team: str | None
) -> list[str]:
    auto = _auto_changes(summary, analysis)
    return [
        "## 5. 계획서와 달라진 점",
        "",
        "### 5.1 코드가 찾은 것",
        "",
        *([f"- {item}" for item in auto] or ["- 없음"]),
        "",
        "### 5.2 팀이 적은 것",
        "",
        team.strip() if team and team.strip() else TEAM_PLACEHOLDER,
    ]


def render(
    summary: Mapping[str, Any],
    analysis: Mapping[str, Any] | None,
    *,
    synthetic: bool,
    changes: str | None = None,
) -> str:
    """보고서 Markdown. synthetic이면 맨 위에 BANNER를 단다."""
    head = ["# S8b KPI 결과 보고서", ""]
    if synthetic:
        head += [
            f"> **{BANNER}.** 난수로 만든 가짜 페르소나·참가자로 보고서 형식만 보인다."
            " 기준값(X1·X_s)도 예시용 가짜 값이다. 이 수치를 인용하지 않는다.",
            "",
        ]
    head += [
        "*계획서: [kpi-protocol.md](kpi-protocol.md)(사전 등록) · 생성:"
        " `uv run python -m sari.eval.run report` · 시뮬레이션 결과는 엔진 동작 확인이고"
        " 효과 입증이 아니다(D6).*",
        "",
    ]
    sections = [
        _decision_rows(summary, analysis),
        _run_info(summary),
        _simulation(summary),
        _participants(analysis),
        _commute(analysis),
        _changes(summary, analysis, changes),
        [
            "## 6. 차트",
            "",
            "보고서와 같은 이름의 `.charts.json`에 Vega-Lite 명세가 있다"
            "(`simulation`: 지배 비율·KPI 1·2·조건 충족률 차이, `participants`: K1 단축률·K2 과제"
            " 성공률·만족도·SUS, 각각 `light`·`dark`). 표 보기는 이 보고서의 표다.",
        ],
    ]
    body = [line for section in sections for line in [*section, ""]]
    return "\n".join(head + body).rstrip("\n") + "\n"
