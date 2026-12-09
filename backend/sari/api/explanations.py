"""서울 시연의 독립 설명 Lambda. 모델에 숫자와 고정 문구만 전달한다."""

import asyncio
import json
import logging
import os
import re
from contextlib import suppress
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

import httpx
from fastapi import APIRouter, Depends, FastAPI, Request
from mangum import Mangum
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sari.api.errors import register_error_handlers
from sari.api.schemas import ErrorEnvelope

# 행정동 이름은 adm_dong_20260701.geojson, 역 이름은 서울 통근 그래프에서 투영했다.
# 그래프 SHA-256: d485e9b800a7980c724e80f4dacb67055db7cb938405fd1558864572f70dc3ef
CODES: dict[str, dict[str, str]] = json.loads(
    Path(__file__).with_name("explanation_codes.json").read_text(encoding="utf-8")
)
MODEL = "claude-haiku-5-5"
MESSAGES_URL = "https://api.anthropic.com/v1/messages"
CARD_TIMEOUT = 3.0
BATCH_TIMEOUT = 4.8  # Lambda 응답 직렬화 시간을 포함해 전체 5초 이내를 목표로 한다.
logger = logging.getLogger(__name__)


class ExplanationFacts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    adm_cd10: str = Field(pattern=r"^[0-9]{10}$")
    station_id: str = Field(min_length=1, max_length=32)
    median_rent: float = Field(ge=0, le=100_000, multiple_of=0.1, description="월세 중앙값(만원)")
    commute_min: int = Field(ge=0, le=120)
    walk_min: int = Field(ge=0, le=240)
    budget_fit_share: float = Field(ge=0, le=1, multiple_of=0.0001)

    @field_validator("adm_cd10")
    @classmethod
    def known_dong(cls, code: str) -> str:
        if code not in CODES["dongs"]:
            raise ValueError("unknown dong")
        return code

    @field_validator("station_id")
    @classmethod
    def known_station(cls, code: str) -> str:
        if code not in CODES["stations"]:
            raise ValueError("unknown station")
        return code


class ExplanationItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^(?:[0-9]|[0-9]{10})$", description="요청 내 순번 또는 행정동 코드")
    facts: ExplanationFacts


class ExplanationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    items: Annotated[list[ExplanationItem], Field(min_length=1, max_length=10)]

    @model_validator(mode="after")
    def unique_ids(self) -> Self:
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("duplicate id")
        return self


class ExplanationResult(BaseModel):
    id: str
    text: str
    source: Literal["llm", "template"]


class ExplanationData(BaseModel):
    items: list[ExplanationResult]


class ExplanationEnvelope(BaseModel):
    success: Literal[True] = True
    data: ExplanationData
    error: None = None
    meta: None = None


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f")


_TEMPLATE = (
    "[동]의 월세 중앙값은 [월세]이고 예산에 맞는 거래 비율은 [예산비율]입니다. "
    "[역]까지 도보로 [역도보], 목적지까지는 [통근] 걸립니다."
)
_NUMBER_SLOTS = ("월세", "예산비율", "통근", "역도보")
_SLOT = re.compile(r"\[(동|역|월세|예산비율|통근|역도보)\]")
_MEANING = re.compile(
    r"(?P<월세>월세|임대료)|(?P<예산비율>예산)|(?P<통근>통근|출근|목적지)"
    r"|(?P<역도보>도보|걸어|걷)"
)
# 두 수치는 수식어 하나로 뜻이 뒤집힌다. 앞뒤 절 경계까지 확인된 표현만 채택한다.
_BUDGET_CLAUSE = re.compile(
    r"(?:^|\. |\[월세\](?:이며|이고),? )"
    r"예산(?:에 맞는 거래(?:, 즉 예산 안에 드는 거래)?|에 들어오는 거래| 안에 드는 거래| 내 거래)"
    r"(?:의)? 비율은 \[예산비율\]입니다(?:\.|$)"
)
_WALK_CLAUSE = re.compile(
    r"(?:^|\. |\[통근\](?: 정도)?[이가]? 걸리고,? )"
    r"\[역\]까지(?:는|의)? "
    r"(?:도보 시간은|도보로(?:는| 가는 데(?:에는)?)?|걷는 (?:시간은|데(?:에는)?)"
    r"|걸어서(?: 가는 데(?:에는)?)?|걸어가는 데(?:에는)?) \[역도보\]"
    r"(?:이 듭니다\.|입니다\.|이 걸립니다\.|(?:(?:이고|이 걸리고),?|,) (?=목적지))"
)
# 숫자 없는 한국어 초안에도 한글로 쓴 수량이나 별도 판단을 덧붙일 수 있다.
_UNSUPPORTED = re.compile(
    r"안전|위험|치안|범죄|보장|확실|무조건|반드시|최고|최저|가장|최적|투자|수익|저렴|비싸"
    r"|병원|편의점|학군|학교|방범|대출|환승|평균|초과|미만|이상|이하|넘는|넘은"
    r"|벗어|맞지|들지|넘지|않|아니|아닌|아닙|반대|거꾸로|불가능|밖의|밖에|부족|절반|대부분|대다수"
    r"|[영공일이삼사오육칠팔구십백천만억한두세네열반]+\s*(?:만?원|퍼센트|프로|분|시간|배|km)"
)
_UNIT_SUFFIX = re.compile(r"\]\s*(?:만?원|퍼센트|프로|분|시간|배)")
_NUM_SLOT = re.compile(r"\[(월세|예산비율|통근|역도보)\]")


def fact_values(facts: ExplanationFacts) -> dict[str, str]:
    station = CODES["stations"][facts.station_id]
    rent = Decimal(str(facts.median_rent)).quantize(Decimal("0.1"))
    share = (Decimal(str(facts.budget_fit_share)) * 100).quantize(Decimal("0.01"))
    return {
        "동": CODES["dongs"][facts.adm_cd10],
        "역": station if station.endswith("역") else station + "역",
        "월세": _number(rent) + "만원",
        "예산비율": _number(share) + "%",
        "통근": f"{facts.commute_min}분",
        "역도보": f"{facts.walk_min}분",
    }


def fill_slots(text: str, values: dict[str, str]) -> str:
    return _SLOT.sub(lambda m: values[m[1]], text)


def verified_text(text: str, values: dict[str, str]) -> str | None:
    """역할이 맞는 슬롯만 실제 이름·수치로 치환한다. 자유 문장의 의미 평가는 별도로 수행한다."""
    text = " ".join(text.split())
    if len(text) > 300 or not text.endswith((".", "다", "요")):
        return None
    slots = _SLOT.findall(text)
    if sorted(slots) != sorted(values):
        return None
    if any(not _NUM_SLOT.search(sentence) for sentence in text.split(".") if sentence.strip()):
        return None
    plain = _SLOT.sub("", text)
    if (
        not re.fullmatch(r"[가-힣 ,.·]+", plain)
        or _UNSUPPORTED.search(plain)
        or _UNIT_SUFFIX.search(text)
        or not _BUDGET_CLAUSE.search(text)
        or not _WALK_CLAUSE.search(text)
    ):
        return None

    previous = 0
    for match in _NUM_SLOT.finditer(text):
        prefix = text[previous : match.start()].rsplit(".", 1)[-1]
        roles = list(_MEANING.finditer(prefix))
        if not roles or roles[-1].lastgroup != match[1]:
            return None
        if match[1] == "월세" and not re.search(r"중앙값|중간값", prefix):
            return None
        previous = match.end()
    return fill_slots(text, values)


def _api_key(arn: str) -> str:
    import boto3
    from botocore.config import Config

    config = Config(connect_timeout=1, read_timeout=1, retries={"total_max_attempts": 1})
    secrets = boto3.client("secretsmanager", config=config)
    try:
        key = json.loads(secrets.get_secret_value(SecretId=arn)["SecretString"])[
            "ANTHROPIC_API_KEY"
        ]
    finally:
        secrets.close()
    if not isinstance(key, str) or not key.strip():
        raise ValueError("empty server secret")
    return key


_SYSTEM = (
    "Write exactly two natural Korean sentences for a Seoul residential area "
    "recommendation card.\n"
    "\n"
    "This task is to generate a Korean sentence draft with literal placeholde"
    "rs, not to fill in actual values.\n"
    "\n"
    "The district and station names are intentionally withheld. No informatio"
    "n is missing, and no clarification is needed.\n"
    "\n"
    "Use each of the following six placeholders exactly once, preserving the "
    "square brackets:\n"
    "[동]: district name\n"
    "[역]: station name\n"
    "[월세]: median monthly rent\n"
    "[예산비율]: proportion of transactions within the user's budget\n"
    "[통근]: travel time to the destination\n"
    "[역도보]: walking time to the station\n"
    "\n"
    "The server will replace all placeholders with the actual names and value"
    "s.\n"
    "\n"
    "The numerical values in the user message are for reference only. Never c"
    "opy actual numbers or units into the output.\n"
    "\n"
    "Clearly state the meaning of each numerical placeholder before using it."
    "\n"
    "\n"
    "Describe [월세] using 중앙값 or 중간값.\n"
    "End the rent sentence with '예산에 맞는 거래 비율은 [예산비율]입니다.' "
    "after '[월세]이며'.\n"
    "Use '[역]까지의 도보 시간은 [역도보]이고' before the destination, or "
    "'[역]까지 걷는 데에는 [역도보]이 듭니다.' after the commute.\n"
    "Place a destination-related or commuting-related expression before [통근]."
    "\n"
    "\n"
    "Do not add new facts, evaluations, comparisons, guarantees, or place nam"
    "es.\n"
    "\n"
    "Do not include apologies, greetings, headings, introductory remarks, cla"
    "rification requests, or explanations of your work.\n"
    "\n"
    "Preserve all facts and placeholders while using natural Korean phrasing."
    "\n"
    "\n"
    "Output only the two Korean sentences.\n"
    "\n"
    "Correct output example A:\n"
    "[동]에서 거래된 월세의 중앙값은 [월세]이며 예산에 맞는 거래 비율은 "
    "[예산비율]입니다. [역]까지의 도보 시간은 [역도보]이고"
    " 목적지까지의 통근 시간은 [통근]입니다.\n"
    "\n"
    "Correct output example B:\n"
    "목적지까지 통근에는 [통근]이 걸리고 [역]까지 걷는 데에는 [역도보]이"
    " 듭니다. [동]의 월세 중간값은 [월세]이며 예산에 맞는 거래 비율은 [예산비율]입니다.\n"
    "\n"
    "The examples demonstrate valid output format and meaning. Preserve the s"
    "ame facts and placeholders while using natural phrasing. Do not output e"
    "xample labels or additional remarks."
)


async def _generate(
    client: httpx.AsyncClient, values: dict[str, str], key: str
) -> tuple[str | None, int, int]:
    payload = {slot: values[slot] for slot in _NUMBER_SLOTS}
    async with asyncio.timeout(CARD_TIMEOUT):
        response = await client.post(
            MESSAGES_URL,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            json={
                "model": MODEL,
                "max_tokens": 256,
                "thinking": {"type": "disabled"},
                "system": _SYSTEM,
                "messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
            },
        )
        response.raise_for_status()
        body = response.json()
        usage = body["usage"]
        tokens_in, tokens_out = usage["input_tokens"], usage["output_tokens"]
        if (
            type(tokens_in) is not int
            or type(tokens_out) is not int
            or min(tokens_in, tokens_out) < 0
        ):
            raise ValueError("invalid usage")
        blocks = body["content"]
        if (
            body.get("stop_reason") == "end_turn"
            and isinstance(blocks, list)
            and len(blocks) == 1
            and isinstance(blocks[0], dict)
            and blocks[0].get("type") == "text"
            and isinstance(blocks[0].get("text"), str)
        ):
            return verified_text(blocks[0]["text"], values), tokens_in, tokens_out
        return None, tokens_in, tokens_out


router = APIRouter()


def generation_enabled(request: Request) -> bool:
    """로컬 웹 서버·SAM에는 실제 키와 외부 모델 호출을 허용하지 않는다."""
    return (
        os.environ.get("SARI_ENABLE_EXPLANATIONS") == "true"
        and "aws.event" in request.scope
        and os.environ.get("AWS_SAM_LOCAL", "").lower() != "true"
    )


@router.post(
    "/v1/explanations",
    response_model=ExplanationEnvelope,
    responses={413: {"model": ErrorEnvelope}, 422: {"model": ErrorEnvelope}},
)
async def explain(
    request: ExplanationRequest, enabled: Annotated[bool, Depends(generation_enabled)]
) -> ExplanationEnvelope:
    items = request.items
    values = [fact_values(item.facts) for item in items]
    results = [
        ExplanationResult(
            id=item.id,
            source="template",
            text=fill_slots(_TEMPLATE, facts),
        )
        for item, facts in zip(items, values, strict=True)
    ]
    tokens_in = tokens_out = 0

    async def generate_one(client: httpx.AsyncClient, index: int, key: str) -> None:
        nonlocal tokens_in, tokens_out
        try:
            text, used_in, used_out = await _generate(client, values[index], key)
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError):
            return
        if text is not None:
            item = items[index]
            results[index] = ExplanationResult(id=item.id, text=text, source="llm")
        tokens_in += used_in
        tokens_out += used_out

    arn = os.environ.get("ANTHROPIC_SECRET_ARN")
    if enabled and arn:
        # 비밀 조회·인증·통신 오류 원문에는 요청 값이 포함될 수 있다. 이미 만든 템플릿을 쓴다.
        with suppress(Exception):
            async with asyncio.timeout(BATCH_TIMEOUT):
                key = await asyncio.to_thread(_api_key, arn)
                async with httpx.AsyncClient(timeout=CARD_TIMEOUT, trust_env=False) as client:
                    await asyncio.gather(*(generate_one(client, i, key) for i in range(len(items))))
    logger.info("explanation_tokens input_tokens=%d output_tokens=%d", tokens_in, tokens_out)
    return ExplanationEnvelope(data=ExplanationData(items=results))


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
register_error_handlers(app)
app.include_router(router)
logger.setLevel(logging.INFO)
handler = Mangum(app, lifespan="off")
