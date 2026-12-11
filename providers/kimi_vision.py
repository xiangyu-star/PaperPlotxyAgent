import json
import os
from pathlib import Path

import requests
from dotenv import load_dotenv

from .llm_provider import LLMProvider, ConfigurationError, APIError
from .llm_provider import ProviderError as BaseProviderError


FIGURE_ANALYSIS_SYSTEM_PROMPT = """You are a biomedical figure analysis assistant. Analyze the given scientific figure and return a structured JSON analysis.

Use the following schema and do NOT include fields that cannot be confidently identified.

{
  "figure_id": "",
  "overall_purpose": "",
  "panel_count": 1,
  "panels": [
    {
      "panel_id": "",
      "plot_type": "",
      "plot_subtype": "",
      "coordinate_system": "",
      "visual_marks": [],
      "data_encodings": {},
      "axes": {},
      "scales": {},
      "legends": [],
      "annotations": [],
      "statistical_elements": [],
      "layout": {},
      "typography": {},
      "style": {},
      "likely_data_inputs": [],
      "likely_transformations": [],
      "likely_r_packages": [],
      "extensions": {},
      "uncertain_inferences": [],
      "evidence": []
    }
  ],
  "cross_panel_relationships": [],
  "scientific_message": [],
  "uncertain_inferences": [],
  "evidence_sources": []
}

For each piece of evidence, specify:
- "claim": the specific observation
- "source": one of "visible_in_figure", "caption", "methods", "source_code", "model_inference"
- "confidence": 0.0 to 1.0

NEVER claim something is "visible_in_figure" if you are guessing. Use "model_inference" for guesses."""


class KimiVisionProvider(LLMProvider):
    def __init__(self, api_key: str | None = None, model: str = "kimi-k2.6"):
        self.api_key = api_key or os.environ.get("KIMI_API_KEY", "")
        if not self.api_key:
            raise ConfigurationError(
                "KIMI_API_KEY not set. Provide api_key or set KIMI_API_KEY environment variable."
            )
        self.model = model
        self.base_url = "https://api.moonshot.cn/v1"

    def _resize_image_if_large(self, path: Path, max_pixels: int = 1024) -> Path:
        try:
            from PIL import Image
            img = Image.open(path)
            w, h = img.size
            if max(w, h) > max_pixels:
                ratio = max_pixels / max(w, h)
                new_size = (int(w * ratio), int(h * ratio))
                resample = getattr(Image, "Resampling", Image).LANCZOS
                img = img.resize(new_size, resample)
                cache_dir = path.parent / ".cache"
                cache_dir.mkdir(parents=True, exist_ok=True)
                resized = cache_dir / f"{path.stem}_resized{path.suffix}"
                img.save(resized, optimize=True, quality=85)
                return resized
        except Exception:
            pass
        return path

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
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            }

        image_path = Path(image_path).resolve()
        if not image_path.exists():
            raise FileNotFoundError(f"Image not found: {image_path}")

        caption_text = ""
        if caption_path:
            cp = Path(caption_path)
            if cp.exists():
                caption_text = cp.read_text(encoding="utf-8")

        methods_text = ""
        if methods_path:
            mp = Path(methods_path)
            if mp.exists():
                methods_text = mp.read_text(encoding="utf-8")

        user_content = [_make_image_part(image_path)]

        if extra_images:
            for img in extra_images:
                if Path(img).exists():
                    user_content.append(_make_image_part(img))

        user_content.append({
            "type": "text",
            "text": "Analyze the panel shown in the cropped image (the last image if multiple were provided) in the context of the full figure. Return a structured JSON analysis following the schema.",
        })

        if caption_text:
            user_content.append({
                "type": "text",
                "text": f"Figure caption:\n{caption_text}",
            })

        if methods_text:
            user_content.append({
                "type": "text",
                "text": f"Methods section:\n{methods_text}",
            })

        messages = [
            {"role": "system", "content": FIGURE_ANALYSIS_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

        response_text = self._call_api(messages)

        try:
            result = self._parse_json_response(response_text)
        except json.JSONDecodeError:
            result = {
                "figure_id": "",
                "overall_purpose": "",
                "panel_count": 1,
                "panels": [],
                "cross_panel_relationships": [],
                "scientific_message": [],
                "uncertain_inferences": ["Failed to parse model response as JSON"],
                "evidence_sources": [],
                "_raw_response": response_text,
            }

        if output_path:
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(result, f, indent=2, ensure_ascii=False)

        return result

    def chat(self, messages: list[dict], **kwargs) -> str:
        return self._call_api(messages, **kwargs)

    def _call_api(self, messages: list[dict], temperature: float = 1.0, max_tokens: int = 8192) -> str:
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
            endpoint = f"{self.base_url.rstrip('/')}/chat/completions"
            resp = requests.post(
                endpoint,
                headers=headers,
                json=payload,
                timeout=300,
                proxies={"http": "", "https": ""},
            )
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if not choices:
                raise APIError("No choices in API response")
            return choices[0]["message"]["content"]
        except requests.exceptions.Timeout:
            raise APIError("Kimi API request timed out")
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code
            body = e.response.text[:500]
            raise APIError(f"Kimi API HTTP error {status}: {body}")
        except requests.exceptions.RequestException as e:
            raise APIError(f"Kimi API request failed: {e}")

    def _parse_json_response(self, text: str) -> dict:
        text = text.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines)
        return json.loads(text)
