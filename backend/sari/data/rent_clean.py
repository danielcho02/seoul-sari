"""서울시 전월세가 정보(OA-21276 `tbLnOpendataRentV`) 정제 규칙(CLAUDE.md 데이터 규칙 4, S1b).

순수 함수만 둔다. DB 적재와 통계는 sari.data.rent가 맡는다.
거래 건수는 정제 보고용으로만 센다. 인기 지표로 쓰지 않는다(2025-09-30 이후 공개 건수 급감).
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# 응답 필드 이름. 계약일·신규갱신은 docs/plan.md S1b에 있고, 나머지는 OA-21276 명세 기준이다.
# 유효 키로 첫 수집할 때 실제 응답과 대조한다(이름이 바뀌면 여기만 고친다).
API_KEY = "tbLnOpendataRentV"
F_GU_CODE = "CGG_CD"  # 자치구코드 5자리(법정동코드 앞 5자리)
F_DONG_CODE = "STDG_CD"  # 법정동코드 뒤 5자리
F_JIBUN_MAIN = "MNO"  # 본번
F_JIBUN_SUB = "SNO"  # 부번
F_FLOOR = "FLR"
F_CONTRACT_DAY = "CTRT_DAY"  # YYYYMMDD
F_AREA = "RENT_AREA"  # 임대면적(㎡)
F_DEPOSIT = "GRFE"  # 보증금(만원)
F_RENT = "RTFE"  # 월세(만원)
F_BUILDING_NAME = "BLDG_NM"
F_BUILD_YEAR = "ARCH_YR"
F_HOUSING_TYPE = "BLDG_USG"  # 아파트·오피스텔·연립다세대·단독다가구
F_NEW_RENEWAL = "NEW_UPDT_YN"  # 신규·갱신·빈 값(확정일자 자료 등)

HOUSING_TYPES = frozenset({"아파트", "오피스텔", "연립다세대", "단독다가구"})
DETACHED = "단독다가구"  # 지번이 없어 법정동 단위까지만 쓴다
NEW, RENEWAL = "신규", "갱신"
_BEOP_CD10 = re.compile(r"^11\d{8}$")


@dataclass(frozen=True)
class RentRow:
    natural_key: str  # 원본 행 전체의 sha256. 완전 중복 제거 기준
    beop_cd10: str
    housing_type: str
    jibun_main: str | None
    jibun_sub: str | None
    floor: int | None
    building_name: str | None
    build_year: int | None
    area_m2: Decimal
    deposit_man: int
    rent_man: int
    contract_date: date
    new_renewal: str | None  # None = 빈 값(include_blank_flag일 때만 들어온다)

    @property
    def rent_kind(self) -> str:
        return "jeonse" if self.rent_man == 0 else "wolse"

    @property
    def area_band(self) -> str:
        # DB의 rent_contract.area_band 생성 열과 같은 경계다.
        if self.area_m2 <= 33:
            return "le33"
        return "33to60" if self.area_m2 <= 60 else "gt60"


@dataclass(frozen=True)
class CleanReport:
    total: int = 0
    renewal: int = 0
    blank_flag: int = 0  # 신규·갱신 빈 값(제외 여부와 상관없이 센다)
    out_of_period: int = 0
    duplicate: int = 0
    invalid: int = 0
    invalid_samples: tuple[str, ...] = field(default=())

    @property
    def blank_share(self) -> float:
        return self.blank_flag / self.total if self.total else 0.0

    def __add__(self, other: "CleanReport") -> "CleanReport":
        return CleanReport(
            total=self.total + other.total,
            renewal=self.renewal + other.renewal,
            blank_flag=self.blank_flag + other.blank_flag,
            out_of_period=self.out_of_period + other.out_of_period,
            duplicate=self.duplicate + other.duplicate,
            invalid=self.invalid + other.invalid,
            invalid_samples=(self.invalid_samples + other.invalid_samples)[:5],
        )


def _text(raw: Mapping[str, object], key: str) -> str:
    value = raw.get(key)
    return "" if value is None else str(value).strip()


def _amount(raw: Mapping[str, object], key: str) -> int:
    value = int(_text(raw, key).replace(",", ""))
    if value < 0:
        raise ValueError(f"{key} 음수: {value}")
    return value


def _optional_int(raw: Mapping[str, object], key: str) -> int | None:
    text = _text(raw, key)
    return int(text) if text else None


def natural_key(raw: Mapping[str, object]) -> str:
    normalized = {k: _text(raw, k) for k in raw}
    return hashlib.sha256(json.dumps(normalized, sort_keys=True).encode()).hexdigest()


def parse_row(raw: Mapping[str, object]) -> RentRow:
    """원본 한 행을 RentRow로 바꾼다. 형식이 틀리면 ValueError."""
    beop_cd10 = _text(raw, F_GU_CODE) + _text(raw, F_DONG_CODE)
    if not _BEOP_CD10.match(beop_cd10):
        raise ValueError(f"서울 법정동코드가 아니다: {beop_cd10!r}")
    housing_type = _text(raw, F_HOUSING_TYPE)
    if housing_type not in HOUSING_TYPES:
        raise ValueError(f"주거유형을 모른다: {housing_type!r}")
    try:
        area = Decimal(_text(raw, F_AREA).replace(",", ""))
    except InvalidOperation as e:
        raise ValueError(f"면적 형식 오류: {_text(raw, F_AREA)!r}") from e
    if not area > 0:
        raise ValueError(f"면적이 0 이하다: {area}")
    contract_date = datetime.strptime(_text(raw, F_CONTRACT_DAY).replace("-", ""), "%Y%m%d").date()
    detached = housing_type == DETACHED
    flag = _text(raw, F_NEW_RENEWAL)
    return RentRow(
        natural_key=natural_key(raw),
        beop_cd10=beop_cd10,
        housing_type=housing_type,
        jibun_main=None if detached else (_text(raw, F_JIBUN_MAIN) or None),
        jibun_sub=None if detached else (_text(raw, F_JIBUN_SUB) or None),
        floor=_optional_int(raw, F_FLOOR),
        building_name=_text(raw, F_BUILDING_NAME) or None,
        build_year=_optional_int(raw, F_BUILD_YEAR),
        area_m2=area,
        deposit_man=_amount(raw, F_DEPOSIT),
        rent_man=_amount(raw, F_RENT),
        contract_date=contract_date,
        new_renewal=flag or None,
    )


def clean_rows(
    raws: Iterable[Mapping[str, object]],
    start: date,
    end: date,
    *,
    include_blank_flag: bool = False,
) -> tuple[list[RentRow], CleanReport]:
    """신규 계약만, 계약일이 start~end(포함)인 행만, 완전 중복은 한 번만 남긴다."""
    rows: list[RentRow] = []
    seen: set[str] = set()
    counts = dict.fromkeys(("total", "renewal", "blank_flag", "out_of_period", "duplicate"), 0)
    invalid: list[str] = []
    for raw in raws:
        counts["total"] += 1
        try:
            row = parse_row(raw)
        except ValueError as e:
            invalid.append(str(e))
            continue
        if row.new_renewal is None:
            counts["blank_flag"] += 1
            if not include_blank_flag:
                continue
        elif row.new_renewal != NEW:
            counts["renewal"] += 1
            continue
        if not start <= row.contract_date <= end:
            counts["out_of_period"] += 1
            continue
        if row.natural_key in seen:
            counts["duplicate"] += 1
            continue
        seen.add(row.natural_key)
        rows.append(row)
    report = CleanReport(**counts, invalid=len(invalid), invalid_samples=tuple(invalid[:5]))
    return rows, report
