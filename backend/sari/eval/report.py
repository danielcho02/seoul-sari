"""S8b 결과 보고서(docs/eval/kpi-report.md) 렌더링.

시뮬레이션 summary.json(kpi.summarize)과 참가자 분석(participant_kpi.analyze)을 받아
Markdown 한 편을 만든다. 판정은 다시 계산하지 않고 두 결과에 들어 있는 decisions
(계획서 2.6·4장 규칙을 코드로 적용한 값)를 그대로 옮긴다. 목표에 못 미쳐도, 값이 없어도
그대로 적는다. 계획서와 달라진 점 가운데 코드가 알 수 있는 것(참가자 수 부족, 순서 어긋남,
미정 기준값, 검증용이 아닌 실행, 커밋 안 한 코드)은 자동으로 올리고, 나머지는 팀이 적은
글을 붙인다.
"""

from collections.abc import Callable, Mapping
from typing import Any

from sari.eval.baselines import BASELINES, LABELS
from sari.eval.charts import CONDITION_LABELS
from sari.eval.participant_kpi import MIN_GROUP, MIN_PARTICIPANTS
from sari.eval.participants import ORDERS

BANNER = "합성 데이터 예시 — 실제 결과 아님"
TEAM_PLACEHOLDER = (
    "(팀이 적는다: 병합 뒤 바꾼 `protocol.py`·계획서 값, 검증용 재실행과 그 이유, 과제 문구 변경,"
    " 중단한 참가자 수, 그 밖에 계획서대로 하지 않은 것)"
)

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


def _cell(stat: Mapping[str, Any] | None, num: Num, unit: str = "") -> str:
    """평균[단위] [하한, 상한]. 값이 없으면 "값 없음"."""
    if stat is None or stat.get("mean") is None:
        return "값 없음"
    lo, hi = stat["ci"]
    return f"{num(stat['mean'])}{unit} [{num(lo)}, {num(hi)}]"


def _verdict(value: bool | None, *, pending: bool = False) -> str:
    if value is True:
        return "충족"
    if value is False:
        return "미충족"
    return "보류(기준값 미정)" if pending else "판정 불가(값 없음)"


def _threshold(name: str, value: float | None) -> str:
    return f"{name} 미정" if value is None else f"{name} = {value}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


# ── 0. 판정 요약 ─────────────────────────────────────────────


def _decision_rows(summary: Mapping[str, Any], analysis: Mapping[str, Any] | None) -> list[str]:
    rone, d = summary["rone"], summary["decisions"]
    margin = summary["settings"]["kpi1_margin_man"]
    rows = [
        [
            "KPI 1 월 실질 주거비(가장 싼 기준선 대비)",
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
                f"KPI 3 {LABELS[b]}",
                "헤드라인(통근 제외) 차이 평균 95% CI 하한 > 0",
                _cell(rone[b]["kpi3"], _pp, "%p"),
                _verdict(d["kpi3_improved"][b]),
            ]
        )
    if analysis is None:
        rows += [
            [
                "KPI 4 탐색시간(기존 − 서비스)",
                "차이 평균 95% CI 하한 > 0분",
                "값 없음",
                _verdict(None),
            ],
            ["만족도 (서비스 과제)", "평균 ≥ X_s", "값 없음", _verdict(None)],
            ["SUS", "평균 ≥ X_sus", "값 없음", _verdict(None)],
        ]
    else:
        pd, st = analysis["decisions"], analysis["settings"]
        rows += [
            [
                "KPI 4 탐색시간(기존 − 서비스)",
                "차이 평균 95% CI 하한 > 0분",
                _cell(analysis["kpi4"], _signed1, "분"),
                _verdict(pd["kpi4_improved"]),
            ],
            [
                "만족도 (서비스 과제)",
                f"평균 ≥ {_threshold('X_s', st['satisfaction_min'])}",
                _cell(analysis["satisfaction"]["service"], _plain2, "점"),
                _verdict(pd["satisfaction_met"], pending=st["satisfaction_min"] is None),
            ],
            [
                "SUS",
                f"평균 ≥ {_threshold('X_sus', st['sus_min'])}",
                _cell(analysis["sus"], _plain1, "점"),
                _verdict(pd["sus_met"], pending=st["sus_min"] is None),
            ],
        ]
    empty = d["baseline_empty"]
    lines = [
        "## 0. 판정 요약 (계획서 2.6·4장, 사전 등록)",
        "",
        "결과 칸은 평균 [95% 신뢰구간]이다. 판정은 결과 파일의 `decisions`를 그대로 옮겼다.",
        "",
        *_table(["지표", "성공 기준", "결과", "판정"], rows),
        "",
        f"- 엔진 빈 추천: {summary['engine_empty']}명 / {summary['n_personas']}명"
        f" ({d['engine_empty_share']:.0%}). 빈 추천은 지배 비율·KPI 3에서 실패로 센다."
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


def _simulation(summary: Mapping[str, Any]) -> list[str]:
    rone, cap, nonempty = summary["rone"], summary["legal_cap"], summary["baseline_nonempty"]
    empty = summary["decisions"]["baseline_empty"]
    main_rows = [
        [
            LABELS[b],
            _cell(rone[b]["dominance"], _pct),
            _cell(rone[b]["kpi1"], _signed1),
            _cell(rone[b]["kpi2"], _signed1),
            _cell(rone[b]["kpi3"], _pp),
            _cell(rone[b]["kpi3_with_commute"], _pp),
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
            _cell(nonempty[b]["kpi3"], _pp),
        ]
        for b in BASELINES
    ]
    return [
        "## 2. 시뮬레이션 (KPI 1~3)",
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
                "KPI 3 헤드라인 (%p)",
                "KPI 3 보조 4조건 (%p)",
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
        *_table(["기준선", "페르소나 수", "지배 비율", "KPI 3 헤드라인 (%p)"], nonempty_rows),
    ]


# ── 3. 참가자 ───────────────────────────────────────────────


def _participants(summary: Mapping[str, Any], analysis: Mapping[str, Any] | None) -> list[str]:
    head = ["## 3. 참가자 테스트 (KPI 4, 만족도, SUS, KPI 3 판정)", ""]
    if analysis is None:
        return head + [
            "참가자 원자료가 아직 없다. 참가자 테스트를 마친 뒤 다시 만든다(계획서 3장)."
        ]
    o = analysis["orders"]
    order_rows = [
        [
            str(n),
            "-".join(ORDERS[n][0]),
            "-".join(ORDERS[n][1]),
            str(o["counts"][str(n)]),
            "값 없음" if (m := o["kpi4_by_order"][str(n)]) is None else f"{m:+.1f}분",
        ]
        for n in ORDERS
    ]

    def mean_or_none(v: float | None) -> str:
        return "값 없음" if v is None else f"{v:+.1f}분"

    sat = analysis["satisfaction"]
    engine_conditions = summary.get("engine_conditions", {})
    judged_rows = [
        [
            label,
            _cell(analysis["kpi3_judged"][c], _pct),
            _cell(engine_conditions.get(c), _pct),
        ]
        for c, label in CONDITION_LABELS.items()
    ]
    return head + [
        f"참가자 {analysis['n']}명이다. 참가자가 적어 구간이 넓고 설명적 결과로 보고한다."
        " 도구 A = 기존 방식(부동산 앱 + 지도 앱), B = 우리 서비스.",
        "",
        "### 3.1 과제·도구 짝과 순서 상쇄",
        "",
        "참가자마다 두 도구를 모두 쓰고 차이를 참가자 안에서 짝짓는다. 순서 4가지를 번호대로 돌려"
        " 과제와 순서의 효과를 상쇄한다. 순서별 값은 설명용이다(판정에 쓰지 않는다).",
        "",
        *_table(["순서", "첫 과제", "둘째 과제", "참가자 수", "KPI 4 평균"], order_rows),
        "",
        f"- 순서별 참가자 수가 같은가: {'예' if o['balanced'] else '아니오'}",
        f"- 서비스를 먼저 쓴 순서(2·4)의 KPI 4 평균 {mean_or_none(o['kpi4_service_first'])},"
        f" 나중에 쓴 순서(1·3) {mean_or_none(o['kpi4_service_second'])}",
        "- 번호대로의 순서와 다르게 진행한 참가자: " + (", ".join(o["deviations"]) or "없음"),
        "",
        "### 3.2 KPI 4 탐색시간",
        "",
        "기존 방식 − 우리 서비스(분, 양수면 서비스가 빠르다): "
        + _cell(analysis["kpi4"], _signed1, "분"),
        "",
        "### 3.3 만족도·SUS",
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
        "### 3.4 KPI 3: 참가자 판정과 시뮬레이션",
        "",
        "참가자가 서비스 1위가 조건에 맞는다고 한 비율과, 시뮬레이션에서 엔진 1위가"
        " 그 조건을 충족한 비율(빈 추천은 미충족)을 나란히 둔다. 판정 없이 보고한다."
        " 시뮬레이션의 통근 조건은 엔진 자신의 필터라 늘 충족에 가깝다(계획서 5장).",
        "",
        *_table(["조건", '참가자 "맞다" 비율', "시뮬레이션 엔진 1위 충족 비율"], judged_rows),
    ]


# ── 4. 통근 외부 정답 ────────────────────────────────────────


def _commute(analysis: Mapping[str, Any] | None) -> list[str]:
    head = [
        "## 4. 통근 외부 정답 (참가자 자기 보고, 계획서 3.3)",
        "",
        "오차 = 통근 모델(집 행정동 대표점 → 평소 가는 역) − 참가자 자기 보고(분)."
        " 치우침은 오차 평균,"
        " 평균절대오차는 |오차|의 평균이다. 오차 통계만 싣고 참가자별 값은 남기지 않는다."
        " 카카오맵 대조는 하지 않는다(D6). 판정 없이 보고한다.",
        "",
    ]
    if analysis is None:
        return head + ["참가자 원자료가 아직 없다."]
    check = analysis["commute_check"]
    if check["n_reported"] == 0:
        return head + ["통근을 적은 참가자가 없다."]

    def num(g: Mapping[str, Any], key: str, fmt: Num) -> str:
        if g[key] is not None:
            return fmt(g[key])
        if not g["n"]:
            return "값 없음"
        return "숨김" if check.get("subgroups_suppressed") else f"{MIN_GROUP}명 미만"

    names = {"all": "전체", "subway_only": "버스 안 씀", "bus": "버스 씀(모델은 지하철+도보만)"}
    rows = [
        [label, str(g["n"]), num(g, "bias", _signed1), num(g, "mae", _plain1)]
        for key, label in names.items()
        for g in [check[key]]
    ]
    return head + [
        *_table(["참가자", "n", "치우침(분)", "평균절대오차(분)"], rows),
        "",
        f"- 통근을 적은 참가자 {check['n_reported']}명 가운데 모델이 값을 내지 못한 참가자"
        f" {check['n_no_model']}명은 오차 통계에서 뺐다. {MIN_GROUP}명 미만인 묶음은"
        " 한 사람의 값이 드러나지 않게 통계를 싣지 않는다. 버스 묶음 하나라도"
        f" {MIN_GROUP}명 미만이면 두 버스 묶음을 모두 숨긴다(전체와 다른 묶음에서 뺄셈으로"
        " 복원되지 않게).",
    ]


# ── 5. 계획서와 달라진 점 ─────────────────────────────────────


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
        found.append("참가자 테스트 결과가 없다(계획서 3장, D6 팀 밖 5명 이상).")
        return found
    n = analysis["n"]
    if n < MIN_PARTICIPANTS:
        found.append(
            f"참가자가 {n}명이다(계획 {MIN_PARTICIPANTS}명 이상, 목표 8명)."
            f" {MIN_PARTICIPANTS}명보다 {MIN_PARTICIPANTS - n}명 적다."
        )
    o = analysis["orders"]
    # 번호대로 돌린 결과의 불균형(5명이면 2/1/1/1)은 계획서대로라 올리지 않는다
    if o["counts"] != o["rotation_counts"]:
        counts = ", ".join(f"순서 {k} {v}명" for k, v in o["counts"].items())
        found.append(f"순서 4가지의 참가자 수가 번호대로 돌린 수와 다르다({counts}).")
    if o["deviations"]:
        found.append(
            "번호대로의 순서(계획서 3.1)와 다른 순서로 진행한 참가자: " + ", ".join(o["deviations"])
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
            " 기준값(X1·X_s·X_sus)도 예시용 가짜 값이다. 이 수치를 인용하지 않는다.",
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
        _participants(summary, analysis),
        _commute(analysis),
        _changes(summary, analysis, changes),
        [
            "## 6. 차트",
            "",
            "보고서와 같은 이름의 `.charts.json`에 Vega-Lite 명세가 있다"
            "(`simulation`: 지배 비율·KPI 1~3 차이, `participants`: KPI 4·만족도·SUS·KPI 3 판정,"
            " 각각 `light`·`dark`). 표 보기는 이 보고서의 표다.",
        ],
    ]
    body = [line for section in sections for line in [*section, ""]]
    return "\n".join(head + body).rstrip("\n") + "\n"
