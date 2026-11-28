"""S8b 보고서 예시용 합성 데이터. 실제 DB·통근 그래프·참가자 없이 보고서 경로를 끝까지 돌린다.

여기 값은 모두 난수로 만든 가짜다. 실데이터와 닮게 만들려고 하지 않으며 결과를 예측하지 않는다.
같은 시드면 같은 값이 나온다(random.Random, Python 3.12 기준).
"""

import random
from typing import Any

from sari.eval import protocol
from sari.eval.baselines import AUX_BASELINES, BASELINES
from sari.eval.fare import FareConfig
from sari.eval.kpi import Outcome, PersonaResult, summarize
from sari.eval.participant_kpi import Validity, analyze
from sari.eval.participants import TOOLS, Candidate, Participant, expected_order
from sari.eval.personas import Persona
from sari.eval.protocol import N_CANDIDATES, TASK_LIMIT_MIN, Settings

EXAMPLE_SEED = 20261103  # docs/eval/kpi-report.example.md를 만든 시드
N_PERSONAS = 100
N_PARTICIPANTS = 8
N_BOOT = 1_000  # 예시는 빨리 돌게 줄인다(실제 실행은 protocol.N_BOOT)
# 사전 등록 값이 아직 비어 있어(계획서 7장) 예시에는 표시용 가짜 값을 쓴다.
SETTINGS = Settings(
    rate_pct={"le33": 6.0, "33to60": 5.0, "gt60": 4.0},
    rate_month="0000-00",
    legal_cap_pct=4.5,
    max_commute_choices=(40, 45, 50),
    kpi1_margin_man=5.0,
    fare=FareConfig(1550, 10.0, ((50.0, 5.0, 100), (None, 8.0, 100))),
    n_personas=N_PERSONAS,
    n_boot=N_BOOT,
)
SATISFACTION_MIN = 3.5  # 예시용 가짜 X_s


def _outcome(rng: random.Random, cost: float, minutes: float) -> Outcome:
    met = (rng.random() < 0.8, rng.random() < 0.8, rng.random() < 0.85, rng.random() < 0.7)
    fare = 1550 + 100 * rng.randrange(0, 8)
    return Outcome(
        adm_cd10=f"11{rng.randrange(10**8):08d}",
        cost=cost,
        cost_cap=cost - rng.uniform(0, 3),
        minutes=minutes,
        met=met,
        fare_km=rng.uniform(2, 30),
        fare_won=fare,
    )


def synthetic_results(seed: int, n: int = N_PERSONAS) -> list[PersonaResult]:
    """페르소나 n명 × (엔진 + 기준선 6개)와 상위 5 목록의 가짜 결과. 빈 추천·빈 목록도 섞는다."""
    rng = random.Random(seed)  # noqa: S311 - 재현 가능한 합성 데이터(암호 용도 아님)
    results = []
    for i in range(n):
        persona = Persona(
            f"synthetic-{i:03d}", "SYN", "합성역", 37.55, 126.99,
            rng.choice((500, 1000, 3000)), rng.choice((50, 60, 80)),
            rng.choice(SETTINGS.max_commute_choices), "le33",
        )  # fmt: skip
        base_cost, base_min = rng.uniform(55, 95), rng.uniform(20, 60)
        arms: dict[str, Outcome | None] = {
            "engine": None
            if rng.random() < 0.05
            else _outcome(rng, base_cost + rng.gauss(1, 4), base_min + rng.gauss(-6, 6))
        }
        for b in (*BASELINES, *AUX_BASELINES):
            arms[b] = (
                None
                if rng.random() < 0.08
                else _outcome(rng, base_cost + rng.gauss(0, 5), base_min + rng.gauss(0, 8))
            )
        top = {
            key: tuple(
                _outcome(rng, base_cost + rng.gauss(dc, 5), base_min + rng.gauss(dm, 8))
                for _ in range(rng.choice((0, 3, 5, 5, 5)))
            )
            for key, dc, dm in (("engine", 1, -6), ("rent", -4, 6), ("commute", 4, -10))
        }
        results.append(PersonaResult(persona, arms, top))
    return results


def synthetic_summary(seed: int) -> dict[str, Any]:
    """run.py가 쓰는 summary.json과 같은 모양. data·settings에 합성임을 적는다."""
    summary = summarize(synthetic_results(seed), SETTINGS)
    summary["settings"] |= {"split": "synthetic", "seed": seed, "git_sha": "synthetic"}
    summary["data"] = {"synthetic": True}
    return summary


def _task_run(
    rng: random.Random, minutes: float
) -> tuple[float, bool, tuple[Candidate | None, ...], tuple[bool | None, ...]]:
    """한 도구의 가짜 과제 기록. 15분을 넘으면 미완료(15분)이고 뒤 칸 일부를 비운다."""
    done = minutes <= TASK_LIMIT_MIN
    picked = N_CANDIDATES if done else rng.randint(0, N_CANDIDATES - 1)
    candidates = tuple(
        ("합성구", f"합성{i}동") if i <= picked else None for i in range(1, N_CANDIDATES + 1)
    )
    judged = tuple(None if c is None else rng.random() < 0.85 for c in candidates)
    return (minutes if done else TASK_LIMIT_MIN), done, candidates, judged


def _recovered(rng: random.Random, path: str) -> bool:
    """칩은 거의 회복하고, 조건을 바꿔 보지 않은 과제(none)는 회복이 없다."""
    return rng.random() < (0.95 if path == "chip" else 0.6) and path != "none"


def _k3_k9(rng: random.Random) -> dict[str, Any]:
    """K3 앱 수와 K9 빈 결과 회복 필드. 기존 값이 달라지지 않게 따로 만든 난수로 뽑는다."""
    empty = (
        rng.random() < 0.75
    )  # 빈 결과를 자주 겪게 한다(예시는 8명 중 3건이라 분모 5건 미만 "보류" 경로를 보인다)
    path = rng.choice(("chip", "chip", "manual", "none")) if empty else None
    return {
        "a_apps": rng.randint(2, 4),
        "b_apps": rng.choice((1, 1, 1, 2)),
        "b_empty": empty,
        "b_relax_path": path,
        "b_recovered": None if path is None else _recovered(rng, path),
    }


def synthetic_participants(seed: int, n: int = N_PARTICIPANTS) -> tuple[Participant, ...]:
    """번호대로 순서를 돈 가짜 참가자 n명. 마지막 한 명은 집 정보를 비운다."""
    rng = random.Random(seed)  # noqa: S311 - 재현 가능한 합성 데이터(암호 용도 아님)
    rng_k = random.Random(seed + 3)  # noqa: S311 - K3·K9 전용(위 값의 수열을 건드리지 않는다)
    people = []
    for i in range(1, n + 1):
        pid = f"P{i:02d}"
        b = round(rng.uniform(3, 9), 1)
        a_minutes, a_done, a_cands, a_self = _task_run(rng, round(b + abs(rng.gauss(5, 4)), 1))
        b_minutes, b_done, b_cands, b_self = _task_run(rng, b)
        has_home = i < n
        people.append(
            Participant(
                id=pid,
                order=expected_order(pid),
                a_minutes=a_minutes,
                b_minutes=b_minutes,
                a_completed=a_done,
                b_completed=b_done,
                a_candidates=a_cands,
                b_candidates=b_cands,
                a_self=a_self,
                b_self=b_self,
                a_satisfaction=rng.randint(2, 4),
                b_satisfaction=rng.randint(3, 5),
                sus=tuple(
                    rng.randint(3, 5) if q % 2 == 0 else rng.randint(1, 3) for q in range(10)
                ),
                home_gu="합성구" if has_home else None,
                home_dong="합성동" if has_home else None,
                commute_station="합성역" if has_home else None,
                commute_minutes=float(rng.randint(15, 70)) if has_home else None,
                commute_bus=has_home and rng.random() < 0.3,
                **_k3_k9(rng_k),
            )
        )
    return tuple(people)


def synthetic_model_minutes(people: tuple[Participant, ...], seed: int) -> dict[str, float | None]:
    """가짜 통근 모델 값(자기 보고 ± 잡음). 실제 통근 모델을 부르지 않는다."""
    rng = random.Random(seed + 1)  # noqa: S311 - 재현 가능한 합성 데이터(암호 용도 아님)
    return {
        p.id: round(p.commute_minutes + rng.gauss(-2, 7), 1)
        for p in people
        if p.commute_minutes is not None
    }


def synthetic_validity(people: tuple[Participant, ...], seed: int) -> Validity:
    """가짜 판정 스크립트 결과(참가자 판정과 대체로 같고 가끔 다르다). DB를 읽지 않는다."""
    rng = random.Random(seed + 2)  # noqa: S311 - 재현 가능한 합성 데이터(암호 용도 아님)
    return {
        p.id: {
            t: tuple(
                None if j is None else (j if rng.random() < 0.9 else not j)
                for j in getattr(p, f"{t}_self")
            )
            for t in TOOLS
        }
        for p in people
    }


SYNTHETIC_VALID_DONGS = {"T1": 23, "T2": 31}  # 가짜 과제별 유효 동 수(모두 5곳 이상)


def synthetic_analysis(seed: int) -> dict[str, Any]:
    people = synthetic_participants(seed)
    return analyze(
        people,
        synthetic_model_minutes(people, seed),
        validity=synthetic_validity(people, seed),
        valid_dongs=SYNTHETIC_VALID_DONGS,
        n_boot=N_BOOT,
        seed=protocol.BOOT_SEED,
        satisfaction_min=SATISFACTION_MIN,
        sus_min=protocol.SUS_MIN,
    )
