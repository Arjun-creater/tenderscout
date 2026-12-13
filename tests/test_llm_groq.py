"""GroqLLM against httpx.MockTransport: request shape, parsing, errors.
No network, no key."""

import json
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from core.llm import LLMError, LLMRateLimitError, LLMUnavailableError, PromptSpec
from core.llm.groq_client import GROQ_URL, GroqLLM

KEY = "gsk-test-not-real"


class Answer(BaseModel):
    verdict: str
    confidence: int


PROMPT = PromptSpec(
    name="unit", version="v1", system="Be terse.", user_template="Judge: $x", effort="xhigh"
)


def ok(
    content: str = '{"verdict": "similar", "confidence": 80}', finish: str = "stop"
) -> dict[str, Any]:
    return {
        "model": "openai/gpt-oss-120b",
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 150},
    }


def groq(*responses: httpx.Response, **kw: Any) -> tuple[GroqLLM, list[httpx.Request]]:
    """A GroqLLM whose HTTP calls return `responses` in order."""
    queue = list(responses)
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return queue.pop(0)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return GroqLLM("openai/gpt-oss-120b", api_key=KEY, client=client, **kw), seen


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("core.llm.groq_client.asyncio.sleep", sleep)
    return waits


async def test_request_shape_and_parsed_result() -> None:
    g, seen = groq(httpx.Response(200, json=ok()))
    result = await g.structured(PROMPT, {"x": "a UPS order"}, Answer)

    assert result.output == Answer(verdict="similar", confidence=80)
    assert result.usage.model == "openai/gpt-oss-120b"
    assert (result.usage.input_tokens, result.usage.output_tokens) == (900, 150)
    assert result.usage.cost_usd == Decimal(0)  # free tier
    assert result.usage.prompt == "unit@v1"

    (request,) = seen
    assert str(request.url) == GROQ_URL
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["messages"] == [
        {"role": "system", "content": "Be terse."},
        {"role": "user", "content": "Judge: a UPS order"},
    ]
    fmt = body["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["schema"] == Answer.model_json_schema()
    assert body["reasoning_effort"] == "high"  # xhigh maps to gpt-oss's top level


async def test_short_rate_limit_is_waited_out(no_sleep: list[float]) -> None:
    g, seen = groq(
        httpx.Response(429, headers={"retry-after": "3"}),
        httpx.Response(200, json=ok()),
    )
    result = await g.structured(PROMPT, {"x": "y"}, Answer)
    assert result.output.verdict == "similar"
    assert len(seen) == 2 and no_sleep == [3.0]


async def test_long_rate_limit_goes_to_the_caller_with_its_wait() -> None:
    g, seen = groq(httpx.Response(429, headers={"retry-after": "3600"}))
    with pytest.raises(LLMRateLimitError, match=LLMRateLimitError.RATE_LIMIT_MARK) as err:
        await g.structured(PROMPT, {"x": "y"}, Answer)
    assert err.value.retry_after_s == 3600
    assert len(seen) == 1  # not retried: a daily cap won't lift in seconds


@pytest.mark.parametrize(
    ("status", "error"),
    [(503, LLMUnavailableError), (413, LLMUnavailableError), (400, LLMError)],
)
async def test_errors_carry_status_but_not_the_body(status: int, error: type) -> None:
    body = {"error": {"message": "echo: SECRET TENDER TEXT"}}
    g, _ = groq(*[httpx.Response(status, json=body)] * 3)
    with pytest.raises(error) as err:
        await g.structured(PROMPT, {"x": "SECRET TENDER TEXT"}, Answer)
    assert "SECRET" not in str(err.value)
    assert not isinstance(err.value, LLMRateLimitError)


async def test_bad_key_error_never_shows_the_key() -> None:
    g, _ = groq(httpx.Response(401, json={"error": {"message": f"bad key {KEY}"}}))
    with pytest.raises(LLMError, match="GROQ_API_KEY") as err:
        await g.structured(PROMPT, {"x": "y"}, Answer)
    assert KEY not in str(err.value)


@pytest.mark.parametrize(
    ("content", "finish", "match"),
    [('{"verdict": "similar"', "length", "truncated"), ('{"verdict": 1}', "stop", "Answer")],
)
async def test_unusable_answers_are_errors(content: str, finish: str, match: str) -> None:
    g, _ = groq(httpx.Response(200, json=ok(content, finish)))
    with pytest.raises(LLMError, match=match):
        await g.structured(PROMPT, {"x": "y"}, Answer)


def test_missing_key_fails_fast_with_instructions() -> None:
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        GroqLLM("openai/gpt-oss-120b", api_key=None).ensure_ready()
