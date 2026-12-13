"""FallbackLLM: several LLMClients behind one, tried in order.

Why: free tiers run out. Gemini's free quota is per model and per day, and
when it is spent every analysis failed with a rate-limit error. Each model
(and each provider) has its own quota, so the next one in the chain can
answer instead.

How it decides:
- LLMRateLimitError: the model is out of quota. Rest it (skip it) for the
  time the provider asked, or `cooldown_s`, and try the next one.
- LLMUnavailableError: overloaded, down, or the prompt is too big for it.
  Try the next one now; no rest, since the next request may be fine.
- Any other LLMError (bad JSON, refusal, truncation) is about this prompt,
  not capacity, and is raised: another model hiding it would make the
  failure harder to see.
- If every model is resting or fails, the last rate-limit error is raised,
  so callers that stop cleanly on a rate limit (the evals) still do.

Rest times live in a `Cooldowns` object shared by every chain in the
process (get_llm() builds a new chain per task), so after one task learns a
model is spent, the next one skips it straight away.

Every result's Usage records the model that answered, and `fallback_used`
when it wasn't the first, so audit_log and traces show which one ran.
`model_name` is the first model's: it is what the analysis was configured
with, and the per-call records show any fallback.
"""

import logging
import time
from collections.abc import Callable, Mapping, Sequence

from pydantic import BaseModel

from core.llm.client import (
    LLMClient,
    LLMError,
    LLMRateLimitError,
    LLMResult,
    LLMUnavailableError,
    PromptSpec,
)

log = logging.getLogger(__name__)


class Cooldowns:
    """Which models are resting, and until when (monotonic seconds)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._until: dict[str, float] = {}

    def resting(self, model: str) -> bool:
        return self._clock() < self._until.get(model, 0.0)

    def rest(self, model: str, seconds: float) -> None:
        self._until[model] = self._clock() + seconds

    def clear(self) -> None:
        self._until.clear()


COOLDOWNS = Cooldowns()  # process-wide; tests pass their own


class FallbackLLM:
    def __init__(
        self,
        clients: Sequence[LLMClient],
        *,
        cooldown_s: float = 60.0,
        cooldowns: Cooldowns | None = None,
    ) -> None:
        if not clients:
            raise ValueError("FallbackLLM needs at least one client")
        self._clients = list(clients)
        self._cooldown_s = cooldown_s
        self._cooldowns = cooldowns or COOLDOWNS

    @property
    def model_name(self) -> str:
        return self._clients[0].model_name

    @property
    def models(self) -> list[str]:
        return [c.model_name for c in self._clients]

    def _ready(self) -> list[LLMClient]:
        """Clients that have credentials. A fallback without a key is skipped,
        not an error: the chain still works with the models it can call."""
        ready = []
        for c in self._clients:
            try:
                c.ensure_ready()
            except LLMError:
                continue
            ready.append(c)
        return ready

    def ensure_ready(self) -> None:
        if not self._ready():
            # The first client's message says which key to set.
            self._clients[0].ensure_ready()

    async def structured[T: BaseModel](
        self, prompt: PromptSpec, variables: Mapping[str, str], schema: type[T]
    ) -> LLMResult[T]:
        clients = self._ready()
        if not clients:
            self._clients[0].ensure_ready()  # raises with the setup hint
        first = self._clients[0].model_name
        rate_limited: LLMRateLimitError | None = None
        unavailable: LLMUnavailableError | None = None
        for client in clients:
            model = client.model_name
            if self._cooldowns.resting(model):
                continue
            try:
                result = await client.structured(prompt, variables, schema)
            except LLMRateLimitError as exc:
                rest = exc.retry_after_s or self._cooldown_s
                self._cooldowns.rest(model, rest)
                log.warning("%s rate-limited; resting it %.0fs, trying the next model", model, rest)
                rate_limited = exc
                continue
            except LLMUnavailableError as exc:
                log.warning("%s unavailable (%s); trying the next model", model, exc)
                unavailable = exc
                continue
            if model != first:
                result = LLMResult(
                    output=result.output,
                    usage=result.usage.model_copy(update={"fallback_used": True}),
                )
            return result
        if unavailable is not None and rate_limited is None:
            raise unavailable
        # Some were out of quota (now or earlier, so resting): say "rate limit",
        # which batch callers treat as "stop and resume later".
        raise LLMRateLimitError(
            "rate limit reached on every model in the chain "
            f"({', '.join(c.model_name for c in clients)}). Try again later."
        ) from rate_limited or unavailable
