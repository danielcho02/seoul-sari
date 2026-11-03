"""S7a 예상 월세 내보내기(`derived/rent-model/<수집일>/predictions.csv`)를 API가 읽는다(S6b).

API Lambda에는 pandas·scikit-learn이 없으므로(plan 3장) 표준 라이브러리 csv로 읽는다. 열 이름은
sari.model.rent_model.EXPORT_COLUMNS와 같아야 한다(테스트가 묶는다). manifest.json의 sha256을
확인한다(sari.data.snapshot).

S7a 건물 키는 `법정동-본번-부번-유형`이고 산 여부가 없다(rent_contract에 LOTNO_SE가 없음,
docs/eval/rent-model.md 한계). 산 지번 건물은 같은 번호의 일반 지번과 키가 겹치므로 예측을 붙이지
않는다(s7a_key가 None).
"""

import csv
import io
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from sari.data.snapshot import read_file, read_manifest

PREDICTIONS_FILE = "predictions.csv"
COLUMNS = (
    "building_key", "beop_cd10", "housing_type", "area_band", "deposit_man", "rent_pred_man",
    "source",
)  # fmt: skip
PredictionSource = Literal["model", "baseline"]
SOURCES: tuple[PredictionSource, ...] = ("model", "baseline")
BANDS = ("le33", "33to60", "gt60")
MAX_MAN = 1_000_000  # 보증금·월세 상식 상한(만원). 넘으면 파일이 깨진 것으로 본다
# 읽기 전에 크기를 본다. 파싱은 파일 크기의 약 6~7배 메모리를 쓴다(37MB → 약 245MB, 보안 리뷰).
# Lambda 512MB를 지키려고 32MB(건물 × 구간 약 9만 개)에서 끊는다.
MAX_PREDICTIONS_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class Prediction:
    source: PredictionSource
    steps: tuple[tuple[float, float], ...]  # (보증금, 예상 월세), 보증금 오름차순


@dataclass(frozen=True)
class RentPredictions:
    as_of: str  # 원본 수집일(manifest collected)
    base_date: str  # 학습 마지막 날(manifest base_date)
    by_key: dict[tuple[str, str], Prediction]  # (S7a 건물 키, 면적 구간) → 예측


def s7a_key(beop_cd10: str, san: bool, main_no: int, sub_no: int, housing_type: str) -> str | None:
    """S6a 건물 → S7a 키(sari.model.dataset.building_key와 같은 모양). 산 지번이면 None."""
    if san:
        return None
    return f"{beop_cd10}-{main_no:04d}-{sub_no:04d}-{housing_type}"


def _number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or not 0 <= value <= MAX_MAN:
        raise ValueError("예측 값이 범위 밖이다")
    return value


def parse_predictions(data: bytes) -> dict[tuple[str, str], Prediction]:
    """CSV 바이트 → 예측. 열·출처·구간·숫자가 하나라도 이상하면 ValueError(파일 전체를 버린다)."""
    reader = csv.reader(io.StringIO(data.decode("utf-8")))
    header = next(reader, None)
    if header is None or tuple(header) != COLUMNS:
        raise ValueError("predictions.csv 열이 S7a EXPORT_COLUMNS와 다르다")
    grouped: dict[tuple[str, str], tuple[PredictionSource, list[tuple[float, float]]]] = {}
    for row in reader:
        if len(row) != len(COLUMNS):
            raise ValueError("predictions.csv 행의 열 수가 다르다")
        key, _beop, _type, band, deposit, rent, source = row
        if source not in SOURCES or band not in BANDS:
            raise ValueError("predictions.csv에 모르는 source·area_band가 있다")
        prev_source, steps = grouped.setdefault((key, band), (cast(PredictionSource, source), []))
        if prev_source != source:
            raise ValueError("한 건물 × 구간에 source가 섞였다")
        steps.append((_number(deposit), _number(rent)))
    return {k: Prediction(src, tuple(sorted(steps))) for k, (src, steps) in grouped.items()}


def load_predictions(folder: Path) -> RentPredictions:
    """manifest를 읽고 predictions.csv의 sha256을 확인한 뒤 읽는다."""
    manifest = read_manifest(folder)
    size = (folder / PREDICTIONS_FILE).stat().st_size
    if size > MAX_PREDICTIONS_BYTES:
        raise ValueError(f"predictions.csv가 {size}바이트로 상한 {MAX_PREDICTIONS_BYTES}을 넘는다")
    data = read_file(folder, manifest, PREDICTIONS_FILE)
    return RentPredictions(
        as_of=str(manifest["collected"]),
        base_date=str(manifest["base_date"]),
        by_key=parse_predictions(data),
    )
