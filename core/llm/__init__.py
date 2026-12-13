"""Provider-neutral LLM access. Agents import from here, never from a vendor SDK."""

from core.config import Settings, get_settings, llm_model
from core.llm.client import (
    LLMClient,
    LLMError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMResult,
    LLMUnavailableError,
    PromptSpec,
    Usage,
)


def build_client(provider: str, model: str, s: Settings | None = None) -> LLMClient:
    """One provider's client, configured from settings.

    Vendor SDKs are imported here, lazily, so tests (which build FakeLLM
    directly) never load them.
    """
    s = s or get_settings()
    if provider == "gemini":
        from core.llm.gemini_client import GeminiLLM

        return GeminiLLM(
            model,
            api_key=s.gemini_api_key.get_secret_value() if s.gemini_api_key else None,
            max_tokens=s.llm_max_tokens,
            timeout_s=s.llm_timeout_s,
            free_tier=s.gemini_free_tier,
            fallback_model=s.gemini_fallback_model,
        )
    if provider == "groq":
        from core.llm.groq_client import GroqLLM

        return GroqLLM(
            model,
            api_key=s.groq_api_key.get_secret_value() if s.groq_api_key else None,
            max_tokens=s.llm_max_tokens,
            timeout_s=s.llm_timeout_s,
            free_tier=s.groq_free_tier,
        )
    if provider == "anthropic":
        from core.llm.anthropic_client import AnthropicLLM

        return AnthropicLLM(
            model,
            max_tokens=s.llm_max_tokens,
            refusal_fallback=s.llm_refusal_fallback,
            timeout_s=s.llm_timeout_s,
            api_key=s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None,
        )
    raise ValueError(f"unknown LLM provider {provider!r} (anthropic, gemini or groq)")


def parse_fallbacks(spec: str) -> list[tuple[str, str]]:
    """'gemini:gemini-3.5-flash-lite,groq:openai/gpt-oss-120b' -> [(provider, model), ...].

    Split on the first colon only: model ids may contain '/' (and could contain ':').
    """
    pairs = []
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        provider, sep, model = item.partition(":")
        if not sep or not model.strip():
            raise ValueError(f"LLM_FALLBACKS entry {item!r} must be provider:model")
        pairs.append((provider.strip(), model.strip()))
    return pairs


def get_llm(*, fallbacks: bool = True) -> LLMClient:
    """The production client for LLM_PROVIDER / LLM_MODEL.

    With LLM_FALLBACKS set (and `fallbacks` left on), it is a FallbackLLM that
    tries those models in order when the main one is rate-limited or down.
    Evals pass fallbacks=False: a run's score must belong to one model.
    """
    s = get_settings()
    main = build_client(s.llm_provider, llm_model(s), s)
    chain = parse_fallbacks(s.llm_fallbacks) if fallbacks else []
    if not chain:
        return main
    from core.llm.fallback import FallbackLLM

    seen = {main.model_name}
    clients = [main]
    for provider, model in chain:
        if model not in seen:  # the main model listed again would only repeat its error
            seen.add(model)
            clients.append(build_client(provider, model, s))
    return FallbackLLM(clients, cooldown_s=s.llm_fallback_cooldown_s)


__all__ = [
    "LLMClient",
    "LLMError",
    "LLMRateLimitError",
    "LLMRefusalError",
    "LLMResult",
    "LLMUnavailableError",
    "PromptSpec",
    "Usage",
    "build_client",
    "get_llm",
    "parse_fallbacks",
]
