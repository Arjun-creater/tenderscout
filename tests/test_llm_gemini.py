"""GeminiLLM against a stand-in client: request shape and response handling.
No network, no key."""

from decimal import Decimal
from typing import Any

import pytest
from google.genai import errors, types
from pydantic import BaseModel

from agents.prompts import ALL_PROMPTS
from core.llm import (
    LLMError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMUnavailableError,
    PromptSpec,
)
from core.llm.gemini_client import DAILY_QUOTA_REST_S, GeminiLLM


class Answer(BaseModel):
    verdict: str
    confidence: int


PROMPT = PromptSpec(name="unit", version="v1", system="Be terse.", user_template="Judge: $x")


def response(
    text: str = '{"verdict": "similar", "confidence": 80}',
    finish: types.FinishReason = types.FinishReason.STOP,
    block: str | None = None,
) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text=text)]),
                finish_reason=finish,
            )
        ],
        prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason=block)
        if block
        else None,
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1200, candidates_token_count=40, thoughts_token_count=300
        ),
        model_version="gemini-9-flash-001",
    )


class StubModels:
    """Returns `result` for every call, or `results` in order if given a list."""

    def __init__(self, result: Any) -> None:
        self.results = list(result) if isinstance(result, list) else None
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def generate_content(self, **kw: Any) -> types.GenerateContentResponse:
        self.calls.append(kw)
        result = self.results.pop(0) if self.results is not None else self.result
        if isinstance(result, Exception):
            raise result
        out: types.GenerateContentResponse = result
        return out


class StubClient:
    """Mimics genai.Client's `client.aio.models.generate_content`."""

    def __init__(self, result: Any) -> None:
        self.models = StubModels(result)
        self.aio = self


def llm(result: Any, **kw: Any) -> tuple[GeminiLLM, StubModels]:
    client = StubClient(result)
    return GeminiLLM("gemini-flash-latest", client=client, **kw), client.models


async def test_request_and_parsed_result() -> None:
    g, models = llm(response())
    result = await g.structured(PROMPT, {"x": "a UPS order"}, Answer)

    assert result.output == Answer(verdict="similar", confidence=80)
    (call,) = models.calls
    assert call["model"] == "gemini-flash-latest"
    assert call["contents"] == "Judge: a UPS order"
    cfg: types.GenerateContentConfig = call["config"]
    assert cfg.system_instruction == "Be terse."
    assert cfg.response_mime_type == "application/json"
    assert cfg.response_json_schema == Answer.model_json_schema()

    u = result.usage
    assert u.model == "gemini-9-flash-001"  # the version the alias resolved to
    assert (u.input_tokens, u.output_tokens) == (1200, 340)  # thinking counted as output
    assert u.cost_usd == Decimal(0)  # free tier


async def test_paid_tier_cost_is_unknown_not_zero() -> None:
    g, _ = llm(response(), free_tier=False)
    assert (await g.structured(PROMPT, {"x": "y"}, Answer)).usage.cost_usd is None


@pytest.mark.parametrize(
    ("resp", "error", "match"),
    [
        (response(finish=types.FinishReason.MAX_TOKENS), LLMError, "max_tokens"),
        (response(finish=types.FinishReason.SAFETY), LLMRefusalError, "SAFETY"),
        (response(block="PROHIBITED_CONTENT"), LLMRefusalError, "PROHIBITED_CONTENT"),
        (response(text='{"verdict": "x"}'), LLMError, "did not match Answer"),
        (types.GenerateContentResponse(candidates=[]), LLMError, "no candidates"),
    ],
    ids=["truncated", "safety", "prompt-blocked", "schema-mismatch", "empty"],
)
async def test_bad_responses(
    resp: types.GenerateContentResponse, error: type[Exception], match: str
) -> None:
    g, _ = llm(resp)
    with pytest.raises(error, match=match):
        await g.structured(PROMPT, {"x": "y"}, Answer)


async def test_rate_limit_and_api_errors_are_readable() -> None:
    g, _ = llm(errors.ClientError(429, {"error": {"message": "quota"}}))
    per_minute = await _rate_limit(g)
    assert LLMRateLimitError.RATE_LIMIT_MARK in str(per_minute)
    # A per-minute limit gives no wait; a per-day one asks the chain to rest the model.
    assert per_minute.retry_after_s is None
    daily = {
        "error": {
            "message": "quota",
            "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProject-FreeTier"}]}],
        }
    }
    g, _ = llm(errors.ClientError(429, daily))
    err_daily = await _rate_limit(g)
    assert err_daily.retry_after_s == DAILY_QUOTA_REST_S
    assert "per-day" in str(err_daily)

    g, _ = llm(errors.ClientError(400, {"error": {"message": "echo: SECRET TENDER TEXT"}}))
    with pytest.raises(LLMError) as err:
        await g.structured(PROMPT, {"x": "SECRET TENDER TEXT"}, Answer)
    assert "400" in str(err.value) and "SECRET" not in str(err.value)
    assert not isinstance(err.value, LLMRateLimitError)


async def _rate_limit(g: GeminiLLM) -> LLMRateLimitError:
    with pytest.raises(LLMRateLimitError) as err:
        await g.structured(PROMPT, {"x": "y"}, Answer)
    return err.value


async def test_overloaded_model_falls_back_once() -> None:
    overloaded = errors.ServerError(503, {"error": {"message": "high demand"}})
    fallback_answer = response()
    fallback_answer.model_version = "gemini-lite-002"
    g, models = llm([overloaded, fallback_answer], fallback_model="gemini-lite")

    result = await g.structured(PROMPT, {"x": "y"}, Answer)
    assert [c["model"] for c in models.calls] == ["gemini-flash-latest", "gemini-lite"]
    assert result.usage.fallback_used
    assert result.usage.model == "gemini-lite-002"

    # No fallback configured, or not an overload: the error surfaces.
    g, models = llm(overloaded)
    with pytest.raises(LLMUnavailableError, match="503"):  # so a FallbackLLM moves on
        await g.structured(PROMPT, {"x": "y"}, Answer)
    assert len(models.calls) == 1


def test_missing_key_fails_fast_with_instructions() -> None:
    g = GeminiLLM("gemini-flash-latest", api_key=None)
    with pytest.raises(LLMError, match=r"aistudio\.google\.com"):
        g.ensure_ready()


@pytest.mark.parametrize("prompt", ALL_PROMPTS, ids=lambda p: p.ref)
def test_prompt_schemas_are_plain_json_schema(prompt: Any) -> None:
    # What we send as response_json_schema; must be JSON-serialisable as-is.
    import json

    json.dumps(prompt.output.model_json_schema())
