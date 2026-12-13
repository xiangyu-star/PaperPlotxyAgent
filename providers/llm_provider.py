import os
from abc import ABC, abstractmethod
from pathlib import Path


class LLMProvider(ABC):
    @abstractmethod
    def analyze_figure(
        self,
        image_path: str | Path,
        caption_path: str | Path | None = None,
        methods_path: str | Path | None = None,
        output_path: str | Path | None = None,
    ) -> dict:
        ...

    @abstractmethod
    def chat(self, messages: list[dict], **kwargs) -> str:
        ...


class ProviderError(Exception):
    pass


class ConfigurationError(ProviderError):
    pass


class APIError(ProviderError):
    pass


class QuotaExhausted(APIError):
    """The provider reported a hard quota failure. Do not retry this invocation."""


class TokenBudgetReached(APIError):
    """The configured per-invocation reported usage threshold was reached."""
