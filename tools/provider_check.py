import json
import os
import re
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from providers.deepseek_provider import DeepSeekProvider
from providers.kimi_vision import KimiVisionProvider
from providers.openai_provider import OpenAIProvider
from providers.llm_provider import ConfigurationError, APIError


ERROR_CATEGORIES = {
    "missing_api_key": "missing_api_key",
    "authentication_failed": "authentication_failed",
    "permission_denied": "permission_denied",
    "quota_exhausted": "quota_exhausted",
    "rate_limited": "rate_limited",
    "timeout": "timeout",
    "connection_error": "connection_error",
    "invalid_response": "invalid_response",
    "schema_validation_failed": "schema_validation_failed",
    "provider_internal_error": "provider_internal_error",
}


def _extract_http_status(e: Exception) -> int | None:
    if hasattr(e, "response") and e.response is not None:
        return e.response.status_code
    text = str(e)
    m = re.search(r'\b(4\d{2}|5\d{2})\b', text)
    if m:
        return int(m.group(1))
    return None


def _extract_api_error_message(e: Exception) -> str | None:
    text = str(e)
    try:
        m = re.search(r'\{.*\}', text, re.DOTALL)
        if m:
            body = json.loads(m.group())
            if "error" in body:
                err = body["error"]
                if isinstance(err, dict):
                    return err.get("message", json.dumps(err))
                return str(err)
    except (json.JSONDecodeError, AttributeError):
        pass
    return None


def _sanitize_message(msg: str) -> str:
    msg = re.sub(r'(?i)(sk-[a-z0-9_-]{10,})', 'sk-***REDACTED***', msg)
    msg = re.sub(r'(?i)(bearer\s+)[a-z0-9._-]+', r'\1***REDACTED***', msg)
    msg = re.sub(r'(?i)(key=)[a-z0-9._-]+', r'\1***REDACTED***', msg)
    return msg


def _categorize_error(e: Exception) -> str:
    msg = str(e).lower()
    if isinstance(e, ConfigurationError):
        return ERROR_CATEGORIES["missing_api_key"]
    if "401" in msg or "authentication" in msg or "auth" in msg:
        return ERROR_CATEGORIES["authentication_failed"]
    if "403" in msg or "permission" in msg:
        return ERROR_CATEGORIES["permission_denied"]
    if "429" in msg or "rate" in msg or "quota" in msg or "exhaust" in msg or "insufficient_balance" in msg:
        if "quota" in msg or "exhaust" in msg or "insufficient_balance" in msg:
            return ERROR_CATEGORIES["quota_exhausted"]
        return ERROR_CATEGORIES["rate_limited"]
    if "timeout" in msg or "timed out" in msg:
        return ERROR_CATEGORIES["timeout"]
    if "connection" in msg or "dns" in msg or "refused" in msg:
        return ERROR_CATEGORIES["connection_error"]
    if "5xx" in msg or "500" in msg or "502" in msg or "503" in msg:
        return ERROR_CATEGORIES["provider_internal_error"]
    return ERROR_CATEGORIES["invalid_response"]


def _check_with_retry(check_fn, max_retries: int = 2) -> dict:
    last_error = None
    for attempt in range(max_retries + 1):
        try:
            result = check_fn()
            result["retry_count"] = attempt
            result["last_attempt_success"] = True
            return result
        except (ConfigurationError, APIError) as e:
            last_error = e
            if attempt < max_retries:
                time.sleep(1)
            continue
        except Exception as e:
            last_error = e
            if attempt < max_retries:
                time.sleep(1)
            continue
    return {
        "available": False,
        "retry_count": max_retries,
        "last_attempt_success": False,
        "error": last_error,
    }


def _check_deepseek_text() -> dict:
    start = time.time()
    provider = DeepSeekProvider()
    base_result = {
        "provider": "deepseek",
        "test_type": "text_chat",
        "base_url": provider.base_url,
        "model": provider.model,
        "available": False,
        "error_category": None,
        "error_message": None,
        "exception_type": None,
        "http_status": None,
        "api_error_message": None,
    }
    try:
        resp = provider.chat(
            [{"role": "user", "content": "Reply with exactly the single word: OK"}],
            max_tokens=100,
            temperature=0.01,
        )
        base_result["available"] = "OK" in resp.strip().upper()
    except Exception as e:
        base_result["exception_type"] = type(e).__name__
        base_result["error_category"] = _categorize_error(e)
        base_result["http_status"] = _extract_http_status(e)
        base_result["api_error_message"] = _extract_api_error_message(e)
        base_result["error_message"] = _sanitize_message(str(e))
    base_result["response_time_ms"] = round((time.time() - start) * 1000)
    return base_result


def _check_kimi_text() -> dict:
    start = time.time()
    provider = KimiVisionProvider()
    base_result = {
        "provider": "kimi",
        "test_type": "text_chat",
        "base_url": provider.base_url,
        "model": provider.model,
        "available": False,
        "error_category": None,
        "error_message": None,
        "exception_type": None,
        "http_status": None,
        "api_error_message": None,
    }
    try:
        resp = provider.chat(
            [{"role": "user", "content": "Reply with exactly the single word: OK"}],
            max_tokens=100,
            temperature=1.0,
        )
        base_result["available"] = "OK" in resp.strip().upper()
    except Exception as e:
        base_result["exception_type"] = type(e).__name__
        base_result["error_category"] = _categorize_error(e)
        base_result["http_status"] = _extract_http_status(e)
        base_result["api_error_message"] = _extract_api_error_message(e)
        base_result["error_message"] = _sanitize_message(str(e))
    base_result["response_time_ms"] = round((time.time() - start) * 1000)
    return base_result


def _check_kimi_vision(test_image_path: str | Path | None = None) -> dict:
    start = time.time()
    provider = KimiVisionProvider()
    base_result = {
        "provider": "kimi",
        "test_type": "vision_image",
        "base_url": provider.base_url,
        "model": provider.model,
        "available": False,
        "error_category": None,
        "error_message": None,
        "exception_type": None,
        "http_status": None,
        "api_error_message": None,
    }
    try:
        if test_image_path and Path(test_image_path).exists():
            result = provider.analyze_figure(
                image_path=test_image_path,
                output_path=None,
            )
            base_result["available"] = bool(result.get("panels"))
        else:
            from providers.kimi_vision import FIGURE_ANALYSIS_SYSTEM_PROMPT
            user_content = [
                {"type": "text", "text": "Describe what you see in this scientific figure."},
            ]
            messages = [
                {"role": "system", "content": FIGURE_ANALYSIS_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ]
            resp = provider.chat(messages, max_tokens=256, temperature=1.0)
            base_result["available"] = len(resp.strip()) > 20
    except Exception as e:
        base_result["exception_type"] = type(e).__name__
        base_result["error_category"] = _categorize_error(e)
        base_result["http_status"] = _extract_http_status(e)
        base_result["api_error_message"] = _extract_api_error_message(e)
        base_result["error_message"] = _sanitize_message(str(e))
    base_result["response_time_ms"] = round((time.time() - start) * 1000)
    return base_result


def _check_openai_text() -> dict:
    start = time.time()
    provider = OpenAIProvider()
    base_result = {
        "provider": "openai",
        "test_type": "text_chat",
        "base_url": provider.base_url,
        "model": provider.model,
        "reasoning_effort": provider.reasoning_effort,
        "available": False,
        "error_category": None,
        "error_message": None,
        "exception_type": None,
        "http_status": None,
        "api_error_message": None,
    }
    try:
        resp = provider.chat(
            [{"role": "user", "content": "Reply with exactly the single word: OK"}],
            max_tokens=512,
            temperature=0.0,
        )
        base_result["available"] = "OK" in resp.strip().upper()
    except Exception as e:
        base_result["exception_type"] = type(e).__name__
        base_result["error_category"] = _categorize_error(e)
        base_result["http_status"] = _extract_http_status(e)
        base_result["api_error_message"] = _extract_api_error_message(e)
        base_result["error_message"] = _sanitize_message(str(e))
    base_result["response_time_ms"] = round((time.time() - start) * 1000)
    return base_result


def _check_openai_vision() -> dict:
    """Verify image order and basic spatial perception through the actual critic route."""
    import random
    from tempfile import TemporaryDirectory
    from PIL import Image, ImageDraw
    from providers.openai_provider import request_failure

    result = {"provider": "openai", "test_type": "vision_order", "available": False}
    started = time.monotonic()
    try:
        provider = OpenAIProvider()
        result["model"] = provider.model
        colors = ["red", "blue", "yellow", "green", "black"]
        sequence = random.SystemRandom().sample(colors, 4)
        with TemporaryDirectory() as folder:
            images = []
            for index in range(2):
                canvas = Image.new("RGB", (384, 192), sequence[2 * index])
                ImageDraw.Draw(canvas).rectangle([192, 0, 383, 191], fill=sequence[2 * index + 1])
                path = Path(folder) / f"sample_{index}.png"
                canvas.save(path)
                images.append((f"sample {index + 1}", path))
            text = provider.analyze_images_prompt(
                images, "Each image has two solid colors. Read image 1 left to right, "
                "then image 2 left to right. Return exactly four space-separated words. "
                "Allowed words: red blue yellow green black.", max_tokens=700, timeout=60)
        words = re.findall(r"\b(?:red|blue|yellow|green|black)\b", text.lower())
        result["vision_route"] = ("official_fallback" if getattr(provider, "last_vision_route", "")
                                  == "official_fallback" else "primary")
        result["available"] = words == sequence
        if not result["available"]:
            result["error_category"] = "image_order_or_response_mismatch"
    except Exception as exc:
        reason, _ = request_failure(exc)
        result.update(exception_type=type(exc).__name__, error_category=reason)
    result["response_time_ms"] = round((time.monotonic() - started) * 1000)
    return result


def check_provider(provider_name: str) -> dict:
    name = (provider_name or "").strip().lower()
    if name == "openai-vision":
        return _check_openai_vision()
    if name in ("openai", "gpt"):
        retry_result = _check_with_retry(_check_openai_text)
        if not retry_result.get("last_attempt_success", True):
            return retry_result.get("error_result", {
                "provider": "openai",
                "test_type": "text_chat",
                "available": False,
                "retry_count": retry_result["retry_count"],
                "error_category": _categorize_error(retry_result.get("error", Exception("Unknown"))),
                "error_message": _sanitize_message(str(retry_result.get("error", ""))),
                "exception_type": type(retry_result.get("error", Exception())).__name__,
            })
        return retry_result
    elif name == "deepseek":
        retry_result = _check_with_retry(_check_deepseek_text)
        if not retry_result.get("last_attempt_success", True):
            return retry_result.get("error_result", {
                "provider": "deepseek",
                "test_type": "text_chat",
                "available": False,
                "retry_count": retry_result["retry_count"],
                "error_category": _categorize_error(retry_result.get("error", Exception("Unknown"))),
                "error_message": _sanitize_message(str(retry_result.get("error", ""))),
                "exception_type": type(retry_result.get("error", Exception())).__name__,
            })
        return retry_result
    elif name == "kimi":
        text_result = _check_with_retry(_check_kimi_text)
        return text_result
    else:
        return {
            "provider": provider_name,
            "available": False,
            "error_message": f"Unknown provider: {provider_name}",
        }


def check_all_providers() -> dict:
    results = {}

    oa_retry = _check_with_retry(_check_openai_text)
    if oa_retry.get("last_attempt_success", True):
        results["openai_text"] = oa_retry
    else:
        results["openai_text"] = {
            "provider": "openai",
            "test_type": "text_chat",
            "available": False,
            "retry_count": oa_retry["retry_count"],
            "error_category": _categorize_error(oa_retry.get("error", Exception("Unknown"))),
            "error_message": _sanitize_message(str(oa_retry.get("error", ""))),
            "exception_type": type(oa_retry.get("error", Exception())).__name__,
        }

    ds_retry = _check_with_retry(_check_deepseek_text)
    if ds_retry.get("last_attempt_success", True):
        results["deepseek_text"] = ds_retry
    else:
        results["deepseek_text"] = {
            "provider": "deepseek",
            "test_type": "text_chat",
            "available": False,
            "retry_count": ds_retry["retry_count"],
            "error_category": _categorize_error(ds_retry.get("error", Exception("Unknown"))),
            "error_message": _sanitize_message(str(ds_retry.get("error", ""))),
            "exception_type": type(ds_retry.get("error", Exception())).__name__,
        }

    kimi_text_retry = _check_with_retry(_check_kimi_text)
    if kimi_text_retry.get("last_attempt_success", True):
        results["kimi_text"] = kimi_text_retry
    else:
        results["kimi_text"] = {
            "provider": "kimi",
            "test_type": "text_chat",
            "available": False,
            "retry_count": kimi_text_retry["retry_count"],
            "error_category": _categorize_error(kimi_text_retry.get("error", Exception("Unknown"))),
            "error_message": _sanitize_message(str(kimi_text_retry.get("error", ""))),
            "exception_type": type(kimi_text_retry.get("error", Exception())).__name__,
        }

    kimi_vision_retry = _check_with_retry(_check_kimi_vision)
    if kimi_vision_retry.get("last_attempt_success", True):
        results["kimi_vision"] = kimi_vision_retry
    else:
        results["kimi_vision"] = {
            "provider": "kimi",
            "test_type": "vision_image",
            "available": False,
            "retry_count": kimi_vision_retry["retry_count"],
            "error_category": _categorize_error(kimi_vision_retry.get("error", Exception("Unknown"))),
            "error_message": _sanitize_message(str(kimi_vision_retry.get("error", ""))),
            "exception_type": type(kimi_vision_retry.get("error", Exception())).__name__,
        }

    return results


def save_check_result(result: dict, output_dir: str | Path) -> Path:
    output_dir = Path(output_dir)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stamped_dir = output_dir / timestamp
    stamped_dir.mkdir(parents=True, exist_ok=True)
    provider = result.get("provider", "unknown")
    test_type = result.get("test_type", "check")
    path = stamped_dir / f"{provider}_{test_type}_check.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"  -> saved: {path}")
    return path


def print_check_result(name: str, result: dict):
    if result.get("available"):
        print(f"[OK] {name}: available")
    else:
        print(f"[FAIL] {name}")
        print(f"  provider:     {result.get('provider', '?')}")
        print(f"  base_url:     {result.get('base_url', '?')}")
        print(f"  model:        {result.get('model', '?')}")
        print(f"  test_type:    {result.get('test_type', '?')}")
        print(f"  exception:    {result.get('exception_type', 'N/A')}")
        print(f"  http_status:  {result.get('http_status', 'N/A')}")
        print(f"  api_error:    {result.get('api_error_message', 'N/A')}")
        print(f"  category:     {result.get('error_category', 'N/A')}")
        print(f"  retry_count:  {result.get('retry_count', 0)}")
        detail = result.get('error_message', '')
        if detail:
            print(f"  detail:       {detail[:300]}")
    print()
