"""LLMClient backed by the Anthropic Messages API.

Design notes (interview-relevant):
- Structured output via `messages.parse(output_format=Model)`: the API is
  constrained to emit JSON matching the Pydantic schema, and the SDK parses
  it. No "please answer in JSON" prompting, no regex-ing code fences.
- Effort, not temperature: current Claude models think adaptively; the
  `effort` setting (per prompt) trades depth for tokens.
- Refusal fallback: with `fallbacks="default"` (a beta), if the model
  declines on safety grounds the API re-runs the request on a fallback model
  inside the same call. Tender documents are benign, but a false-positive
  refusal would otherwise fail a whole analysis.
- Retries: the SDK already retries 429/5xx/timeouts with backoff
  (max_retries), so there is no retry loop here.
"""

import time
from collections.abc import Mapping
from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

from core.llm.client import (
    LLMError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMResult,
    LLMUnavailableError,
    PromptSpec,
    Usage,
)
from core.llm.pricing import cost_usd

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicLLM:
    def __init__(
        self,
        model: str,
        *,
        max_tokens: int = 16000,
        refusal_fallback: bool = True,
        timeout_s: float = 180.0,
        api_key: str | None = None,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._refusal_fallback = refusal_fallback
        # api_key=None lets the SDK resolve credentials itself
        # (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or an `ant auth login` profile).
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key, timeout=timeout_s, max_retries=3
        )

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def has_credentials(self) -> bool:
        c = self._client
        return any((c.api_key, c.auth_token, c.credentials))

    def ensure_ready(self) -> None:
        """Fail fast, with instructions, instead of the SDK's TypeError mid-graph."""
        if not self.has_credentials:
            raise LLMError(
                "No Anthropic credentials found. Either sign in with `ant auth login` "
                "(install: `brew install anthropics/tap/ant`), or put "
                "ANTHROPIC_API_KEY=... in .env (key from "
                "https://platform.claude.com/keys/api-keys)."
            )

    async def structured[T: BaseModel](
        self, prompt: PromptSpec, variables: Mapping[str, str], schema: type[T]
    ) -> LLMResult[T]:
        self.ensure_ready()
        kwargs: dict[str, Any] = {
            "model": self._model,
            "max_tokens": prompt.max_tokens or self._max_tokens,
            "system": prompt.system,
            "messages": [{"role": "user", "content": prompt.render(variables)}],
            "output_format": schema,
            "output_config": {"effort": prompt.effort},
        }
        if self._refusal_fallback:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"

        started = time.perf_counter()
        try:
            response = await self._client.beta.messages.parse(**kwargs)
        except anthropic.RateLimitError as exc:
            raise LLMRateLimitError(
                f"Anthropic rate limit reached after retries (request {exc.request_id})"
            ) from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                raise LLMUnavailableError(
                    f"Anthropic API unavailable: {exc.status_code} (request {exc.request_id})"
                ) from exc
            # Log-safe: status + request id, never the prompt (it holds tender text).
            raise LLMError(
                f"Anthropic API error {exc.status_code} (request {exc.request_id})"
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailableError("could not reach the Anthropic API") from exc
        except ValidationError as exc:
            # The SDK parses during the call, so an answer cut off at
            # max_tokens surfaces here as invalid JSON, before stop_reason
            # can be checked below.
            raise LLMError(
                f"{prompt.ref}: answer did not match {schema.__name__} "
                "(likely truncated at max_tokens)"
            ) from exc
        latency_ms = int((time.perf_counter() - started) * 1000)

        if response.stop_reason == "refusal":
            details = response.stop_details
            raise LLMRefusalError(getattr(details, "category", None) if details else None)
        if response.stop_reason == "max_tokens":
            raise LLMError(f"{prompt.ref}: output truncated at max_tokens; raise it")
        parsed = response.parsed_output
        if parsed is None:
            raise LLMError(f"{prompt.ref}: response did not contain the structured output")

        u = response.usage
        cache_read = u.cache_read_input_tokens or 0
        cache_write = u.cache_creation_input_tokens or 0
        answered_by = response.model  # differs from self._model if a fallback ran
        usage = Usage(
            model=answered_by,
            prompt=prompt.ref,
            input_tokens=u.input_tokens,
            output_tokens=u.output_tokens,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            # Approximation when a fallback ran: everything is priced at the
            # answering model's rate. Exact per-model billing is in the Console.
            cost_usd=cost_usd(
                answered_by,
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cache_read_tokens=cache_read,
                cache_write_tokens=cache_write,
            ),
            latency_ms=latency_ms,
            fallback_used=answered_by != self._model,
        )
        return LLMResult(output=parsed, usage=usage)
