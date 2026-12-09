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
    id: str = Field(
        pattern=r"^(?:[0-9]|[0-9]{10})$",
        description="한 자리 순번 또는 facts.adm_cd10과 같은 행정동 코드",
    )
    facts: ExplanationFacts

    @model_validator(mode="after")
    def match_dong_code(self) -> Self:
        if len(self.id) == 10 and self.id != self.facts.adm_cd10:
            raise ValueError("id must match facts.adm_cd10")
        return self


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
# 모델은 두 문장의 순서와 표현을 고른다. 네 수치의 주어·범위·서술어는 끝까지 검사한다.
_RENT_SENTENCE = (
    r"\[동\](?:의|에서 거래된) 월세(?:의)? (?:중앙값|중간값)은 \[월세\](?:이며|이고),? "
    r"예산(?:에 맞는 거래(?:, 즉 예산 안에 드는 거래)?|에 들어오는 거래| 안에 드는 거래| 내 거래)"
    r"(?:의)? 비율은 \[예산비율\]입니다\."
)
_WALK = (
    r"\[역\]까지(?:는|의)? "
    r"(?:도보 시간은|도보로(?:는| 가는 데(?:에는)?)?|걷는 (?:시간은|데(?:에는)?)"
    r"|걸어서(?: 가는 데(?:에는)?)?|걸어가는 데(?:에는)?) \[역도보\]"
)
_COMMUTE = r"목적지까지(?:의 통근 시간은| 통근 시간은| 통근에는| 통근하는 데에는|는) \[통근\]"
_TRAVEL_SENTENCE = (
    rf"(?:{_WALK}(?:이고,?|이 걸리고,?|,) {_COMMUTE}(?:입니다|이 걸립니다| 걸립니다)"
    rf"|{_COMMUTE}(?: 정도)?[이가]? 걸리고,? {_WALK}(?:이 듭니다|입니다|이 걸립니다))\."
)
_DRAFT = re.compile(rf"(?:{_RENT_SENTENCE} {_TRAVEL_SENTENCE}|{_TRAVEL_SENTENCE} {_RENT_SENTENCE})")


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
    """허용된 두 문장에 실제 동·역 이름과 단위가 있는 수치를 채운다."""
    text = " ".join(text.split())
    if not _DRAFT.fullmatch(text):
        return None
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
    "Start the rent sentence with '[동]에서 거래된 월세의 중앙값은 [월세]' or "
    "'[동]의 월세 중간값은 [월세]'.\n"
    "End the rent sentence with '예산에 맞는 거래 비율은 [예산비율]입니다.' "
    "after '[월세]이며'.\n"
    "Use '[역]까지의 도보 시간은 [역도보]이고' before the destination, or "
    "'[역]까지 걷는 데에는 [역도보]이 듭니다.' after the commute.\n"
    "Use '목적지까지의 통근 시간은 [통근]입니다.' after the walk, or "
    "'목적지까지 통근에는 [통근]이 걸리고' before the walk."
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
