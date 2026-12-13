"""LLMClient backed by Groq's OpenAI-compatible chat API, over plain httpx.

Why Groq: a second free tier with its own quotas, so when Gemini's free
quota runs out the analysis can carry on (see FallbackLLM). It serves
open-weight models (e.g. openai/gpt-oss-120b) on fast custom hardware.

Design notes:
- No SDK: the API is the OpenAI chat-completions shape, one POST. httpx is
  already a dependency and keeps this client ~150 lines with no new package.
- Structured output: `response_format: json_schema` with the Pydantic
  model's JSON Schema, validated here with that same model, as in GeminiLLM.
  `strict` is off because strict mode demands every field be required and
  forbids defaults, which our schemas use; validation is our backstop.
- Effort maps to `reasoning_effort` on reasoning models (gpt-oss), which
  accept low / medium / high only.
- Errors keep the prompt out: status codes only, never the response body
  (it can echo the request) and never the key.
- Free tier: like Gemini's, use it for public tender text and synthetic data
  only (see docs/design-notes.md).
"""

import asyncio
import time
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from core.llm.client import (
    LLMError,
    LLMRateLimitError,
    LLMResult,
    LLMUnavailableError,
    PromptSpec,
    Usage,
)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
_EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}
# A 429 that asks us to wait this long or less is waited out here; longer
# waits (a daily cap) go up to the caller, i.e. to the next model in the chain.
MAX_WAIT_S = 20.0


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return float(response.headers["retry-after"])
    except (KeyError, ValueError):
        return None


class GroqLLM:
    def __init__(
        self,
        model: str,
        *,
        api_key: str | None = None,
        max_tokens: int = 16000,
        timeout_s: float = 180.0,
        free_tier: bool = True,
        attempts: int = 3,
        client: httpx.AsyncClient | None = None,  # tests pass one with a MockTransport
    ) -> None:
        self._model = model
        self._api_key = api_key
        self._max_tokens = max_tokens
        self._timeout_s = timeout_s
        self._free_tier = free_tier
        self._attempts = attempts
        self._client = client

    @property
    def model_name(self) -> str:
        return self._model

    def ensure_ready(self) -> None:
        if not self._api_key:
            raise LLMError(
                "No Groq API key. Create a free one at https://console.groq.com/keys "
                "and put GROQ_API_KEY=... in .env."
            )

    def _body(
        self, prompt: PromptSpec, variables: Mapping[str, str], schema: type[BaseModel]
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.render(variables)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "schema": schema.model_json_schema(),
                    "strict": False,
                },
            },
            "max_completion_tokens": prompt.max_tokens or self._max_tokens,
        }
        if "gpt-oss" in self._model:
            body["reasoning_effort"] = _EFFORT[prompt.effort]
        return body

    async def _post(self, body: dict[str, Any]) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        if self._client is not None:
            return await self._client.post(GROQ_URL, json=body, headers=headers)
        async with httpx.AsyncClient(timeout=self._timeout_s) as client:
            return await client.post(GROQ_URL, json=body, headers=headers)

    async def _send(self, body: dict[str, Any]) -> httpx.Response:
        """POST, waiting out short rate limits and retrying 5xx with backoff."""
        for attempt in range(1, self._attempts + 1):
            try:
                response = await self._post(body)
            except httpx.TransportError as exc:
                if attempt == self._attempts:
                    raise LLMUnavailableError("could not reach the Groq API") from exc
                await asyncio.sleep(2**attempt)
                continue
            status = response.status_code
            last = attempt == self._attempts
            if status == 429:
                wait = _retry_after(response)
                if last or wait is None or wait > MAX_WAIT_S:
                    raise LLMRateLimitError(
                        f"Groq rate limit reached on {self._model}. Try again later.",
                        retry_after_s=wait,
                    )
                await asyncio.sleep(wait)
                continue
            if status >= 500 or status == 498:  # 498: Groq's "capacity exceeded"
                if last:
                    raise LLMUnavailableError(f"Groq API unavailable: {status}")
                await asyncio.sleep(2**attempt)
                continue
            return response
        raise AssertionError("unreachable")  # the loop always returns or raises

    async def structured[T: BaseModel](
        self, prompt: PromptSpec, variables: Mapping[str, str], schema: type[T]
    ) -> LLMResult[T]:
        self.ensure_ready()
        started = time.perf_counter()
        response = await self._send(self._body(prompt, variables, schema))
        latency_ms = int((time.perf_counter() - started) * 1000)

        if response.status_code == 413:
            # The prompt is over this model's per-request or per-minute token
            # limit (free tiers are small). Another model may take it.
            raise LLMUnavailableError(f"{prompt.ref}: request too large for Groq {self._model}")
        if response.status_code == 401:
            raise LLMError("Groq rejected the API key (GROQ_API_KEY)")
        if response.status_code >= 400:
            raise LLMError(f"Groq API error {response.status_code}")

        data = response.json()
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            raise LLMError(f"{prompt.ref}: output truncated at max_tokens; raise it")
        content = (choice.get("message") or {}).get("content") or ""
        try:
            parsed = schema.model_validate_json(content)
        except ValidationError as exc:
            raise LLMError(f"{prompt.ref}: answer did not match {schema.__name__}") from exc

        u = data.get("usage") or {}
        usage = Usage(
            model=data.get("model") or self._model,
            prompt=prompt.ref,
            input_tokens=u.get("prompt_tokens", 0),
            output_tokens=u.get("completion_tokens", 0),  # includes reasoning tokens
            cache_read_tokens=(u.get("prompt_tokens_details") or {}).get("cached_tokens", 0),
            cost_usd=Decimal(0) if self._free_tier else None,
            latency_ms=latency_ms,
        )
        return LLMResult(output=parsed, usage=usage)
