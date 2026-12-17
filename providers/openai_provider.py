import errno
import hashlib
import json
import os
import re
import random
import ssl
import time
import uuid
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from dotenv import load_dotenv
from urllib3.exceptions import SSLError as Urllib3SSLError

from tools.network_routes import valid_proxy
from tools.pipeline_status import provider_event
from .kimi_vision import FIGURE_ANALYSIS_SYSTEM_PROMPT
from .llm_provider import LLMProvider, ConfigurationError, APIError, QuotaExhausted, TokenBudgetReached


_TLS_ERRORS = (ssl.SSLError, Urllib3SSLError, requests.exceptions.SSLError)
_RETRYABLE_INTERRUPTION = ("tls_interrupted", "connection_reset")


def _connection_interruption(exc: Exception) -> str | None:
    """Distinguish socket interruption from a TLS negotiation or trust failure."""
    pending = [exc]
    seen = set()
    tls_error = eof = reset = False
    while pending:
        error = pending.pop()
        if id(error) in seen:
            continue
        seen.add(id(error))

        if isinstance(error, _TLS_ERRORS):
            tls_error = True
            reason = getattr(error, "reason", None)
            text = str(error).replace("_", " ").lower()
            if (
                isinstance(error, ssl.SSLCertVerificationError)
                or (isinstance(reason, str) and reason != "UNEXPECTED_EOF_WHILE_READING")
                or re.search(
                    r"certificate (?:verif(?:y|ication) failed|required|unknown|has expired)|"
                    r"self.signed certificate|hostname (?:mismatch|.+doesn't match)|"
                    r"wrong version number|unsupported protocol|protocol version|handshake failure",
                    text,
                )
            ):
                return "tls_error"
            eof = eof or (
                isinstance(error, ssl.SSLEOFError)
                or reason == "UNEXPECTED_EOF_WHILE_READING"
                or "unexpected eof while reading" in text
                or "eof occurred in violation of protocol" in text
            )
        if isinstance(error, OSError):
            reset = reset or (
                isinstance(error, ConnectionResetError)
                or error.errno == errno.ECONNRESET
                or getattr(error, "winerror", None) == 10054
            )
        if isinstance(error, (requests.ConnectionError, *_TLS_ERRORS)):
            reset = reset or bool(re.search(
                r"connection reset by peer|forcibly closed by the remote host", str(error), re.I,
            ))

        # requests and urllib3 wrap socket and SSL exceptions in several forms.
        nested = (error.__cause__ or error.__context__, getattr(error, "reason", None),
                  getattr(error, "original_error", None), *error.args)
        pending.extend(item for item in nested if isinstance(item, Exception))

    if tls_error:
        return "tls_interrupted" if eof or reset else "tls_error"
    return "connection_reset" if reset else None


def request_failure(exc: Exception) -> tuple[str, bool]:
    """Report a safe category and whether one delayed planner retry is useful."""
    if not isinstance(exc, (APIError, requests.RequestException, TimeoutError, ConnectionError, *_TLS_ERRORS)):
        return type(exc).__name__, False
    cause = exc
    for _ in range(6):
        if isinstance(cause, requests.HTTPError) and cause.response is not None:
            status = cause.response.status_code
            if status in (400, 413, 422) and re.search(
                    r"context.length|context.window|too many tokens|maximum context|input too long",
                    cause.response.text[:1000], re.I):
                return "context_limit", False
            # Rate limits and billing errors are already handled by _post_with_rate_limit.
            return f"HTTP {status}", status in (408, 500, 502, 503, 504)
        if isinstance(cause, (requests.ConnectionError, ConnectionResetError, *_TLS_ERRORS)):
            interruption = _connection_interruption(cause)
            if interruption:
                return interruption, interruption in _RETRYABLE_INTERRUPTION
        if isinstance(cause, (requests.Timeout, TimeoutError)):
            return "request_timeout", True
        if isinstance(cause, (requests.ConnectionError, ConnectionError)):
            return "connection_error", True
        if isinstance(cause, requests.exceptions.ChunkedEncodingError):
            return "interrupted_response", True
        if isinstance(cause, (json.JSONDecodeError, requests.exceptions.JSONDecodeError)):
            return "invalid_json_response", True
        cause = cause.__cause__ or cause.__context__
        if cause is None:
            break
    if str(exc).startswith("Provider requested an extended cooldown"):
        return "extended_cooldown", False
    if str(exc).startswith("No choices in OpenAI API response"):
        return "empty_response", True
    return type(exc).__name__, False


def _cooldown(response: requests.Response, attempt: int) -> float:
    header = response.headers.get("Retry-After", "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", header):
        return float(header)
    if header:
        try:
            after = parsedate_to_datetime(header)
            if after.tzinfo is not None:
                return max(1.0, after.timestamp() - time.time())
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    millis = response.headers.get("retry-after-ms", "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", millis):
        return float(millis) / 1000
    hint = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s|m)\b", response.text, re.I)
    if hint:
        return float(hint[1]) * {"ms": 0.001, "s": 1.0, "m": 60.0}[hint[2].lower()]
    # Allow a longer quiet period on sustained pressure, without adding calls.
    return (10, 30, 120)[attempt]


def _transport_label(exc):
    if isinstance(exc, requests.ConnectTimeout):
        return "connect_timeout"
    if isinstance(exc, requests.ReadTimeout):
        return "read_timeout"
    if isinstance(exc, requests.Timeout):
        return "request_timeout"
    return _connection_interruption(exc) or "connection_error"


_BALANCE_CODES = frozenset({"insufficient_quota", "insufficient_user_quota", "insufficient_token_quota",
                            "billing_hard_limit_reached"})


def _denial_category(response):
    """Record only a fixed category. Never copy a provider message or retry a denial."""
    if response.status_code == 401:
        return "authentication_required"
    body = getattr(response, "content", None)
    if not isinstance(body, bytes):
        return "access_denied"
    body = body[:4096]
    if re.search(br"^\s*(?:<!doctype\s+html\b|<html\b)", body, re.I):
        return "http_403_html"
    try:
        obj = json.loads(body)
    except (UnicodeError, ValueError, RecursionError):
        return "access_denied"
    error = obj.get("error", obj) if isinstance(obj, dict) else None
    if not isinstance(error, dict):
        return "access_denied"
    groups = {
        "authentication_required": {"invalid_api_key", "authentication_error", "token_expired"},
        "insufficient_permissions": {"permission_denied", "insufficient_permissions", "model_not_allowed"},
        "billing_restriction": _BALANCE_CODES,
        "request_policy": {"content_policy_violation", "policy_violation", "content_filter"},
        "request_size": {"payload_too_large", "request_too_large", "context_length_exceeded"},
        "rate_limit": {"rate_limit_exceeded", "rate_limit_error"},
    }
    for field in ("code", "type"):
        value = error.get(field)
        if isinstance(value, str):
            for category, codes in groups.items():
                if value.lower() in codes:
                    return category
    return "http_403_json"


def _observed_post(endpoint, request):
    """Only report actual transport boundaries and fixed categories, never request data."""
    provider_event("request")
    reason = ""
    try:
        response = requests.post(endpoint, allow_redirects=False, **request)
        if response.status_code in (400, 401, 402, 403, 429):
            category = _denial_category(response)
            if category == "billing_restriction":
                reason = category
                raise QuotaExhausted("Insufficient provider quota for this request. Check billing before retrying.")
            if response.status_code in (401, 403):
                reason = category
        if response.status_code == 429:
            reason = "rate_limit"
        elif response.status_code in (500, 502, 503, 504):
            reason = "server_error"
        return response
    except requests.RequestException as exc:
        reason = _transport_label(exc)
        raise
    finally:
        provider_event("finished", reason=reason)


def wait_for_retry(delay, reason):
    provider_event("retry_wait", reason=reason, delay=delay)
    try:
        time.sleep(delay)
    finally:
        provider_event("finished")


def _post_with_rate_limit(endpoint: str, *, usage=None, planner_preview=None, **kwargs) -> requests.Response:
    """Wait at the request boundary. Do not replay tools or retry billing failures."""
    waited = 0.0
    transport_delays = iter((2, 8))
    # Apply only on the wire. Neither message history nor replay logs own the image.
    extra = planner_preview if not (usage or {}).get("preview_disabled") else None
    for attempt in range(4):
        request = kwargs
        if extra:
            payload = kwargs["json"]
            key = "input" if "input" in payload else "messages"
            request = dict(kwargs, json={**payload, key: [*payload[key], extra]})
        while True:
            try:
                response = _observed_post(endpoint, request)
                break
            except requests.ConnectionError as exc:
                if _connection_interruption(exc) not in _RETRYABLE_INTERRUPTION:
                    raise
                delay = next(transport_delays, None)
                if delay is None:
                    raise
                wait_for_retry(delay, _transport_label(exc))
        if 300 <= response.status_code < 400:
            raise APIError("Provider endpoint returned a redirect")
        if response.status_code in (400, 402, 403, 429) and re.search(
                r"insufficient_quota|billing_hard_limit|quota exhausted|insufficient balance|"
                r"insufficient credits|余额不足|额度已用尽", response.text, re.I):
            raise QuotaExhausted("Insufficient provider quota for this request. Check billing before retrying.")
        if extra and response.status_code in (400, 413, 415, 422, 429):
            extra = None
            if usage is not None:
                usage["preview_fallbacks"] = usage.get("preview_fallbacks", 0) + 1
                # A busy route or oversized payload says nothing about the next image.
                if response.status_code == 415 or (
                    response.status_code in (400, 422) and re.search(
                        r"(?:unsupported|does not support|not supported|not allowed).{0,60}(?:image|vision)|"
                        r"(?:image|vision).{0,60}(?:unsupported|not supported|not allowed)",
                        response.text[:1000], re.I,
                    )
                ):
                    usage["preview_disabled"] = True
            if response.status_code != 429:
                continue
        if extra and response.status_code == 200 and usage is not None:
            usage["planner_previews"] = usage.get("planner_previews", 0) + 1
        if response.status_code != 429:
            return response
        if usage is not None:
            usage["rate_limits"] = usage.get("rate_limits", 0) + 1
        if attempt == 3:
            return response
        delay = max(1, _cooldown(response, attempt)) + random.uniform(0.1, 1.5)
        if waited + delay > 600:
            raise APIError("Provider requested an extended cooldown. Resume from the saved stage later.")
        waited += delay
        if usage is not None:
            usage["cooldown_seconds"] = round(usage.get("cooldown_seconds", 0) + delay, 1)
        wait_for_retry(delay, "rate_limit")
    raise AssertionError("Unexpected retry state")


class OpenAIProvider(LLMProvider):
    """OpenAI / GPT provider supporting both text chat and vision figure analysis.

    Supports official OpenAI endpoints as well as any OpenAI-compatible proxy
    via OPENAI_BASE_URL. Respects system proxy settings unless OPENAI_DISABLE_PROXY=1.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        reasoning_effort: str | None = None,
    ):
        load_dotenv()
        self.api_key = (api_key or os.environ.get("OPENAI_API_KEY", "")).strip()
        if not self.api_key:
            raise ConfigurationError(
                "OPENAI_API_KEY not set. Provide api_key or set OPENAI_API_KEY environment variable."
            )
        self.model = (model or os.environ.get("OPENAI_MODEL", "gpt-6.2-sol")).strip()
        self.strict_model = os.environ.get("OPENAI_STRICT_MODEL") == "1"
        self.reasoning_effort = (
            reasoning_effort
            if reasoning_effort is not None
            else os.environ.get("OPENAI_REASONING_EFFORT", "high")
        ).strip()
        self.base_url = (
            base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        ).strip().rstrip("/")
        self.disable_proxy = os.environ.get("OPENAI_DISABLE_PROXY", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        self._model_proxy = os.environ.get("OPENAI_HTTPS_PROXY", "").strip()
        if self._model_proxy and not self.disable_proxy:
            if not valid_proxy(self._model_proxy) or not self.base_url.lower().startswith("https://"):
                raise ConfigurationError("Use an HTTPS model endpoint and a proxy URL with host and port only.")

    def _routing(self):
        """Route only model calls. Leave source discovery and job scripts alone."""
        if self.disable_proxy:
            return {"proxies": {"http": "", "https": ""}}
        if self._model_proxy:
            return {"proxies": {"https": self._model_proxy}}
        return {}

    def start_usage_window(self, token_limit=0):
        if token_limit < 0:
            raise ValueError("max_reported_tokens cannot be negative")
        self.usage = {"input": 0, "output": 0, "total": 0, "cached_input": 0,
                      "unreported_responses": 0, "limit": token_limit}

    def _before_request(self):
        if not hasattr(self, "usage"):
            self.start_usage_window()
        if self.usage.get("profile_mismatch"):
            raise APIError("Provider response did not match the requested model or reasoning effort")
        if self.usage["limit"] and self.usage["total"] >= self.usage["limit"]:
            raise TokenBudgetReached("Reported token limit reached")

    def _record_usage(self, data):
        if self.strict_model:
            reasoning = data.get("reasoning")
            effort = reasoning.get("effort") if isinstance(reasoning, dict) else None
            if data.get("model") != self.model or (self.reasoning_effort and effort != self.reasoning_effort):
                self.usage["profile_mismatch"] = True
                raise APIError("Provider response did not match the requested model or reasoning effort")
            self.usage["verified_responses"] = self.usage.get("verified_responses", 0) + 1
        usage = data.get("usage") or {}
        if not isinstance(usage, dict) or not usage:
            self.usage["unreported_responses"] += 1
            return
        def count(value):
            return value if isinstance(value, int) and value >= 0 else 0
        inputs = count(usage.get("input_tokens", usage.get("prompt_tokens")))
        outputs = count(usage.get("output_tokens", usage.get("completion_tokens")))
        details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
        if isinstance(details, dict):
            self.usage["cached_input"] += count(details.get("cached_tokens"))
        self.usage["input"] += inputs
        self.usage["output"] += outputs
        self.usage["total"] += count(usage.get("total_tokens")) or inputs + outputs

    def _uses_max_completion_tokens(self) -> bool:
        m = self.model.lower()
        return m.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6"))

    def _supports_reasoning_effort(self) -> bool:
        m = self.model.lower()
        return m.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6"))

    def _should_use_responses_api(self, has_tools: bool) -> bool:
        m = self.model.lower()
        return (
            self._supports_reasoning_effort()
            and bool(self.reasoning_effort)
            and self.reasoning_effort.lower() != "none"
            and m.startswith(("gpt-5", "gpt-6"))
        )

    def _chat_with_tools_responses(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        tool_choice: str | dict,
        max_tokens: int,
        timeout: int,
        planner_preview: dict | None = None,
        staged_planning: bool = False,
    ) -> dict:
        """Use OpenAI /v1/responses so gpt-6.2-sol supports reasoning_effort=high + function tools."""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        instructions_parts: list[str] = []
        input_items: list[dict] = []

        for msg in messages:
            role = msg.get("role")
            if role == "system":
                if msg.get("content"):
                    instructions_parts.append(str(msg["content"]))
            elif role == "user":
                input_items.append({"role": "user", "content": msg.get("content", "")})
            elif role == "assistant":
                raw_items = msg.get("_responses_output")
                if raw_items:
                    input_items.extend(raw_items)
                else:
                    if msg.get("content"):
                        input_items.append({"role": "assistant", "content": msg["content"]})
                    for tc in msg.get("tool_calls") or []:
                        input_items.append(
                            {
                                "type": "function_call",
                                "call_id": tc["id"],
                                "name": tc["function"]["name"],
                                "arguments": tc["function"].get("arguments") or "{}",
                            }
                        )
            elif role == "tool":
                input_items.append(
                    {
                        "type": "function_call_output",
                        "call_id": msg["tool_call_id"],
                        "output": str(msg.get("content", "")),
                    }
                )

        resp_tools = []
        for t in tools or []:
            if t.get("type") == "function" and "function" in t:
                fn = t["function"]
                resp_tools.append(
                    {
                        "type": "function",
                        "name": fn["name"],
                        "description": fn.get("description", ""),
                        # Responses can normalize optional inputs to required fields.
                        # Preserve the registry's optional/default arguments and
                        # free-form parameter maps unless a tool explicitly opts in.
                        # This setting is independent of model/effort verification.
                        "strict": fn.get("strict", False),
                        "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
                    }
                )
            else:
                resp_tools.append(t)

        payload: dict = {
            "model": self.model,
            "input": input_items,
            "max_output_tokens": max_tokens,
            "reasoning": {"effort": self.reasoning_effort},
        }
        if instructions_parts:
            payload["instructions"] = "\n\n".join(instructions_parts)
        if resp_tools:
            payload["tools"] = resp_tools
            payload["tool_choice"] = tool_choice

        base = self.base_url
        if base.endswith("/chat/completions"):
            endpoint = base[: -len("/chat/completions")] + "/responses"
        elif base.endswith("/responses"):
            endpoint = base
        else:
            endpoint = f"{base}/responses"

        req_kwargs: dict = {
            "headers": headers,
            "json": payload,
            "timeout": timeout,
        }
        req_kwargs.update(self._routing())

        last_exc: Exception | None = None
        data: dict | None = None
        for attempt in range(1, 4):
            try:
                self._before_request()
                resp = _post_with_rate_limit(endpoint, usage=self.usage, planner_preview=planner_preview, **req_kwargs)
                if resp.status_code in (500, 502, 503, 504) and attempt < 3:
                    wait_for_retry(2 * attempt, "server_error")
                    continue
                resp.raise_for_status()
                data = resp.json()
                self._record_usage(data)
                break
            except (requests.exceptions.SSLError, requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                last_exc = e
                # The staged planner can ask for a smaller next action. Repeating a
                # long generation here first would consume several full timeouts.
                if staged_planning and isinstance(e, requests.ReadTimeout):
                    raise APIError("OpenAI Responses API read timed out") from e
                if _connection_interruption(e):
                    raise APIError(f"OpenAI Responses API request failed: {e}") from e
                if attempt < 3:
                    wait_for_retry(2 * attempt, _transport_label(e))
                    continue
                if isinstance(e, requests.exceptions.Timeout):
                    raise APIError("OpenAI Responses API request timed out")
                raise APIError(f"OpenAI Responses API request failed after retries: {e}")
            except requests.exceptions.HTTPError as e:
                status = e.response.status_code if e.response is not None else "unknown"
                body = e.response.text[:600] if e.response is not None else ""
                raise APIError(f"OpenAI Responses API HTTP error {status}: {body}")
            except requests.exceptions.RequestException as e:
                raise APIError(f"OpenAI Responses API request failed: {e}")
        if data is None:
            raise APIError(f"OpenAI Responses API request failed: {last_exc}")

        output_items = data.get("output") or []
        text_parts: list[str] = []
        tool_calls: list[dict] = []
        if data.get("status") in ("failed", "cancelled"):
            raise APIError("OpenAI Responses API did not complete the request")
        if data.get("status") == "incomplete":
            details = data.get("incomplete_details") or {}
            if details.get("reason") == "content_filter":
                raise APIError("OpenAI Responses API stopped by content filter")
            raise APIError("No choices in OpenAI API response: incomplete output")

        for item in output_items:
            itype = item.get("type")
            if itype == "function_call":
                if (item.get("status") in ("incomplete", "in_progress", "failed")
                        or not (item.get("call_id") or item.get("id")) or not item.get("name")
                        or not item.get("arguments")):
                    raise APIError("No choices in OpenAI API response: incomplete tool call")
                tool_calls.append(
                    {
                        "id": item.get("call_id") or item.get("id"),
                        "type": "function",
                        "function": {
                            "name": item.get("name", ""),
                            "arguments": item["arguments"],
                        },
                    }
                )
            elif itype == "message":
                for part in item.get("content") or []:
                    if part.get("type") == "refusal":
                        raise APIError("OpenAI Responses API declined the request")
                    if part.get("type") in ("output_text", "text") and part.get("text"):
                        text_parts.append(part["text"])

        if not tool_calls and not any(text.strip() for text in text_parts):
            raise APIError("No choices in OpenAI API response")

        result_msg: dict = {
            "role": "assistant",
            "content": "\n".join(text_parts).strip(),
            "_responses_output": output_items,
        }
        if tool_calls:
            result_msg["tool_calls"] = tool_calls
        return result_msg

    def _resize_image_if_large(self, path: Path, max_pixels: int = 1600) -> Path:
        try:
            from PIL import Image

            with Image.open(path) as img:
                w, h = img.size
                if max(w, h) > max_pixels:
                    ratio = max_pixels / max(w, h)
                    new_size = (int(w * ratio), int(h * ratio))
                    resample = getattr(Image, "Resampling", Image).LANCZOS
                    img = img.resize(new_size, resample)
                    cache_dir = path.parent / ".cache"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    resized = cache_dir / f"{path.stem}_resized{path.suffix}"
                    img.save(resized, optimize=True, quality=90)
                    return resized
        except Exception:
            pass
        return path

    def _parse_json_response(self, text: str) -> dict:
        cleaned = text.strip()
        fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
        if fence:
            cleaned = fence.group(1)
        return json.loads(cleaned)

    def analyze_figure(
        self,
        image_path: str | Path,
        caption_path: str | Path | None = None,
        methods_path: str | Path | None = None,
        output_path: str | Path | None = None,
        extra_images: list[str | Path] | None = None,
    ) -> dict:
        from tools.image_utils import encode_image_base64, get_image_mime_type

        def _make_image_part(path: str | Path) -> dict:
            p = Path(path).resolve()
            p = self._resize_image_if_large(p)
            b64 = encode_image_base64(p)
            mime = get_image_mime_type(p)
            return {
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "high"},
            }

        image_path = Path(image_path).resolve()
        if not image_path.exists():
            raise FileNotFoundError(f"Image not found: {image_path}")

        caption_text = ""
        if caption_path and Path(caption_path).exists():
            caption_text = Path(caption_path).read_text(encoding="utf-8")

        methods_text = ""
        if methods_path and Path(methods_path).exists():
            methods_text = Path(methods_path).read_text(encoding="utf-8")

        user_content: list[dict] = [_make_image_part(image_path)]
        if extra_images:
            for img in extra_images:
                if Path(img).exists():
                    user_content.append(_make_image_part(img))

        user_content.append(
            {
                "type": "text",
                "text": (
                    "Analyze the panel shown in the cropped image (the last image if multiple were provided) "
                    "in the context of the full figure. Return a structured JSON analysis following the schema."
                ),
            }
        )
        if caption_text:
            user_content.append({"type": "text", "text": f"Figure caption:\n{caption_text}"})
        if methods_text:
            user_content.append({"type": "text", "text": f"Methods section:\n{methods_text}"})

        messages = [
            {"role": "system", "content": FIGURE_ANALYSIS_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]
        response_text = self._call_api(messages, max_tokens=4096)

        try:
            result = self._parse_json_response(response_text)
        except json.JSONDecodeError:
            result = {
                "figure_id": "",
                "overall_purpose": "",
                "panel_count": 1,
                "panels": [],
                "raw_response": response_text,
                "parse_error": True,
            }

        if output_path:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "w", encoding="utf-8") as f:
                json.dump(result, f, indent=2, ensure_ascii=False)

        return result

    def chat(self, messages: list[dict], **kwargs) -> str:
        return self._call_api(messages, **kwargs)

    def analyze_images_prompt(
        self,
        image_paths: list[tuple[str, str | Path]],
        user_prompt: str,
        system_prompt: str = "",
        max_tokens: int = 6000,
        timeout: int = 180,
    ) -> str:
        """Send one or more labeled images + structured prompt to OpenAI Vision.

        Automatically uses `/v1/responses` (with `input_image` + transient retry) for
        reasoning models (`gpt-5` / `gpt-6`), or `/v1/chat/completions` otherwise.
        For a large high-effort review, a first default read timeout combines
        the remaining two attempts into one longer read of the same request.
        Short probes, custom timeouts and connection failures keep their limits.
        """
        import time
        from tools.image_utils import encode_image_base64, get_image_mime_type

        self.last_visual_call = None
        encoded: list[tuple[str, str, str]] = []
        for label, raw_path in image_paths:
            p = Path(raw_path).resolve()
            if not p.is_file():
                continue
            p = self._resize_image_if_large(p, max_pixels=1800)
            b64 = encode_image_base64(p)
            mime = get_image_mime_type(p)
            encoded.append((label, mime, b64))
        if not encoded:
            raise FileNotFoundError("No valid image files provided to analyze_images_prompt")

        use_responses = self._supports_reasoning_effort()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        req_base: dict = {"headers": headers, "timeout": timeout}
        req_base.update(self._routing())

        if use_responses:
            content_parts: list[dict] = []
            for label, mime, b64 in encoded:
                content_parts.append({"type": "input_text", "text": f"Image [{label}]:"})
                content_parts.append(
                    {
                        "type": "input_image",
                        "image_url": f"data:{mime};base64,{b64}",
                        "detail": "high",
                    }
                )
            content_parts.append({"type": "input_text", "text": user_prompt})
            payload: dict = {
                "model": self.model,
                "input": [{"role": "user", "content": content_parts}],
                "max_output_tokens": max_tokens,
            }
            if system_prompt:
                payload["instructions"] = system_prompt
            if self.reasoning_effort:
                payload["reasoning"] = {"effort": self.reasoning_effort}

            base = self.base_url
            if base.endswith("/chat/completions"):
                endpoint = base[: -len("/chat/completions")] + "/responses"
            elif base.endswith("/responses"):
                endpoint = base
            else:
                endpoint = f"{base}/responses"

            last_exc: Exception | None = None
            data: dict | None = None
            final_long_read = False
            for attempt in range(1, 4):
                try:
                    self._before_request()
                    resp = _post_with_rate_limit(endpoint, usage=self.usage, json=payload, **req_base)
                    if resp.status_code in (500, 502, 503, 504) and attempt < 3 and not final_long_read:
                        wait_for_retry(2 * attempt, "server_error")
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    self._record_usage(data)
                    break
                except (
                    requests.exceptions.SSLError,
                    requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout,
                ) as e:
                    last_exc = e
                    if _connection_interruption(e):
                        raise APIError(f"OpenAI Vision Responses API failed: {e}") from e
                    if attempt < 3 and not final_long_read:
                        if (attempt == 1 and isinstance(e, requests.ReadTimeout) and timeout == 180
                                and len(encoded) >= 3 and self.reasoning_effort in ("high", "xhigh", "max")):
                            # A non-streaming review can exceed 180 s even when
                            # the service is healthy. Avoid three identical cutoffs.
                            # Read allowance: 180 + 300 instead of 3 × 180 seconds.
                            req_base["timeout"] = (30, 300)
                            final_long_read = True
                        wait_for_retry(2 * attempt, _transport_label(e))
                        continue
                    raise APIError(f"OpenAI Vision Responses API failed after retries: {e}")
                except requests.exceptions.HTTPError as e:
                    status = e.response.status_code if e.response is not None else "unknown"
                    body = e.response.text[:600] if e.response is not None else ""
                    raise APIError(f"OpenAI Vision Responses HTTP error {status}: {body}")
                except requests.exceptions.RequestException as e:
                    raise APIError(f"OpenAI Vision Responses API failed: {e}")

            if data is None:
                raise APIError(f"OpenAI Vision Responses API returned no data: {last_exc}")
            # Fingerprint the actual instructions and encoded images after resizing.
            # No credentials, URLs, local paths or request IDs are recorded verbatim.
            self.last_visual_call = {
                "invocation": uuid.uuid4().hex,
                "input_sha256": hashlib.sha256(json.dumps(
                    payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                "profile_verified": self.strict_model,
            }
            if isinstance(data.get("id"), str) and data["id"].strip():
                self.last_visual_call["response_id_sha256"] = hashlib.sha256(data["id"].encode()).hexdigest()
            text_parts: list[str] = []
            for item in data.get("output") or []:
                if item.get("type") == "message":
                    for part in item.get("content") or []:
                        if part.get("type") in ("output_text", "text") and part.get("text"):
                            text_parts.append(part["text"])
            return "\n".join(text_parts).strip()

        # Fallback: standard Chat Completions vision format
        user_content: list[dict] = []
        for label, mime, b64 in encoded:
            user_content.append({"type": "text", "text": f"Image [{label}]:"})
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "high"},
                }
            )
        user_content.append({"type": "text", "text": user_prompt})
        msgs: list[dict] = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        msgs.append({"role": "user", "content": user_content})
        return self._call_api(msgs, max_tokens=max_tokens, timeout=timeout)

    def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str | dict = "auto",
        temperature: float = 0.1,
        max_tokens: int = 8192,
        timeout: int = 180,
        planner_preview: dict | None = None,
        staged_planning: bool = False,
    ) -> dict:
        """Call OpenAI Chat Completions (or Responses API for reasoning models + tools).

        Returns the assistant message dict, e.g.:
        {"role": "assistant", "content": "...", "tool_calls": [...]}
        """
        if self._should_use_responses_api(has_tools=bool(tools)):
            return self._chat_with_tools_responses(
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
                planner_preview=planner_preview,
                staged_planning=staged_planning,
                max_tokens=max_tokens,
                timeout=timeout,
            )

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict = {
            "model": self.model,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
        if self._uses_max_completion_tokens():
            payload["max_completion_tokens"] = max_tokens
            if self._supports_reasoning_effort() and self.reasoning_effort:
                payload["reasoning_effort"] = self.reasoning_effort
        else:
            payload["max_tokens"] = max_tokens
            payload["temperature"] = temperature

        endpoint = (
            self.base_url
            if self.base_url.endswith("/chat/completions")
            else f"{self.base_url}/chat/completions"
        )
        req_kwargs: dict = {
            "headers": headers,
            "json": payload,
            "timeout": timeout,
        }
        req_kwargs.update(self._routing())

        try:
            self._before_request()
            resp = _post_with_rate_limit(endpoint, usage=self.usage, planner_preview=planner_preview, **req_kwargs)
            resp.raise_for_status()
            data = resp.json()
            self._record_usage(data)
            choices = data.get("choices", [])
            if not choices:
                raise APIError("No choices in OpenAI API response")
            return choices[0]["message"]
        except requests.exceptions.Timeout:
            raise APIError("OpenAI API request timed out")
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "unknown"
            body = e.response.text[:500] if e.response is not None else ""
            raise APIError(f"OpenAI API HTTP error {status}: {body}")
        except requests.exceptions.RequestException as e:
            raise APIError(f"OpenAI API request failed: {e}")

    def _call_api(
        self,
        messages: list[dict],
        temperature: float = 0.1,
        max_tokens: int = 8192,
        timeout: int = 180,
    ) -> str:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict = {
            "model": self.model,
            "messages": messages,
        }
        if self._uses_max_completion_tokens():
            payload["max_completion_tokens"] = max_tokens
            if self._supports_reasoning_effort() and self.reasoning_effort:
                payload["reasoning_effort"] = self.reasoning_effort
        else:
            payload["max_tokens"] = max_tokens
            payload["temperature"] = temperature

        endpoint = (
            self.base_url
            if self.base_url.endswith("/chat/completions")
            else f"{self.base_url}/chat/completions"
        )
        req_kwargs: dict = {
            "headers": headers,
            "json": payload,
            "timeout": timeout,
        }
        req_kwargs.update(self._routing())

        try:
            self._before_request()
            resp = _post_with_rate_limit(endpoint, usage=self.usage, **req_kwargs)
            resp.raise_for_status()
            data = resp.json()
            self._record_usage(data)
            choices = data.get("choices", [])
            if not choices:
                raise APIError("No choices in OpenAI API response")
            content = choices[0]["message"].get("content", "")
            if isinstance(content, list):
                content = "".join(
                    part.get("text", "") for part in content if isinstance(part, dict)
                )
            return content
        except requests.exceptions.Timeout:
            raise APIError("OpenAI API request timed out")
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "unknown"
            body = e.response.text[:500] if e.response is not None else ""
            if status == 401:
                raise APIError(f"OpenAI API authentication failed (401): {body}")
            if status == 403:
                raise APIError(f"OpenAI API permission denied (403): {body}")
            if status == 429:
                raise APIError(f"OpenAI API rate limited or quota exhausted (429): {body}")
            if isinstance(status, int) and status >= 500:
                raise APIError(f"OpenAI API server error ({status}): {body}")
            raise APIError(f"OpenAI API HTTP error {status}: {body}")
        except requests.exceptions.RequestException as e:
            raise APIError(f"OpenAI API request failed: {e}")
