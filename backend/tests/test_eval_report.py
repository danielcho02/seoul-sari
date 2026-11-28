"""S8b 보고서: 합성 데이터만으로 시뮬레이션 표 + 참가자 분석 + 판정을 렌더링한다(실제 결과 아님)."""

import copy
import csv
import dataclasses
import io
import json
from pathlib import Path

import pytest

from sari.eval import protocol, run
from sari.eval.participant_kpi import analyze
from sari.eval.participants import COLUMNS, parse_participants, participant_rows
from sari.eval.report import BANNER, render
from sari.eval.synthetic import (
    EXAMPLE_SEED,
    synthetic_analysis,
    synthetic_participants,
    synthetic_results,
    synthetic_summary,
)

EXAMPLE = Path(__file__).resolve().parents[2] / "docs" / "eval" / "kpi-report.example.md"


@pytest.fixture(scope="module")
def summary():
    return synthetic_summary(3)


@pytest.fixture(scope="module")
def analysis():
    return synthetic_analysis(3)


# ── 합성 데이터 ─────────────────────────────────────────────


def test_synthetic_data_is_reproducible_by_seed():
    assert synthetic_results(3) == synthetic_results(3)
    assert synthetic_results(3) != synthetic_results(4)
    assert synthetic_participants(3) == synthetic_participants(3)
    assert synthetic_summary(3) == synthetic_summary(3)


def test_synthetic_summary_says_it_is_synthetic(summary):
    assert summary["settings"]["split"] == "synthetic"
    assert summary["settings"]["git_sha"] == "synthetic"
    assert summary["n_personas"] == 100
    assert summary["engine_empty"] > 0  # 빈 추천 처리도 보고서에 드러나게 섞는다


def test_synthetic_participants_pass_the_raw_data_validator():
    people = synthetic_participants(3)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COLUMNS)
    writer.writerows(participant_rows(people))

    assert parse_participants(buffer.getvalue()) == people
    assert {p.b_empty for p in people} == {True, False}  # K9 분모 안팎이 모두 있다
    assert [p.order for p in people] == [1, 2, 3, 4, 1, 2, 3, 4]


# ── 렌더링 ──────────────────────────────────────────────────


def test_a_synthetic_report_starts_with_the_banner(summary, analysis):
    text = render(summary, analysis, synthetic=True)

    head = text.splitlines()[:4]
    assert head[0].startswith("# ")
    assert any(BANNER in line for line in head)
    assert BANNER == "합성 데이터 예시 — 실제 결과 아님"


def test_a_real_report_has_no_banner(summary, analysis):
    assert BANNER not in render(summary, analysis, synthetic=False)


def test_the_report_has_every_section(summary, analysis):
    text = render(summary, analysis, synthetic=True)

    for heading in (
        "## 0. 판정 요약",
        "## 1. 실행 정보",
        "## 2. 시뮬레이션",
        "## 3. 참가자 테스트",
        "## 4. 통근 외부 정답",
        "## 5. 계획서와 달라진 점",
        "## 6. 차트",
    ):
        assert heading in text


def _verdict_row(text, label):
    return next(line for line in text.splitlines() if line.startswith(f"| {label} "))


def _verdict(text, label):
    """판정 칸(마지막 칸) 그대로. "충족"이 "미충족"의 일부로 맞지 않게 칸 전체를 비교한다."""
    return _verdict_row(text, label).strip("| ").split(" | ")[-1]


def test_simulation_decisions_are_rendered_from_the_summary(summary, analysis):
    s = copy.deepcopy(summary)
    s["decisions"]["kpi1_within_margin"] = True
    s["decisions"]["kpi2_improved"]["B1"] = False
    s["decisions"]["cond_rate_improved"]["B2"] = None

    text = render(s, analysis, synthetic=True)

    assert _verdict(text, "KPI 1") == "충족"
    assert "KPI 1 월 추정 주거비" in text
    assert _verdict(text, "KPI 2 ①") == "미충족"
    assert _verdict(text, "조건 충족률 ②") == "판정 불가(값 없음)"
    assert "KPI 3" not in text and "KPI 4" not in text  # PRD 8장 K 번호와 겹치는 옛 이름


def test_participant_decisions_and_pending_thresholds(summary, analysis):
    a = copy.deepcopy(analysis)
    a["decisions"] |= {
        "k1_met": True, "k2_met": False, "satisfaction_met": None, "sus_met": False,
    }  # fmt: skip
    a["settings"] |= {"satisfaction_min": None, "sus_min": 68.0}

    text = render(summary, a, synthetic=True)

    assert _verdict(text, "K1") == "충족"  # 합성 참가자는 8명(계획 인원)이다
    assert _verdict(text, "K2") == "미충족"
    assert _verdict(text, "만족도") == "보류(기준값 미정)"
    assert _verdict(text, "SUS") == "미충족"
    assert "X_s" in text.split("## 5. 계획서와 달라진 점")[1]  # 미정 기준값은 변경점으로 올린다


def _k9(n_empty, recovered, chip=(0, 0), none=(0, 0)):
    """by_path는 chip·none=(n, 회복 수)이고 나머지는 직접 조정이다."""
    manual = (n_empty - chip[0] - none[0], recovered - chip[1] - none[1])
    return {
        "n_empty": n_empty,
        "n_recovered": recovered,
        "rate": recovered / n_empty if n_empty else None,
        "by_path": {
            "chip": {"n": chip[0], "recovered": chip[1]},
            "manual": {"n": manual[0], "recovered": manual[1]},
            "none": {"n": none[0], "recovered": none[1]},
        },
    }


def test_k3_row_shows_both_medians_and_the_service_share_with_one_app(summary, analysis):
    a = copy.deepcopy(analysis)
    a["k3"] = {"n": 8, "a_median": 3.0, "b_median": 1.0, "b_one_share": 0.75}
    a["decisions"]["k3_met"] = True

    text = render(summary, a, synthetic=True)

    row = _verdict_row(text, "K3")
    assert "중앙값 ≤ 1" in row and "서비스 1개" in row and "기존 3개" in row and "75%" in row
    assert _verdict(text, "K3") == "충족"
    a["decisions"]["k3_met"] = False
    assert _verdict(render(summary, a, synthetic=True), "K3") == "미충족"


@pytest.mark.parametrize(
    ("k9", "met", "verdict", "cell"),
    [
        (_k9(0, 0), None, "측정 불가", "k/n 없음"),
        (
            _k9(3, 3, chip=(2, 2)),
            None,
            "보류 (빈 결과 3건)",
            "3/3 (칩 2/2·직접 1/1·시도 안 함 0/0)",
        ),
        (_k9(5, 4, none=(1, 0)), True, "충족", "4/5 (칩 0/0·직접 4/4·시도 안 함 0/1)"),
        (_k9(5, 3), False, "미충족", "3/5"),
    ],
)
def test_k9_row_shows_k_of_n_and_withholds_the_verdict_under_five(
    summary, analysis, k9, met, verdict, cell
):
    a = copy.deepcopy(analysis)
    a["k9"], a["decisions"]["k9_met"] = k9, met

    row = _verdict_row(render(summary, a, synthetic=True), "K9")

    cells = row.strip("| ").split(" | ")
    assert cell in row and "≥ 80%" in row
    assert cells[-1] == verdict
    assert ("%" in cells[2]) == (met is not None)  # 판정이 없으면 비율을 싣지 않는다


def test_k9_under_the_planned_participant_count_says_so(summary, analysis):
    a = copy.deepcopy(analysis)
    a["k9"], a["decisions"]["k9_met"] = _k9(5, 5), True
    a["decisions"] |= {"min_participants_met": False, "k3_met": True}
    a["n"] = 5

    text = render(summary, a, synthetic=True)

    assert _verdict(text, "K9") == "충족 (n=5, 계획 미달)"
    assert _verdict(text, "K3") == "충족 (n=5, 계획 미달)"


def test_k3_k9_section_reports_the_path_split_and_the_caveats(summary, analysis):
    a = copy.deepcopy(analysis)
    a["k9"], a["decisions"]["k9_met"] = _k9(6, 5, chip=(4, 4), none=(1, 0)), True

    section = render(summary, a, synthetic=True).split("### 3.5")[1].split("## 4.")[0]

    assert (
        "칩 4건 중 4건" in section
        and "직접 조정 1건 중 1건" in section
        and "시도 안 함 1건" in section
    )
    assert "비교가 없다" in section  # 서비스에만 있는 지표
    assert "구조적으로" in section  # 칩은 후보가 늘 때만 뜬다
    assert "K2 성공이 아니다" in section
    assert (
        "안내받으므로" in section
    )  # 기존 방식은 두 도구를 안내받는다(앱 수 하한을 단정하지 않는다)


def test_the_report_does_not_claim_the_old_way_always_uses_two_apps(summary):
    # a_apps=1도 원자료로 허용되므로, 기존 방식 중앙값이 1인 실제 분석으로 렌더링한다
    people = tuple(dataclasses.replace(p, a_apps=1) for p in synthetic_participants(3))
    a = analyze(
        people, {}, validity=None, valid_dongs=None, n_boot=10, seed=1,
        satisfaction_min=None, sus_min=None,
    )  # fmt: skip

    text = render(summary, a, synthetic=True)

    assert a["k3"]["a_median"] == 1.0
    assert "2 이상" not in text and "설계상" not in text


def test_k3_k9_rows_without_participants_are_unavailable(summary):
    text = render(summary, None, synthetic=True)

    assert _verdict(text, "K3") == "판정 불가(값 없음)"
    assert _verdict(text, "K9") == "판정 불가(값 없음)"


def test_the_k2_cell_shows_how_many_participants_each_tool_rate_uses(summary, analysis):
    # 과제 하나를 빼면 서비스·기존 K2가 서로 다른 참가자에서 나온다(4명 대 4명)
    a = copy.deepcopy(analysis)
    a["k2"]["script"]["b"]["n"], a["k2"]["script"]["a"]["n"] = 3, 4

    cell = _verdict_row(render(summary, a, synthetic=True), "K2").split(" | ")[2]

    assert cell.startswith("서비스 ") and " (n=3) · 기존 " in cell and cell.endswith(" (n=4)")

    a["k2"]["script"]["b"] = None  # 값이 없으면 인원도 붙이지 않는다
    cell = _verdict_row(render(summary, a, synthetic=True), "K2").split(" | ")[2]
    assert cell.startswith("서비스 값 없음 · 기존 ")


def test_when_every_task_is_left_out_the_report_does_not_say_the_script_never_ran(summary):
    from sari.eval import protocol
    from sari.eval.participant_kpi import analyze
    from sari.eval.synthetic import (
        synthetic_model_minutes,
        synthetic_participants,
        synthetic_validity,
    )

    people = synthetic_participants(20261103)
    a = analyze(
        people,
        synthetic_model_minutes(people, 20261103),
        validity=synthetic_validity(people, 20261103),
        valid_dongs={"T1": 3, "T2": 4},
        n_boot=50,
        seed=protocol.BOOT_SEED,
        satisfaction_min=None,
        sus_min=protocol.SUS_MIN,
    )

    section = render(summary, a, synthetic=True)
    assert "판정 스크립트 미실행" not in section  # 스크립트는 돌았고 과제가 모두 빠졌다
    assert "두 판정이 다른 비율(둘 다 있는 고른 칸 기준): 값 없음(비교할 칸 0개)" in section
    assert "과제별 유효 동 수: T1 3곳, T2 4곳" in section


def test_verdicts_under_the_planned_participant_count_say_so(summary, analysis):
    a = copy.deepcopy(analysis)
    a["n"] = 5
    a["decisions"] |= {
        "min_participants_met": False, "k1_met": True, "k2_met": False,
        "satisfaction_met": True, "sus_met": False,
    }  # fmt: skip

    text = render(summary, a, synthetic=True)

    assert _verdict(text, "K1") == "충족 (n=5, 계획 미달)"
    assert _verdict(text, "K2") == "미충족 (n=5, 계획 미달)"
    assert _verdict(text, "만족도") == "충족 (n=5, 계획 미달)"
    assert _verdict(text, "SUS") == "미충족 (n=5, 계획 미달)"
    assert "계획 미달" not in _verdict(text, "KPI 1")  # 시뮬레이션 판정은 그대로

    a["decisions"] |= {"k1_met": None, "sus_met": None}
    a["settings"]["sus_min"] = None
    text = render(summary, a, synthetic=True)
    assert _verdict(text, "K1") == "판정 불가(값 없음)"
    assert _verdict(text, "SUS") == "보류(기준값 미정)"


def test_the_k2_section_uses_the_settings_and_shows_the_rent_period(summary, analysis):
    a = copy.deepcopy(analysis)
    a["settings"] |= {"min_valid_dongs": 7, "k2_rent_period": ["2025-09-01", "2026-08-31"]}

    section = render(summary, a, synthetic=True).split("### 3.3")[1].split("### 3.4")[0]

    assert "유효 동이 7곳 미만이라 뺀 과제" in section
    assert "월세 통계 기간: 2025-09-01 ~ 2026-08-31" in section

    a["settings"]["k2_rent_period"] = None
    section = render(summary, a, synthetic=True).split("### 3.3")[1].split("### 3.4")[0]
    assert "월세 통계 기간: 기록 없음" in section


def test_numbers_are_rendered_with_their_ci(summary, analysis):
    text = render(summary, analysis, synthetic=True)
    k1 = analysis["k1"]["reduction"]

    assert f"{k1['median']:.0%} [{k1['ci'][0]:.0%}, {k1['ci'][1]:.0%}]" in text


def test_pending_script_judgement_keeps_k2_open_and_lists_it_as_a_change(summary, analysis):
    a = copy.deepcopy(analysis)
    a["k2"] |= {"script": {"a": None, "b": None}, "disagree": {"n": 0, "share": None}}
    a["k2"] |= {"valid_dongs": None}
    a["decisions"]["k2_met"] = None

    text = render(summary, a, synthetic=True)

    assert _verdict(text, "K2") == "보류(과제 목적지 역 미정)"  # 기준값(90%)은 정해져 있다
    assert (
        "곳 미만이라 뺀 과제: 판정 스크립트 미실행" in text
    )  # 계산하지 않은 제외를 "없음"이라 하지 않는다
    changes = text.split("### 5.1")[1].split("### 5.2")[0]
    assert "판정 스크립트" in changes and "목적지 역" in changes


def test_excluded_tasks_are_listed_as_a_change(summary, analysis):
    a = copy.deepcopy(analysis)
    a["k2"] |= {"excluded_tasks": ["T1"], "valid_dongs": {"T1": 3, "T2": 9}}

    changes = render(summary, a, synthetic=True).split("### 5.1")[1].split("### 5.2")[0]

    assert "T1" in changes and "5곳" in changes


def test_auxiliary_baselines_and_the_top5_table_carry_no_decision(summary, analysis):
    text = render(summary, analysis, synthetic=True)
    decisions = text.split("## 1.")[0]
    aux = text.split("### 2.4")[1].split("## 3.")[0]

    assert "⑤" not in decisions and "⑥" not in decisions  # 헤드라인 판정은 ①~④만
    assert "⑤ 예산 안 월세 최저 동" in aux and "⑥ 예산 안 통근 최단 동" in aux
    for row in ("| 엔진 상위 5 |", "| 월세 낮은 순 상위 5 |", "| 통근 짧은 순 상위 5 |"):
        assert row in aux
    assert "판정 없이" in aux


def test_a_negative_value_rounded_to_zero_is_not_written_as_minus_zero(summary):
    s = copy.deepcopy(summary)
    s["rone"]["B1"]["kpi2"] = {"n": 3, "mean": -0.04, "ci": [-0.04, 1.0]}

    assert "+0.0분 [+0.0, +1.0]" in render(s, None, synthetic=True)


def test_target_numbers_in_the_no_participant_rows_come_from_protocol(summary, monkeypatch):
    from sari.eval import report

    monkeypatch.setattr(report, "K1_TARGET", 0.6)
    monkeypatch.setattr(report, "K2_TARGET", 0.75)

    text = render(summary, None, synthetic=True)

    assert "중앙값 ≥ 60%" in text and "서비스 ≥ 75%이고" in text


def test_missing_participants_are_reported_not_hidden(summary):
    text = render(summary, None, synthetic=True)

    assert "참가자 원자료가 아직 없다" in text
    assert "참가자 테스트 결과가 없다" in text.split("## 5. 계획서와 달라진 점")[1]
    assert _verdict(text, "K1") == "판정 불가(값 없음)"
    assert _verdict(text, "K2") == "판정 불가(값 없음)"


def test_too_few_participants_and_off_rotation_orders_are_listed_as_changes(summary, analysis):
    a = copy.deepcopy(analysis)
    a["n"] = 4
    a["decisions"]["min_participants_met"] = False
    a["orders"] |= {"balanced": False, "deviations": ["P05"]}

    changes = render(summary, a, synthetic=True).split("## 5. 계획서와 달라진 점")[1]

    assert "4명" in changes and "8명" in changes
    assert "P05" in changes
    assert "순서" in changes


def test_a_tuning_or_dirty_run_is_listed_as_a_change(summary, analysis):
    s = copy.deepcopy(summary)
    s["settings"] |= {"split": "tuning", "git_sha": "abc-dirty"}

    changes = render(s, analysis, synthetic=False).split("## 5. 계획서와 달라진 점")[1]

    assert "검증용(heldout)이 아닌" in changes
    assert "-dirty" in changes


def test_team_written_changes_are_included(summary, analysis):
    text = render(summary, analysis, synthetic=True, changes="- 2026-11-20 X1을 5에서 6으로")

    assert "- 2026-11-20 X1을 5에서 6으로" in text.split("## 5. 계획서와 달라진 점")[1]
    assert "(팀이 적는다" in render(summary, analysis, synthetic=True)


def test_the_commute_section_shows_only_error_statistics(summary, analysis):
    section = render(summary, analysis, synthetic=True).split("## 4. 통근 외부 정답")[1]
    section = section.split("## 5.")[0]

    assert "평균절대오차" in section and "치우침" in section
    assert "P0" not in section  # 참가자별 값은 싣지 않는다
    assert "PRD 8장 K5 목표(참고, 판정 없음): MAE 5분 이하, ±5분 이내 80% 이상" in section


def test_same_seed_gives_the_same_report():
    assert render(synthetic_summary(5), synthetic_analysis(5), synthetic=True) == render(
        synthetic_summary(5), synthetic_analysis(5), synthetic=True
    )
    assert render(synthetic_summary(5), None, synthetic=True) != render(
        synthetic_summary(6), None, synthetic=True
    )


def test_the_committed_example_is_the_synthetic_report_of_the_example_seed():
    expected = render(
        synthetic_summary(EXAMPLE_SEED), synthetic_analysis(EXAMPLE_SEED), synthetic=True
    )

    assert EXAMPLE.read_text(encoding="utf-8") == expected


# ── 명령행(run.py 하위 명령) ─────────────────────────────────


def test_cli_renders_a_synthetic_report_and_its_charts(tmp_path, capsys):
    out = tmp_path / "kpi-report.md"

    assert run.main(["report", "--synthetic", "3", "--out", str(out)]) == 0

    text = out.read_text(encoding="utf-8")
    assert BANNER in text
    assert text == render(synthetic_summary(3), synthetic_analysis(3), synthetic=True)
    charts = json.loads((tmp_path / "kpi-report.charts.json").read_text(encoding="utf-8"))
    assert set(charts) == {"simulation", "participants"}
    assert set(charts["participants"]) == {"light", "dark"}
    assert "합성" in capsys.readouterr().out


def _write_sim(folder, seed=3):
    folder.mkdir()
    (folder / "summary.json").write_text(json.dumps(synthetic_summary(seed)), encoding="utf-8")


def _write_participants(path, people, *, home=True):
    rows = participant_rows(people)
    if not home:
        rows = [r[:-5] + [""] * 5 for r in rows]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    path.write_text(buffer.getvalue(), encoding="utf-8-sig")


def test_cli_renders_a_report_from_a_run_folder_and_a_participant_file(tmp_path, monkeypatch):
    sim, csv_path, out = tmp_path / "heldout", tmp_path / "p.csv", tmp_path / "r.md"
    _write_sim(sim)
    _write_participants(csv_path, synthetic_participants(3), home=False)
    monkeypatch.setattr(protocol, "SATISFACTION_MIN", 3.5)
    monkeypatch.setattr(protocol, "SUS_MIN", 68.0)
    changes = tmp_path / "changes.md"
    changes.write_text("- 팀이 적은 변경", encoding="utf-8")

    args = ["report", "--sim", str(sim), "--participants", str(csv_path), "--out", str(out)]
    assert run.main([*args, "--changes", str(changes)]) == 0

    text = out.read_text(encoding="utf-8")
    assert BANNER not in text
    assert "X_s = 3.5" in text and "X_sus = 68.0" in text
    assert "- 팀이 적은 변경" in text
    assert "통근을 적은 참가자가 없다" in text


def test_cli_report_without_participants(tmp_path):
    sim, out = tmp_path / "heldout", tmp_path / "r.md"
    _write_sim(sim)

    assert run.main(["report", "--sim", str(sim), "--out", str(out)]) == 0
    assert "참가자 원자료가 아직 없다" in out.read_text(encoding="utf-8")


def test_cli_report_needs_the_database_for_the_commute_model(tmp_path, monkeypatch):
    sim, csv_path = tmp_path / "heldout", tmp_path / "p.csv"
    _write_sim(sim)
    _write_participants(csv_path, synthetic_participants(3))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(SystemExit, match="DATABASE_URL"):
        run.main(["report", "--sim", str(sim), "--participants", str(csv_path), "--out", "x.md"])


def test_cli_report_needs_the_database_for_the_k2_judgement(tmp_path, monkeypatch):
    # 과제 목적지 역을 정하면 K2 판정 스크립트(동 중앙값·통근 모델)가 돌아야 한다
    sim, csv_path = tmp_path / "heldout", tmp_path / "p.csv"
    _write_sim(sim)
    _write_participants(csv_path, synthetic_participants(3), home=False)
    tasks = {k: dataclasses.replace(v, station="강남") for k, v in protocol.TASKS.items()}
    monkeypatch.setattr(protocol, "TASKS", tasks)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(SystemExit, match="DATABASE_URL"):
        run.main(["report", "--sim", str(sim), "--participants", str(csv_path), "--out", "x.md"])


def test_cli_report_refuses_a_bad_participant_file_before_writing(tmp_path):
    sim, csv_path, out = tmp_path / "heldout", tmp_path / "p.csv", tmp_path / "r.md"
    _write_sim(sim)
    csv_path.write_text("participant_id,이름\nP01,홍길동\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="개인정보 열") as err:
        run.main(["report", "--sim", str(sim), "--participants", str(csv_path), "--out", str(out)])
    assert "홍길동" not in str(err.value)
    assert not out.exists()


def test_cli_checks_a_participant_file(tmp_path, capsys):
    csv_path = tmp_path / "p.csv"
    _write_participants(csv_path, synthetic_participants(3))

    assert run.main(["check-participants", str(csv_path)]) == 0
    assert "8명" in capsys.readouterr().out

    csv_path.write_text("participant_id\nP01\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="없는 열"):
        run.main(["check-participants", str(csv_path)])


def test_cli_writes_an_empty_participant_template(tmp_path):
    out = tmp_path / "participants.csv"

    assert run.main(["participants-template", "--out", str(out)]) == 0

    rows = list(csv.reader(io.StringIO(out.read_text(encoding="utf-8-sig"))))
    assert rows == [list(COLUMNS)]
    with pytest.raises(SystemExit, match="이미 있다"):
        run.main(["participants-template", "--out", str(out)])


def test_the_simulation_entry_point_still_needs_its_split(capsys):
    with pytest.raises(SystemExit):
        run.main(["--seed", "1", "--out", "x"])


def test_cli_does_not_mix_synthetic_and_real_participants(tmp_path):
    with pytest.raises(SystemExit):
        run.main(["report", "--synthetic", "3", "--participants", "p.csv", "--out", "x.md"])


def test_a_clean_heldout_run_lists_no_automatic_changes(summary, analysis):
    s = copy.deepcopy(summary)
    s["settings"] |= {"split": "heldout", "git_sha": "abc123"}
    a = copy.deepcopy(analysis)
    a["commute_check"]["subgroups_suppressed"] = False

    changes = render(s, a, synthetic=False).split("### 5.1 코드가 찾은 것")[1]

    assert changes.split("### 5.2")[0].strip() == "- 없음"


def test_an_undecided_sus_threshold_is_listed_as_a_change(summary, analysis):
    a = copy.deepcopy(analysis)
    a["settings"]["sus_min"] = None
    a["decisions"]["sus_met"] = None

    text = render(summary, a, synthetic=True)

    assert _verdict(text, "SUS") == "보류(기준값 미정)"
    assert "X_sus(SUS 기준)를 정하지 않아" in text.split("## 5. 계획서와 달라진 점")[1]


def test_suppressed_commute_groups_say_why(summary, analysis):
    a = copy.deepcopy(analysis)
    a["commute_check"] |= {
        "n_reported": 2,
        "all": {"n": 2, "bias": None, "mae": None},
        "subway_only": {"n": 2, "bias": None, "mae": None},
        "bus": {"n": 0, "bias": None, "mae": None},
        "subgroups_suppressed": False,
    }

    section = render(summary, a, synthetic=True).split("## 4. 통근 외부 정답")[1]

    assert "| 전체 | 2 | 3명 미만 | 3명 미만 |" in section
    assert "| 버스 씀(모델은 지하철+도보만) | 0 | 값 없음 | 값 없음 |" in section


def test_cli_report_never_writes_over_its_inputs(tmp_path):
    sim, csv_path = tmp_path / "heldout", tmp_path / "p.csv"
    _write_sim(sim)
    _write_participants(csv_path, synthetic_participants(3), home=False)
    before = csv_path.read_bytes()

    for out in (csv_path, sim / "summary.json"):
        with pytest.raises(SystemExit, match="입력"):
            run.main(
                ["report", "--sim", str(sim), "--participants", str(csv_path), "--out", str(out)]
            )
    assert csv_path.read_bytes() == before


def test_a_summary_from_before_the_audit_fields_still_renders(summary, analysis):
    s = copy.deepcopy(summary)
    for key in ("min_budget_share", "commute_proxy_kmh"):
        del s["settings"][key]

    assert "기준선 ④ 속도 ?km/h" in render(s, analysis, synthetic=True)


def test_a_summary_without_the_auxiliary_tables_still_renders(summary, analysis):
    s = {k: v for k, v in summary.items() if k not in ("aux_baselines", "top5")}

    assert "#57 이전 실행" in render(s, analysis, synthetic=True)


def test_cli_template_creates_missing_folders(tmp_path):
    out = tmp_path / "new" / "participants.csv"

    assert run.main(["participants-template", "--out", str(out)]) == 0
    assert out.exists()


def test_hidden_subgroups_are_explained_and_listed_as_a_change(summary, analysis):
    a = copy.deepcopy(analysis)
    a["commute_check"] |= {
        "all": {"n": 8, "bias": -1.0, "mae": 4.0},
        "subway_only": {"n": 7, "bias": None, "mae": None},
        "bus": {"n": 1, "bias": None, "mae": None},
        "subgroups_suppressed": True,
    }

    text = render(summary, a, synthetic=True)
    section = text.split("## 4. 통근 외부 정답")[1].split("## 5.")[0]

    assert "| 버스 안 씀 | 7 | 숨김 | 숨김 |" in section
    assert "| 버스 씀(모델은 지하철+도보만) | 1 | 숨김 | 숨김 |" in section
    assert "뺄셈" in section
    assert "버스 이용 여부별" in text.split("### 5.1")[1].split("### 5.2")[0]


def test_rotation_imbalance_is_not_a_change_but_an_off_rotation_one_is(summary, analysis):
    a = copy.deepcopy(analysis)
    rotation = {"1": 2, "2": 1, "3": 1, "4": 1}
    a["orders"] |= {"counts": rotation, "rotation_counts": rotation, "balanced": False}

    changes = render(summary, a, synthetic=True).split("### 5.1")[1].split("### 5.2")[0]
    assert "순서 4가지" not in changes

    a["orders"] |= {"counts": {"1": 3, "2": 0, "3": 1, "4": 1}, "deviations": ["P02"]}
    changes = render(summary, a, synthetic=True).split("### 5.1")[1].split("### 5.2")[0]
    assert "순서 4가지" in changes and "P02" in changes
