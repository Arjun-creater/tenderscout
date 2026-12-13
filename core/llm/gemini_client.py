"""LLMClient backed by Google's Gemini API (official `google-genai` SDK).

Why a second provider: the live demo runs on Gemini's free tier, while
Claude stays available for best quality. Both sit behind the same
LLMClient interface, so no node, prompt or test changes with the provider.
That is the point of the interface, and the evals compare them directly.

Design notes:
- Structured output: we send the Pydantic model's full JSON Schema as
  `response_json_schema` and validate the answer with that same model. The
  schema is the contract on both sides, and a malformed answer fails here,
  loudly, rather than deep inside a node.
- Effort: our prompts carry an `effort`. Gemini's thinking controls differ
  between model generations (budgets vs levels), so we leave thinking at the
  model's default rather than map it badly; thinking tokens are counted in
  output_tokens. Temperature is also left at the model default.
- Free tier: Google may use free-tier prompts to improve its products. Only
  public tender text and synthetic demo data should go through it. Real
  customer data needs the paid tier (set GEMINI_FREE_TIER=false).
- Retries: the SDK retries 429 / 5xx with backoff (HttpRetryOptions). If the
  model is still overloaded (503/504), the request goes once to a lighter
  fallback model, and Usage.model / fallback_used record that it did.
"""

import time
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from google import genai
from google.genai import errors, types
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

# Finish reasons that mean "the model declined", as opposed to "it broke".
_REFUSALS = {
    types.FinishReason.SAFETY,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.SPII,
    types.FinishReason.RECITATION,
}


# A per-day quota resets at midnight Pacific; resting the model an hour
# between probes is cheap and avoids a 4-attempt retry on every call.
DAILY_QUOTA_REST_S = 3600.0


def _is_daily_quota(exc: errors.ClientError) -> bool:
    """Gemini's 429 names the quota it hit, e.g. ...RequestsPerDayPerProject...

    Only the quota ids are read (not the message, which can echo the request).
    """
    details = exc.details if isinstance(exc.details, dict) else {}
    for d in details.get("error", {}).get("details", []) or []:
        for v in d.get("violations", []) or []:
            if "PerDay" in str(v.get("quotaId", "")):
                return True
    return False


class GeminiLLM:
    def __init__(
        self,
        model: str,
        *,
        api_key: str | None = None,
        max_tokens: int = 16000,
        timeout_s: float = 180.0,
        free_tier: bool = True,
        fallback_model: str | None = None,
        client: Any = None,  # a genai.Client, or a stand-in in tests
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._free_tier = free_tier
        self._fallback_model = fallback_model
        self._has_key = bool(api_key) or client is not None
        self._client = client
        if client is None and api_key:
            self._client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=int(timeout_s * 1000),  # milliseconds in this SDK
                    retry_options=types.HttpRetryOptions(
                        attempts=4, http_status_codes=[429, 500, 502, 503, 504]
                    ),
                ),
            )

    @property
    def model_name(self) -> str:
        return self._model

    def ensure_ready(self) -> None:
        if not self._has_key:
            raise LLMError(
                "No Gemini API key. Create a free one at https://aistudio.google.com/apikey "
                "and put GEMINI_API_KEY=... (or GOOGLE_API_KEY=...) in .env."
            )

    async def structured[T: BaseModel](
        self, prompt: PromptSpec, variables: Mapping[str, str], schema: type[T]
    ) -> LLMResult[T]:
        self.ensure_ready()
        config = types.GenerateContentConfig(
            system_instruction=prompt.system,
            response_mime_type="application/json",
            response_json_schema=schema.model_json_schema(),
            max_output_tokens=prompt.max_tokens or self._max_tokens,
        )
        contents = prompt.render(variables)
        started = time.perf_counter()
        try:
            try:
                response = await self._client.aio.models.generate_content(
                    model=self._model, contents=contents, config=config
                )
            except errors.ServerError as exc:
                # Overloaded (503) or timed out server-side (504) even after the
                # SDK's retries: try the lighter fallback model once.
                if self._fallback_model is None or exc.code not in (503, 504):
                    raise
                response = await self._client.aio.models.generate_content(
                    model=self._fallback_model, contents=contents, config=config
                )
        except errors.ClientError as exc:
            if exc.code == 429:
                daily = _is_daily_quota(exc)
                raise LLMRateLimitError(
                    f"Gemini rate limit reached on {self._model} "
                    f"({'per-day' if daily else 'per-minute'} quota). Try again later.",
                    retry_after_s=DAILY_QUOTA_REST_S if daily else None,
                ) from exc
            # Status only: the message may echo the request, which holds tender text.
            raise LLMError(f"Gemini API error {exc.code}") from exc
        except errors.ServerError as exc:
            raise LLMUnavailableError(f"Gemini API unavailable: {exc.code}") from exc
        except errors.APIError as exc:
            raise LLMError(f"Gemini API error {exc.code}") from exc
        latency_ms = int((time.perf_counter() - started) * 1000)

        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason:
            raise LLMRefusalError(str(feedback.block_reason))
        if not response.candidates:
            raise LLMError(f"{prompt.ref}: Gemini returned no candidates")
        reason = response.candidates[0].finish_reason
        if reason in _REFUSALS:
            raise LLMRefusalError(reason.name if reason else None)
        if reason == types.FinishReason.MAX_TOKENS:
            raise LLMError(f"{prompt.ref}: output truncated at max_tokens; raise it")

        try:
            parsed = schema.model_validate_json(response.text or "")
        except ValidationError as exc:
            raise LLMError(f"{prompt.ref}: answer did not match {schema.__name__}") from exc

        u = response.usage_metadata
        out_tokens = (u.candidates_token_count or 0) + (u.thoughts_token_count or 0) if u else 0
        usage = Usage(
            # The alias (e.g. gemini-flash-latest) resolved to this exact version.
            model=response.model_version or self._model,
            prompt=prompt.ref,
            input_tokens=(u.prompt_token_count or 0) if u else 0,
            output_tokens=out_tokens,
            cache_read_tokens=(u.cached_content_token_count or 0) if u else 0,
            cost_usd=Decimal(0) if self._free_tier else None,
            latency_ms=latency_ms,
            fallback_used=self._fallback_model is not None
            and bool(response.model_version)
            and response.model_version.startswith(self._fallback_model),
        )
        return LLMResult(output=parsed, usage=usage)
