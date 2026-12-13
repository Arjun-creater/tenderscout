"""core/llm: pricing, the Anthropic adapter (against a mock HTTP transport,
so the real SDK builds and parses everything except the network), FakeLLM."""

import json
from decimal import Decimal
from typing import Any

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from core.llm import LLMError, LLMRateLimitError, LLMRefusalError, PromptSpec
from core.llm.anthropic_client import FALLBACK_BETA, AnthropicLLM
from core.llm.fake import FakeLLM
from core.llm.pricing import cost_usd


class Answer(BaseModel):
    verdict: str
    confidence: int


PROMPT = PromptSpec(
    name="unit",
    version="v3",
    system="You are terse.",
    user_template="Judge: $thing",
    effort="low",
    max_tokens=500,
)


# --- pricing -----------------------------------------------------------------------


def test_cost_for_known_model() -> None:
    # Opus 5.5: $4 / $20 per MTok in/out, $0.20 cache read, $5 cache write (1.25x)
    cost = cost_usd(
        "claude-opus-5-5",
        input_tokens=10_000,
        output_tokens=2_000,
        cache_read_tokens=100_000,
        cache_write_tokens=1_000,
    )
    assert cost == Decimal("0.04") + Decimal("0.04") + Decimal("0.02") + Decimal("0.005")


def test_cost_for_unknown_model_is_none_not_a_guess() -> None:
    assert cost_usd("some-other-model", input_tokens=1, output_tokens=1) is None


# --- prompt rendering ----------------------------------------------------------------


def test_prompt_renders_dollar_placeholders_and_leaves_braces_alone() -> None:
    spec = PromptSpec(name="x", version="v1", system="", user_template='{"a": 1} $thing')
    assert spec.render({"thing": "desk {b}"}) == '{"a": 1} desk {b}'
    assert spec.ref == "x@v1"


def test_prompt_missing_variable_fails_loudly() -> None:
    with pytest.raises(KeyError):
        PROMPT.render({})


# --- AnthropicLLM against a mock transport --------------------------------------------


def _message(**overrides: Any) -> dict[str, Any]:
    body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": '{"verdict": "similar", "confidence": 80}'}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": 1000,
            "output_tokens": 50,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    }
    body.update(overrides)
    return body


class Recorder:
    def __init__(self, status: int = 200, body: dict[str, Any] | None = None) -> None:
        self.status = status
        self.body = body or _message()
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(self.status, json=self.body)

    @property
    def sent(self) -> dict[str, Any]:
        result: dict[str, Any] = json.loads(self.requests[-1].content)
        return result


def make_llm(recorder: Recorder, **kw: Any) -> AnthropicLLM:
    client = anthropic.AsyncAnthropic(
        api_key="test-key",  # never sent anywhere: the transport is a mock
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(recorder)),
        max_retries=0,
    )
    return AnthropicLLM("claude-opus-5-5", client=client, **kw)


async def test_structured_call_request_and_result() -> None:
    rec = Recorder()
    result = await make_llm(rec).structured(PROMPT, {"thing": "a UPS order"}, Answer)

    assert result.output == Answer(verdict="similar", confidence=80)
    sent = rec.sent
    assert sent["model"] == "claude-opus-5-5"
    assert sent["max_tokens"] == 500  # the prompt's own limit wins
    assert sent["system"] == "You are terse."
    assert sent["messages"] == [{"role": "user", "content": "Judge: a UPS order"}]
    assert sent["output_config"]["effort"] == "low"
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert set(sent["output_config"]["format"]["schema"]["properties"]) == {"verdict", "confidence"}
    # Refusal fallback on by default
    assert sent["fallbacks"] == "default"
    assert FALLBACK_BETA in rec.requests[-1].headers["anthropic-beta"]

    u = result.usage
    assert (u.model, u.prompt, u.input_tokens, u.output_tokens) == (
        "claude-opus-5-5",
        "unit@v3",
        1000,
        50,
    )
    assert u.cost_usd == Decimal("0.005000")  # 1000 * $4/M + 50 * $20/M
    assert not u.fallback_used


async def test_fallback_can_be_switched_off() -> None:
    rec = Recorder()
    await make_llm(rec, refusal_fallback=False).structured(PROMPT, {"thing": "x"}, Answer)
    assert "fallbacks" not in rec.sent


async def test_answer_from_fallback_model_is_priced_and_marked() -> None:
    rec = Recorder(body=_message(model="claude-opus-4-8"))
    result = await make_llm(rec).structured(PROMPT, {"thing": "x"}, Answer)
    assert result.usage.fallback_used
    assert result.usage.model == "claude-opus-4-8"
    assert result.usage.cost_usd == cost_usd("claude-opus-4-8", input_tokens=1000, output_tokens=50)


async def test_refusal_raises_with_category() -> None:
    rec = Recorder(
        body=_message(
            content=[],
            stop_reason="refusal",
            stop_details={"type": "refusal", "category": "cyber", "explanation": None},
        )
    )
    with pytest.raises(LLMRefusalError) as err:
        await make_llm(rec).structured(PROMPT, {"thing": "x"}, Answer)
    assert err.value.category == "cyber"


@pytest.mark.parametrize(
    "text",
    ['{"verd', '{"verdict": "ok", "confidence": 1}'],
    ids=["cut-mid-json", "complete-json"],
)
async def test_truncated_output_is_an_error(text: str) -> None:
    rec = Recorder(
        body=_message(stop_reason="max_tokens", content=[{"type": "text", "text": text}])
    )
    with pytest.raises(LLMError, match="max_tokens"):
        await make_llm(rec).structured(PROMPT, {"thing": "x"}, Answer)


async def test_api_error_is_wrapped_without_prompt_text() -> None:
    rec = Recorder(
        status=400,
        body={"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}},
    )
    with pytest.raises(LLMError) as err:
        await make_llm(rec).structured(PROMPT, {"thing": "SECRET TENDER TEXT"}, Answer)
    assert "400" in str(err.value)
    assert "SECRET" not in str(err.value)


async def test_rate_limit_has_its_own_error() -> None:
    rec = Recorder(
        status=429,
        body={"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}},
    )
    with pytest.raises(LLMRateLimitError, match=LLMRateLimitError.RATE_LIMIT_MARK):
        await make_llm(rec).structured(PROMPT, {"thing": "x"}, Answer)


# --- FakeLLM -------------------------------------------------------------------------


async def test_fake_llm_scripts_answers_and_records_calls() -> None:
    fake = FakeLLM(
        {"unit": lambda v: Answer(verdict=v["thing"], confidence=1)},
    )
    result = await fake.structured(PROMPT, {"thing": "desk"}, Answer)
    assert result.output.verdict == "desk"
    assert result.usage.cost_usd == 0
    assert result.usage.model == "fake-llm"
    (call,) = fake.calls_for("unit")
    assert call.user == "Judge: desk"


async def test_fake_llm_without_script_or_with_wrong_type_errors() -> None:
    with pytest.raises(LLMError, match="no scripted answer"):
        await FakeLLM().structured(PROMPT, {"thing": "x"}, Answer)

    class Other(BaseModel):
        x: int

    with pytest.raises(LLMError, match="expected Answer"):
        await FakeLLM({"unit": Other(x=1)}).structured(PROMPT, {"thing": "x"}, Answer)


# --- credentials ---------------------------------------------------------------------


@pytest.fixture
def no_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """A machine with no key, no token and no `ant` sign-in."""
    for var in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_PROFILE",
        "ANTHROPIC_CONFIG_DIR",
    ):
        monkeypatch.delenv(var, raising=False)
    # Default profile store is under the home/config dir: make it an empty one.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))


async def test_missing_credentials_fail_fast_with_instructions(no_credentials: None) -> None:
    llm = AnthropicLLM("claude-opus-5-5")
    assert not llm.has_credentials
    with pytest.raises(LLMError, match="ant auth login"):
        llm.ensure_ready()
    # ...also mid-graph, as an LLMError rather than the SDK's TypeError
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        await llm.structured(PROMPT, {"thing": "x"}, Answer)


def test_api_key_from_settings_reaches_the_client(
    no_credentials: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.config import get_settings
    from core.llm import get_llm

    # .env is loaded into Settings, not os.environ; get_llm must pass it on.
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")  # .env may select another provider
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("LLM_FALLBACKS", "")  # .env may configure a chain
    get_settings.cache_clear()
    try:
        llm = get_llm()
        assert isinstance(llm, AnthropicLLM)
        assert llm.has_credentials
        llm.ensure_ready()
        assert "sk-test" not in repr(get_settings())  # SecretStr: never printed
    finally:
        get_settings.cache_clear()
