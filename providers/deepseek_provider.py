import json
import os
from pathlib import Path

import requests
from dotenv import load_dotenv

from .llm_provider import LLMProvider, ConfigurationError, APIError


class DeepSeekProvider(LLMProvider):
    def __init__(self, api_key: str | None = None, model: str = "deepseek-v4-flash"):
        load_dotenv()
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        if not self.api_key:
            raise ConfigurationError(
                "DEEPSEEK_API_KEY not set. Provide api_key or set DEEPSEEK_API_KEY environment variable."
            )
        self.model = model
        self.base_url = "https://api.deepseek.com"

    def analyze_figure(self, image_path, caption_path=None, methods_path=None, output_path=None):
        raise NotImplementedError("DeepSeek does not support figure analysis. Use KimiVisionProvider.")

    def chat(self, messages: list[dict], **kwargs) -> str:
        return self._call_api(messages, **kwargs)

    def _call_api(
        self, messages: list[dict], temperature: float = 0.1, max_tokens: int = 4096, timeout: int = 120
    ) -> str:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        try:
            endpoint = f"{self.base_url.rstrip('/')}/v1/chat/completions"
            resp = requests.post(
                endpoint,
                headers=headers,
                json=payload,
                timeout=timeout,
                proxies={"http": "", "https": ""},
            )
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if not choices:
                raise APIError("No choices in API response")
            return choices[0]["message"]["content"]
        except requests.exceptions.Timeout:
            raise APIError("DeepSeek API request timed out")
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code
            body = e.response.text[:500]
            if status == 401:
                raise APIError(f"DeepSeek API authentication failed (401): {body}")
            elif status == 403:
                raise APIError(f"DeepSeek API permission denied (403): {body}")
            elif status == 429:
                raise APIError(f"DeepSeek API rate limited (429): {body}")
            elif status >= 500:
                raise APIError(f"DeepSeek API server error ({status}): {body}")
            raise APIError(f"DeepSeek API HTTP error {status}: {body}")
        except requests.exceptions.RequestException as e:
            raise APIError(f"DeepSeek API request failed: {e}")
