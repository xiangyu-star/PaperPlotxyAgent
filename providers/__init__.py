import os

from .llm_provider import LLMProvider, ProviderError, ConfigurationError, APIError
from .deepseek_provider import DeepSeekProvider
from .kimi_vision import KimiVisionProvider
from .openai_provider import OpenAIProvider


def get_text_provider(preferred: str | None = None) -> LLMProvider | None:
    """Return an initialized text-capable LLM provider.

    Priority: explicit `preferred` -> DEFAULT_LLM_PROVIDER env -> openai -> deepseek -> kimi.
    """
    choice = (preferred or os.environ.get("DEFAULT_LLM_PROVIDER", "")).strip().lower()
    order = [choice] if choice else []
    for name in ("openai", "deepseek", "kimi"):
        if name not in order:
            order.append(name)

    mapping = {
        "openai": OpenAIProvider,
        "gpt": OpenAIProvider,
        "deepseek": DeepSeekProvider,
        "kimi": KimiVisionProvider,
    }
    for name in order:
        cls = mapping.get(name)
        if not cls:
            continue
        try:
            return cls()
        except Exception:
            continue
    return None


def get_vision_provider(preferred: str | None = None) -> LLMProvider | None:
    """Return an initialized vision-capable LLM provider (OpenAI GPT Vision or Kimi Vision)."""
    choice = (preferred or os.environ.get("DEFAULT_VISION_PROVIDER", "") or os.environ.get("DEFAULT_LLM_PROVIDER", "")).strip().lower()
    order = [choice] if choice else []
    for name in ("openai", "kimi"):
        if name not in order:
            order.append(name)

    mapping = {
        "openai": OpenAIProvider,
        "gpt": OpenAIProvider,
        "kimi": KimiVisionProvider,
    }
    for name in order:
        cls = mapping.get(name)
        if not cls:
            continue
        try:
            return cls()
        except Exception:
            continue
    return None


__all__ = [
    "LLMProvider",
    "ProviderError",
    "ConfigurationError",
    "APIError",
    "OpenAIProvider",
    "DeepSeekProvider",
    "KimiVisionProvider",
    "get_text_provider",
    "get_vision_provider",
]
