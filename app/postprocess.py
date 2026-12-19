"""CPU post-processing: background removal and light denoise.

Upscaling is deliberately *not* here — it runs on the GPU through ComfyUI so it
can use Real-ESRGAN and the same queue/metrics as everything else.

rembg downloads its ONNX model on first use; we point it at the app data
directory so nothing lands in an unexpected home directory.
"""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image

from . import config

os.environ.setdefault("U2NET_HOME", str(config.DATA_DIR / "models" / "u2net"))

_RMBG_SESSION = None


class PostError(RuntimeError):
    pass


def _session():
    global _RMBG_SESSION
    if _RMBG_SESSION is None:
        from rembg import new_session

        _RMBG_SESSION = new_session("u2net")
    return _RMBG_SESSION


def remove_background(src: Path, dst: Path) -> dict:
    from rembg import remove

    with Image.open(src) as image:
        rgba = remove(image.convert("RGBA"), session=_session())
    dst.parent.mkdir(parents=True, exist_ok=True)
    rgba.save(dst, "PNG", optimize=True)
    return {"path": dst, "width": rgba.width, "height": rgba.height, "mode": "RGBA"}


def denoise(src: Path, dst: Path, strength: int = 5) -> dict:
    import cv2
    import numpy as np

    strength = max(0, min(15, int(strength)))
    data = np.frombuffer(src.read_bytes(), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if image is None:
        raise PostError(f"Could not read {src.name}")
    has_alpha = image.ndim == 3 and image.shape[2] == 4
    if has_alpha:
        bgr, alpha = image[:, :, :3], image[:, :, 3]
        cleaned = cv2.fastNlMeansDenoisingColored(bgr, None, strength, strength, 7, 21)
        out = np.dstack([cleaned, alpha])
    else:
        out = cv2.fastNlMeansDenoisingColored(image, None, strength, strength, 7, 21)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(dst.suffix.lower() or ".png", out)
    if not ok:
        raise PostError("Encoding failed")
    dst.write_bytes(encoded.tobytes())
    return {"path": dst, "strength": strength}
