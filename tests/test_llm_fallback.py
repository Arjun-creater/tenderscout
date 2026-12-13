"""FallbackLLM: which errors move on to the next model, cooldowns, and how
get_llm() builds the chain from settings. Stub clients only."""

from collections.abc import Mapping
from typing import Any

import pytest
from pydantic import BaseModel

from core.llm import (
    LLMError,
    LLMRateLimitError,
    LLMResult,
    LLMUnavailableError,
    PromptSpec,
    Usage,
    parse_fallbacks,
)
from core.llm.fallback import Cooldowns, FallbackLLM


class Answer(BaseModel):
    verdict: str


PROMPT = PromptSpec(name="unit", version="v1", system="s", user_template="$x")


class Stub:
    """Answers, or raises, from a script; records how often it was called."""

    def __init__(self, name: str, *script: Exception | str, ready: bool = True) -> None:
        self.model_name = name
        self.script = list(script)
        self.calls = 0
        self.ready = ready

    def ensure_ready(self) -> None:
        if not self.ready:
            raise LLMError(f"no key for {self.model_name}")

    async def structured(
        self, prompt: PromptSpec, variables: Mapping[str, str], schema: type[Any]
    ) -> LLMResult[Any]:
        self.calls += 1
        step = self.script.pop(0) if self.script else "ok"
        if isinstance(step, Exception):
            raise step
        usage = Usage(model=self.model_name, prompt=prompt.ref)
        return LLMResult(output=schema(verdict=step), usage=usage)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def chain(*clients: Stub, clock: Clock | None = None) -> FallbackLLM:
    return FallbackLLM(list(clients), cooldown_s=60, cooldowns=Cooldowns(clock or Clock()))


async def ask(llm: FallbackLLM) -> LLMResult[Answer]:
    return await llm.structured(PROMPT, {"x": "y"}, Answer)


async def test_first_model_answers_when_it_can() -> None:
    a, b = Stub("a"), Stub("b")
    result = await ask(chain(a, b))
    assert result.usage.model == "a" and not result.usage.fallback_used
    assert (a.calls, b.calls) == (1, 0)


@pytest.mark.parametrize("error", [LLMRateLimitError("rate limit"), LLMUnavailableError("503")])
async def test_capacity_errors_move_to_the_next_model(error: Exception) -> None:
    a, b = Stub("a", error), Stub("b")
    llm = chain(a, b)
    result = await ask(llm)
    assert result.usage.model == "b" and result.usage.fallback_used
    assert llm.model_name == "a"  # what the analysis was configured with


async def test_other_errors_are_not_hidden_by_a_fallback() -> None:
    a, b = Stub("a", LLMError("answer did not match Answer")), Stub("b")
    with pytest.raises(LLMError, match="did not match"):
        await ask(chain(a, b))
    assert b.calls == 0


async def test_a_rate_limited_model_rests_then_comes_back() -> None:
    clock = Clock()
    a = Stub("a", LLMRateLimitError("rate limit", retry_after_s=None))
    b = Stub("b")
    llm = chain(a, b, clock=clock)

    await ask(llm)
    await ask(llm)  # within the 60 s rest: a is skipped, not called again
    assert (a.calls, b.calls) == (1, 2)

    clock.now += 61
    result = await ask(llm)
    assert result.usage.model == "a" and a.calls == 2


async def test_the_providers_wait_sets_the_rest() -> None:
    clock = Clock()
    a = Stub("a", LLMRateLimitError("rate limit", retry_after_s=3600))
    llm = chain(a, Stub("b"), clock=clock)
    await ask(llm)
    clock.now += 61
    assert (await ask(llm)).usage.model == "b"  # a daily cap: still resting


async def test_rest_is_shared_by_chains_using_the_same_cooldowns() -> None:
    # get_llm() builds a new chain per task; what one learns, the next uses.
    cooldowns = Cooldowns(Clock())
    a1 = Stub("a", LLMRateLimitError("rate limit"))
    await FallbackLLM([a1, Stub("b")], cooldowns=cooldowns).structured(PROMPT, {"x": "y"}, Answer)
    a2 = Stub("a")
    await FallbackLLM([a2, Stub("b")], cooldowns=cooldowns).structured(PROMPT, {"x": "y"}, Answer)
    assert a2.calls == 0


async def test_every_model_out_of_quota_is_a_rate_limit_error() -> None:
    a = Stub("a", LLMRateLimitError("rate limit"))
    b = Stub("b", LLMUnavailableError("503"))
    with pytest.raises(LLMRateLimitError, match="every model"):
        await ask(chain(a, b))  # the evals stop cleanly on this type


async def test_every_model_down_keeps_the_unavailable_error() -> None:
    a, b = Stub("a", LLMUnavailableError("503")), Stub("b", LLMUnavailableError("504"))
    with pytest.raises(LLMUnavailableError, match="504"):
        await ask(chain(a, b))


async def test_a_fallback_without_a_key_is_skipped() -> None:
    a, b = Stub("a", LLMRateLimitError("rate limit")), Stub("b", ready=False)
    llm = chain(a, b)
    llm.ensure_ready()  # one usable model is enough
    with pytest.raises(LLMRateLimitError):
        await ask(llm)
    assert b.calls == 0

    with pytest.raises(LLMError, match="no key for a"):
        chain(Stub("a", ready=False), Stub("b", ready=False)).ensure_ready()


def test_parse_fallbacks() -> None:
    assert parse_fallbacks(" gemini:gemini-3.5-flash-lite , groq:openai/gpt-oss-120b,") == [
        ("gemini", "gemini-3.5-flash-lite"),
        ("groq", "openai/gpt-oss-120b"),
    ]
    assert parse_fallbacks("") == []
    with pytest.raises(ValueError, match="provider:model"):
        parse_fallbacks("gpt-oss-120b")


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> Any:
    from core.config import get_settings

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_MODEL", "gemini-3.5-flash")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-real")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test-not-real")
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def test_get_llm_builds_the_chain_from_settings(settings_env: pytest.MonkeyPatch) -> None:
    from core.config import get_settings
    from core.llm import get_llm
    from core.llm.gemini_client import GeminiLLM

    settings_env.setenv(
        "LLM_FALLBACKS",
        "gemini:gemini-3.5-flash,gemini:gemini-3.5-flash-lite,groq:openai/gpt-oss-120b",
    )
    get_settings.cache_clear()
    llm = get_llm()
    assert isinstance(llm, FallbackLLM)
    # The main model listed again is dropped: it would only repeat its own error.
    assert llm.models == ["gemini-3.5-flash", "gemini-3.5-flash-lite", "openai/gpt-oss-120b"]
    assert "gsk-test" not in repr(get_settings())

    # Evals pin one model.
    assert isinstance(get_llm(fallbacks=False), GeminiLLM)


def test_no_fallbacks_configured_gives_the_plain_client(settings_env: pytest.MonkeyPatch) -> None:
    from core.config import get_settings
    from core.llm import get_llm
    from core.llm.gemini_client import GeminiLLM

    settings_env.setenv("LLM_FALLBACKS", "")
    get_settings.cache_clear()
    assert isinstance(get_llm(), GeminiLLM)
