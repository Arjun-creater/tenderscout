"""The one interface every agent uses to call an LLM.

Agents depend on `LLMClient` (a Protocol), never on a vendor SDK, so the
provider can be swapped (AnthropicLLM today) and tests run on FakeLLM with no
network and no key. The interface is deliberately narrow: our nodes only ever
need "this prompt + these inputs -> an instance of this Pydantic model", so
that's the only method.

Every call returns a `Usage` record next to the parsed output; the agents
layer writes it to audit_log (tokens, cost, latency, model, prompt version).
"""

import string
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, Field

Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass(frozen=True)
class PromptSpec:
    """A versioned prompt. Instances live in agents/prompts/.

    `user_template` uses $placeholders (string.Template), not {braces}, so a
    prompt can show JSON examples without escaping every brace.
    """

    name: str
    version: str
    system: str
    user_template: str
    # How hard the model thinks. Per prompt: extraction deserves more effort
    # than a yes/no similarity judgement.
    effort: Effort = "medium"
    max_tokens: int | None = None  # None: the client's default

    @property
    def ref(self) -> str:
        """e.g. 'extract_requirements@v1', as stored in audit_log."""
        return f"{self.name}@{self.version}"

    def render(self, variables: Mapping[str, str]) -> str:
        # substitute() (not safe_substitute): a missing variable is a bug that
        # should fail loudly, not a literal "$tender_text" sent to the model.
        return string.Template(self.user_template).substitute(variables)


class Usage(BaseModel):
    """What one LLM call cost. Written to audit_log by the agents layer."""

    model: str = Field(description="The model that actually answered (a fallback, if one ran).")
    prompt: str = Field(description="PromptSpec.ref, e.g. 'extract_requirements@v1'.")
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: Decimal | None = Field(
        default=None, description="None if the model isn't in the price table."
    )
    latency_ms: int = 0
    fallback_used: bool = False


@dataclass(frozen=True)
class LLMResult[T: BaseModel]:
    output: T
    usage: Usage


class LLMError(Exception):
    """The call failed or returned something unusable (API error, truncation, bad JSON)."""


class LLMRateLimitError(LLMError):
    """The provider's rate limit or quota was hit, even after retries.

    Its own type because callers treat it differently from a broken call: a
    batch job (the evals) should stop and resume later, not record a failure.
    The message says which limit, so it is safe to show and log.
    """

    RATE_LIMIT_MARK = "rate limit"  # every message contains this, for errors kept as text

    def __init__(self, message: str, *, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        # How long the provider says to wait, when it says (a per-day cap is
        # hours, a per-minute one seconds). FallbackLLM rests the model this long.
        self.retry_after_s = retry_after_s


class LLMUnavailableError(LLMError):
    """The provider is overloaded or down (5xx), or the request is too big for it.

    Not the caller's fault and not about this prompt: another provider may
    well answer, so FallbackLLM moves on instead of failing.
    """


class LLMRefusalError(LLMError):
    """The model (and any fallback) declined the request on safety grounds."""

    def __init__(self, category: str | None) -> None:
        super().__init__(f"model refused (category: {category or 'unspecified'})")
        self.category = category


class LLMClient(Protocol):
    @property
    def model_name(self) -> str: ...

    def ensure_ready(self) -> None:
        """Raise LLMError if the client can't make calls (e.g. no credentials)."""
        ...

    async def structured[T: BaseModel](
        self, prompt: PromptSpec, variables: Mapping[str, str], schema: type[T]
    ) -> LLMResult[T]:
        """Render `prompt` with `variables`; return the answer parsed as `schema`."""
        ...
