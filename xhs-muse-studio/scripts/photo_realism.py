"""Physical smartphone-camera post-processing to remove AI sheen and unify foreground/background CMOS texture.

Automatically selects the best available backend:
1. OpenCV (cv2) + NumPy
2. Pillow (PIL) (+ NumPy if available)
"""

from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Any

PRESETS: dict[str, dict[str, float]] = {
    "subtle": {
        "soften_sigma": 0.35,
        "soften_blend": 0.25,
        "shadow_gamma": 1.03,      # Gently grounds flat AI HDR shadows without muddying skin
        "contrast": 1.02,
        "saturation": 0.96,
        "warm_shift": 0.0,         # Neutral natural color balance
        "grain_sigma": 2.2,        # Ultra-fine CMOS luminance noise (protects smooth clean face)
        "chroma_grain": 0.4,       # Minimal color micro-noise (prevents blotchy skin spots)
        "face_grain_scale": 0.20,  # Keep detected face 80% cleaner than background/clothing
        "vignette": 0.04,          # Very subtle natural 26mm mobile lens edge falloff
    },
    "standard": {
        "soften_sigma": 0.45,
        "soften_blend": 0.34,
        "shadow_gamma": 1.07,
        "contrast": 1.04,
        "saturation": 0.93,
        "warm_shift": 0.01,
        "grain_sigma": 4.0,
        "chroma_grain": 1.0,
        "face_grain_scale": 0.25,
        "vignette": 0.07,
    },
    "ccd_warm": {
        "soften_sigma": 0.52,
        "soften_blend": 0.40,
        "shadow_gamma": 1.09,
        "contrast": 1.05,
        "saturation": 0.94,
        "warm_shift": 0.035,
        "grain_sigma": 5.5,
        "chroma_grain": 1.5,
        "face_grain_scale": 0.30,
        "vignette": 0.10,
    },
}


def detect_backend() -> str:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        return "cv2"
    except ImportError:
        pass
    try:
        import PIL  # noqa: F401
        return "pil"
    except ImportError:
        pass
    return "none"


def _process_cv2(src: Path, dst: Path, params: dict[str, float], seed: int | None = None) -> None:
    import cv2
    import numpy as np

    raw_bytes = np.fromfile(str(src), dtype=np.uint8)
    bgr = cv2.imdecode(raw_bytes, cv2.IMREAD_COLOR) if raw_bytes.size else None
    if bgr is None:
        raise RuntimeError(f"无法读取图片：{src}")

    img = bgr.astype(np.float32) / 255.0

    # 1. Subtle optical edge softening to remove harsh AI cutout oversharpening
    sigma = params["soften_sigma"]
    blend = params["soften_blend"]
    if sigma > 0 and blend > 0:
        blurred = cv2.GaussianBlur(img, (0, 0), sigmaX=sigma, sigmaY=sigma)
        img = img * (1.0 - blend) + blurred * blend

    # 2. Ground flat AI HDR shadows & apply realistic smartphone micro-contrast
    gamma = params["shadow_gamma"]
    if abs(gamma - 1.0) > 1e-4:
        img = np.power(np.clip(img, 0.0, 1.0), gamma)

    contrast = params["contrast"]
    if abs(contrast - 1.0) > 1e-4:
        img = np.clip((img - 0.5) * contrast + 0.5, 0.0, 1.0)

    # 3. Slight desaturation to tame AI color punch
    sat = params["saturation"]
    if abs(sat - 1.0) > 1e-4:
        luma = img[:, :, 2] * 0.299 + img[:, :, 1] * 0.587 + img[:, :, 0] * 0.114
        img = np.clip(luma[:, :, None] * (1.0 - sat) + img * sat, 0.0, 1.0)

    # 4. Optional subtle warm color temperature shift (BGR order)
    warm = params["warm_shift"]
    if abs(warm) > 1e-4:
        img[:, :, 2] = np.clip(img[:, :, 2] * (1.0 + warm), 0.0, 1.0)
        img[:, :, 0] = np.clip(img[:, :, 0] * (1.0 - warm * 0.8), 0.0, 1.0)

    # 5. Subtle natural mobile lens edge vignette
    vig = params["vignette"]
    if vig > 0:
        h, w = img.shape[:2]
        yy, xx = np.ogrid[:h, :w]
        ny = (yy - h / 2.0) / (h / 2.0)
        nx = (xx - w / 2.0) / (w / 2.0)
        r2 = np.clip(nx * nx + ny * ny, 0.0, 2.0)
        mask = (1.0 - vig * (r2 / 2.0)).astype(np.float32)
        img = np.clip(img * mask[:, :, None], 0.0, 1.0)

    # 6. Shadow-weighted uniform CMOS luminance + subtle chroma grain (with feathered face-skin protection)
    rng = np.random.default_rng(seed)
    h, w = img.shape[:2]
    luma = img[:, :, 2] * 0.299 + img[:, :, 1] * 0.587 + img[:, :, 0] * 0.114
    shadow_weight = (1.0 - 0.55 * luma).astype(np.float32)

    face_scale = float(params.get("face_grain_scale", 0.25))
    if face_scale < 0.99:
        try:
            from image_qa import detect_primary_face

            box = detect_primary_face(bgr)
            if box:
                fx, fy, fw, fh = box
                cx, cy = int(fx + fw * 0.5), int(fy + fh * 0.5)
                ax, ay = max(8, int(fw * 0.70)), max(8, int(fh * 0.78))
                fmask = np.zeros((h, w), dtype=np.float32)
                cv2.ellipse(fmask, (cx, cy), (ax, ay), 0.0, 0.0, 360.0, 1.0, -1)
                blur_r = max(5.0, min(fw, fh) * 0.22)
                fmask = cv2.GaussianBlur(fmask, (0, 0), sigmaX=blur_r, sigmaY=blur_r)
                shadow_weight = shadow_weight * (1.0 - fmask * (1.0 - face_scale))
        except Exception:
            pass

    g_sig = params["grain_sigma"] / 255.0
    c_sig = params["chroma_grain"] / 255.0
    if g_sig > 0:
        luma_noise = rng.normal(0.0, g_sig, size=(h, w)).astype(np.float32) * shadow_weight
        img = img + luma_noise[:, :, None]
    if c_sig > 0:
        chroma_noise = rng.normal(0.0, c_sig, size=(h, w, 3)).astype(np.float32) * shadow_weight[:, :, None]
        img = img + chroma_noise

    out_u8 = np.clip(np.round(img * 255.0), 0, 255).astype(np.uint8)
    ext = dst.suffix.lower() or ".png"
    encode_params: list[int] = []
    if ext in {".jpg", ".jpeg"}:
        encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), 93]
    ok, buf = cv2.imencode(ext, out_u8, encode_params)
    if not ok:
        raise RuntimeError(f"无法编码输出图片：{dst}")
    buf.tofile(str(dst))


def _process_pil(src: Path, dst: Path, params: dict[str, float], seed: int | None = None) -> None:
    from PIL import Image, ImageEnhance, ImageFilter

    im = Image.open(src).convert("RGB")

    # 1. Subtle edge softening
    sigma = params["soften_sigma"]
    blend = params["soften_blend"]
    if sigma > 0 and blend > 0:
        blurred = im.filter(ImageFilter.GaussianBlur(radius=sigma))
        im = Image.blend(im, blurred, blend)

    # 2. Shadow gamma via fast LUT
    gamma = params["shadow_gamma"]
    if abs(gamma - 1.0) > 1e-4:
        lut = [int(round(math.pow(i / 255.0, gamma) * 255.0)) for i in range(256)]
        im = im.point(lut * 3)

    # 3. Contrast & saturation
    im = ImageEnhance.Contrast(im).enhance(params["contrast"])
    im = ImageEnhance.Color(im).enhance(params["saturation"])

    # 4. Optional numpy vectorized grain + warm tint, or pure-PIL fallback
    try:
        import numpy as np

        arr = np.asarray(im, dtype=np.float32) / 255.0
        warm = params["warm_shift"]
        if abs(warm) > 1e-4:
            arr[:, :, 0] = np.clip(arr[:, :, 0] * (1.0 + warm), 0.0, 1.0)
            arr[:, :, 2] = np.clip(arr[:, :, 2] * (1.0 - warm * 0.8), 0.0, 1.0)
        rng = np.random.default_rng(seed)
        h, w = arr.shape[:2]
        luma = arr[:, :, 0] * 0.299 + arr[:, :, 1] * 0.587 + arr[:, :, 2] * 0.114
        weight = (1.0 - 0.55 * luma).astype(np.float32)
        g_sig = params["grain_sigma"] / 255.0
        c_sig = params["chroma_grain"] / 255.0
        if g_sig > 0:
            arr += (rng.normal(0.0, g_sig, size=(h, w)).astype(np.float32) * weight)[:, :, None]
        if c_sig > 0:
            arr += rng.normal(0.0, c_sig, size=(h, w, 3)).astype(np.float32) * weight[:, :, None]
        im = Image.fromarray(np.clip(np.round(arr * 255.0), 0, 255).astype(np.uint8), mode="RGB")
    except ImportError:
        rng_py = random.Random(seed)
        px = im.load()
        w, h = im.size
        sig = params["grain_sigma"]
        for y in range(h):
            for x in range(w):
                r, g, b = px[x, y]
                n = int(rng_py.gauss(0.0, sig))
                px[x, y] = (
                    max(0, min(255, r + n)),
                    max(0, min(255, g + n)),
                    max(0, min(255, b + n)),
                )

    save_kwargs: dict[str, Any] = {}
    if dst.suffix.lower() in {".jpg", ".jpeg"}:
        save_kwargs["quality"] = 93
    im.save(dst, **save_kwargs)


def apply_realism(
    src: Path,
    dst: Path,
    preset: str = "subtle",
    grain_override: float | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    if preset not in PRESETS:
        raise ValueError(f"未知预设：{preset}（可选：{', '.join(PRESETS)}）")
    params = dict(PRESETS[preset])
    if grain_override is not None:
        params["grain_sigma"] = max(0.0, float(grain_override))

    backend = detect_backend()
    if backend == "cv2":
        _process_cv2(src, dst, params, seed=seed)
    elif backend == "pil":
        _process_pil(src, dst, params, seed=seed)
    else:
        raise RuntimeError("请安装 OpenCV 和 NumPy，或使用 Pillow 后处理图片。")

    return {"backend": backend, "preset": preset, "grain_sigma": params["grain_sigma"]}
