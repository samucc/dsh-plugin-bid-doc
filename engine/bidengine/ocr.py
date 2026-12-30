"""Local OCR adapters.  No image or PDF bytes leave the machine.

RapidOCR (ONNXRuntime) is imported lazily because model loading costs a few
seconds and must not slow down ordinary text-only requests.  OCR output is
always evidence of a *reading*, not proof that the underlying credential is
authentic; the review UI keeps that distinction visible.
"""
from __future__ import annotations

import threading
from pathlib import Path

_ENGINE = None
_LOCK = threading.Lock()


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def _engine():
    global _ENGINE
    with _LOCK:
        if _ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR
            _ENGINE = RapidOCR()
        return _ENGINE


def ocr_array(image) -> dict:
    """Recognise a PIL image / numpy array and return joined text + confidence."""
    import numpy as np
    array = np.asarray(image.convert("RGB"))
    # RapidOCR accepts RGB ndarray; it handles resizing internally.
    result, _elapse = _engine()(array)
    lines, scores = [], []
    for item in result or []:
        if not item or len(item) < 3:
            continue
        text = str(item[1] or "").strip()
        if text:
            lines.append(text)
            try:
                scores.append(float(item[2]))
            except (TypeError, ValueError):
                pass
    confidence = round(sum(scores) / len(scores) * 100, 2) if scores else None
    return {"text": "\n".join(lines), "confidence": confidence, "engine": "RapidOCR ONNXRuntime"}


def ocr_image_file(path: str | Path) -> dict:
    from PIL import Image, ImageOps
    with Image.open(path) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
        return ocr_array(image)


def ocr_png_bytes(data: bytes) -> dict:
    from io import BytesIO
    from PIL import Image
    with Image.open(BytesIO(data)) as image:
        return ocr_array(image.convert("RGB"))
