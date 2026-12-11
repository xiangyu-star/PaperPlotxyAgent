import base64
from pathlib import Path


def encode_image_base64(image_path: str | Path) -> str:
    image_path = Path(image_path).resolve()
    if not image_path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")
    with open(image_path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")


def get_image_mime_type(image_path: str | Path) -> str:
    ext = Path(image_path).suffix.lower()
    mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
        ".svg": "image/svg+xml",
        ".pdf": "application/pdf",
    }
    return mime_map.get(ext, "application/octet-stream")


def image_to_data_url(image_path: str | Path) -> str:
    b64 = encode_image_base64(image_path)
    mime = get_image_mime_type(image_path)
    return f"data:{mime};base64,{b64}"
