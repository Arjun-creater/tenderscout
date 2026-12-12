"""Provider-neutral LLM access. Agents import from here, never from a vendor SDK."""

from core.config import get_settings, llm_model
from core.llm.client import (
    LLMClient,
    LLMError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMResult,
    PromptSpec,
    Usage,
)


def get_llm() -> LLMClient:
    """The production client for LLM_PROVIDER, configured from settings.

    Vendor SDKs are imported here, lazily, so tests (which build FakeLLM
    directly) never load them.
    """
    s = get_settings()
    model = llm_model(s)
    if s.llm_provider == "gemini":
        from core.llm.gemini_client import GeminiLLM

        return GeminiLLM(
            model,
            api_key=s.gemini_api_key.get_secret_value() if s.gemini_api_key else None,
            max_tokens=s.llm_max_tokens,
            timeout_s=s.llm_timeout_s,
            free_tier=s.gemini_free_tier,
            fallback_model=s.gemini_fallback_model,
        )

    from core.llm.anthropic_client import AnthropicLLM

    return AnthropicLLM(
        model,
        max_tokens=s.llm_max_tokens,
        refusal_fallback=s.llm_refusal_fallback,
        timeout_s=s.llm_timeout_s,
        api_key=s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None,
    )


__all__ = [
    "LLMClient",
    "LLMError",
    "LLMRateLimitError",
    "LLMRefusalError",
    "LLMResult",
    "PromptSpec",
    "Usage",
    "get_llm",
]
