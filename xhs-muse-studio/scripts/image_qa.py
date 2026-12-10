"""Resolution, sharpness and face-consistency checks on still images."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")


def _require_cv2() -> tuple[Any, Any]:
    try:
        import cv2
        import numpy as np
        return cv2, np
    except ImportError as exc:
        raise RuntimeError("需要 OpenCV (cv2) 与 numpy 环境支持。") from exc


def _imread_unicode(path: Path) -> Any:
    cv2, np = _require_cv2()
    buf = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size else None
    if img is None:
        raise RuntimeError(f"无法解码图片：{path}")
    return img


@lru_cache(maxsize=1)
def _get_yunet_detector() -> Any:
    cv2, np = _require_cv2()
    local_model = Path(__file__).resolve().parent.parent / "assets" / "models" / "face_detection_yunet_2023mar.onnx"
    model_path = Path(os.environ.get("XHS_MUSE_YUNET_MODEL") or local_model).expanduser()
    if hasattr(cv2, "FaceDetectorYN") and model_path.exists():
        try:
            model_bytes = np.fromfile(str(model_path), dtype=np.uint8)
            return cv2.FaceDetectorYN.create(
                "onnx",
                model_bytes,
                np.empty(0, dtype=np.uint8),
                (320, 320),
                0.55,
                0.3,
                5000,
            )
        except (cv2.error, TypeError, OSError):
            pass
    return None


@lru_cache(maxsize=2)
def _get_haar_classifier(xml_name: str) -> Any:
    cv2, _ = _require_cv2()
    if hasattr(cv2, "CascadeClassifier") and hasattr(cv2, "data"):
        xml_path = Path(cv2.data.haarcascades) / xml_name
        if xml_path.is_file():
            # Loading from memory also supports OpenCV installations in Unicode directories on Windows.
            clf = cv2.CascadeClassifier()
            xml = cv2.FileStorage(xml_path.read_text(encoding="utf-8"), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
            if xml.isOpened() and clf.read(xml.getFirstTopLevelNode()) and not clf.empty():
                return clf
    return None


def detect_primary_face(
    img_bgr: Any, *, allow_skin_estimate: bool = True,
) -> tuple[int, int, int, int] | None:
    """Detect primary face bounding box (x, y, w, h) with 3-tier fallback:
    1. OpenCV YuNet ONNX (OpenCV 4.5+ & 5.0+, frontal/profile/close-up/full-body)
    2. OpenCV 4 Haar CascadeClassifier with 20% border padding
    3. Optional YCrCb skin/eye-band estimate for grain protection
    """
    cv2, np = _require_cv2()
    h, w = img_bgr.shape[:2]

    # Tier 1: YuNet ONNX detector (Unicode-safe in-memory load)
    det = _get_yunet_detector()
    if det is not None:
        scale = min(1.0, 640.0 / max(w, h))
        sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        faces = None
        if min(sw, sh) >= 32:
            small = cv2.resize(img_bgr, (sw, sh), interpolation=cv2.INTER_AREA) if scale < 1.0 else img_bgr
            try:
                det.setInputSize((sw, sh))
                _, faces = det.detect(small)
            except cv2.error:
                pass
        if faces is not None and len(faces) > 0:
            best = max(faces, key=lambda f: float(f[2] * f[3]) * float(f[-1]))
            x = max(0, int(round(float(best[0]) / scale)))
            y = max(0, int(round(float(best[1]) / scale)))
            bw = min(w - x, max(1, int(round(float(best[2]) / scale))))
            bh = min(h - y, max(1, int(round(float(best[3]) / scale))))
            if bw >= 24 and bh >= 24:
                return x, y, bw, bh

    # Tier 2: OpenCV 4 Haar CascadeClassifier with border padding for extreme close-ups
    if hasattr(cv2, "CascadeClassifier") and hasattr(cv2, "data"):
        scale = min(1.0, 560.0 / max(w, h))
        sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        small = cv2.resize(img_bgr, (sw, sh), interpolation=cv2.INTER_AREA)
        pad = int(round(max(sw, sh) * 0.22))
        padded = cv2.copyMakeBorder(small, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
        gray = cv2.equalizeHist(cv2.cvtColor(padded, cv2.COLOR_BGR2GRAY))
        min_sz = max(28, int(min(sw, sh) * 0.07))
        for xml_name in ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml"):
            clf = _get_haar_classifier(xml_name)
            if clf is None:
                continue
            faces = clf.detectMultiScale(gray, scaleFactor=1.06, minNeighbors=4, minSize=(min_sz, min_sz))
            if len(faces) == 0 and xml_name == "haarcascade_profileface.xml":
                faces = clf.detectMultiScale(cv2.flip(gray, 1), scaleFactor=1.06, minNeighbors=4, minSize=(min_sz, min_sz))
                faces = [(gray.shape[1] - x - bw, y, bw, bh) for x, y, bw, bh in faces]
            if len(faces) > 0:
                best = max(faces, key=lambda b: int(b[2]) * int(b[3]))
                x = max(0, int(round((int(best[0]) - pad) / scale)))
                y = max(0, int(round((int(best[1]) - pad) / scale)))
                bw = min(w - x, max(1, int(round(int(best[2]) / scale))))
                bh = min(h - y, max(1, int(round(int(best[3]) / scale))))
                if bw >= 24 and bh >= 24:
                    return x, y, bw, bh

    if not allow_skin_estimate:
        return None

    # Large skin-colored regions can be clothing, walls or foreground props.
    ycrcb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2YCrCb)
    mask = cv2.inRange(ycrcb, np.array([35, 133, 77], dtype=np.uint8), np.array([255, 178, 128], dtype=np.uint8))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    best_cand = None
    best_score = 0.0
    for lbl in range(1, num_labels):
        cx, cy, cw, ch, area = [int(v) for v in stats[lbl]]
        if not (w * h * 0.008 <= area <= w * h * 0.30) or cy > int(h * 0.65):
            continue
        aspect = ch / max(cw, 1.0)
        if not (0.75 <= aspect <= 2.2):
            continue
        upper_roi = img_bgr[cy : cy + max(8, int(ch * 0.55)), cx : cx + cw]
        g_roi = cv2.cvtColor(upper_roi, cv2.COLOR_BGR2GRAY).astype(np.float32)
        eye_energy = float(np.mean(np.abs(cv2.Sobel(g_roi, cv2.CV_32F, 0, 1, ksize=3))))
        sc = area * eye_energy
        if sc > best_score:
            best_score = sc
            best_cand = (cx, cy, cw, int(min(h - cy, round(cw * 1.3))))
    return best_cand


def _face_signature(img_bgr: Any, box: tuple[int, int, int, int]) -> Any:
    """Extract zero-mean inner-face gradient + normalized geometry descriptor for identity drift check."""
    cv2, np = _require_cv2()
    x, y, w, h = box
    crop = img_bgr[max(0, y) : y + h, max(0, x) : x + w]
    ch, cw = crop.shape[:2]
    if ch >= 20 and cw >= 20:
        crop = crop[int(ch * 0.08) : int(ch * 0.92), int(cw * 0.10) : int(cw * 0.90)]
    resized = cv2.resize(crop, (96, 96), interpolation=cv2.INTER_AREA)

    # CLAHE illumination normalization on grayscale structure
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    norm_g = clahe.apply(gray).astype(np.float32) / 255.0

    # 6x6 spatial grid of zero-mean block-normalized 8-bin gradient orientation histograms
    gx = cv2.Sobel(norm_g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(norm_g, cv2.CV_32F, 0, 1, ksize=3)
    mag, ang = cv2.cartToPolar(gx, gy, angleInDegrees=True)
    ang = np.mod(ang, 180.0)

    feats: list[Any] = []
    cell = 16
    for r in range(0, 96, cell):
        for c in range(0, 96, cell):
            m_patch = mag[r : r + cell, c : c + cell].ravel()
            a_patch = ang[r : r + cell, c : c + cell].ravel()
            hist, _ = np.histogram(a_patch, bins=8, range=(0.0, 180.0), weights=m_patch)
            hist = hist - hist.mean()
            feats.append(hist / (float(np.linalg.norm(hist)) + 1e-6))

    # Downsampled normalized facial geometry template
    geom = cv2.resize(norm_g, (24, 24), interpolation=cv2.INTER_AREA).ravel()
    geom = geom - geom.mean()
    geom = geom / (float(np.linalg.norm(geom)) + 1e-6)

    vec = np.concatenate([np.concatenate(feats) / 6.0, geom * 0.7]).astype(np.float32)
    norm = float(np.linalg.norm(vec)) + 1e-8
    return vec / norm


def _cosine_pct(v1: Any, v2: Any) -> float:
    _, np = _require_cv2()
    cos = float(np.clip(np.dot(v1, v2), -1.0, 1.0))
    # Map zero-mean inner-face cosine (same person ~0.55..0.98, diff person ~0.10..0.38) into [0..100]
    return round(max(0.0, min(100.0, (cos + 0.25) / 1.15 * 100.0)), 1)


def extract_face_signature(image_path: Path | None) -> tuple[Any | None, str]:
    """Load an image and return (face_signature, status_str)."""
    if not image_path or not image_path.exists():
        return None, "not_provided"
    img = _imread_unicode(image_path)
    box = detect_primary_face(img, allow_skin_estimate=False)
    if not box:
        return None, "no_frontal_or_profile_face_detected"
    return _face_signature(img, box), "face_locked"


def run_bundle_auto_qa(
    bundle_dir: Path,
    ref1_path: Path | None = None,
    *,
    images: list[Path],
    hidden_faces: set[Path],
) -> dict[str, Any]:
    """Report image resolution, sharpness, and face consistency against Ref 1 and across slides."""
    cv2, _ = _require_cv2()
    ref1_sig, ref1_status = extract_face_signature(ref1_path)

    image_reports: list[dict[str, Any]] = []
    slide_sigs: list[tuple[str, Any]] = []
    warnings: list[str] = []

    for img_p in images:
        img = _imread_unicode(img_p)
        h, w = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        sharp = round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 1)
        face_visible = img_p not in hidden_faces
        box = detect_primary_face(img, allow_skin_estimate=False) if face_visible else None
        vs_ref1 = None
        face_note = "side_or_back_pose_no_face_box" if face_visible else "not_expected"
        if box:
            sig = _face_signature(img, box)
            slide_sigs.append((img_p.name, sig))
            face_note = "detected"
            if ref1_sig is not None:
                vs_ref1 = _cosine_pct(ref1_sig, sig)
                if vs_ref1 < 62.0:
                    warnings.append(f"{img_p.name} 与人物 Ref 1 面部特征一致度偏低 ({vs_ref1})，请人工复核是否脸飘")

        if max(w, h) < 1080:
            warnings.append(f"{img_p.name} 分辨率偏低 ({w}x{h} < 1080p)")
        if sharp < 35.0:
            warnings.append(f"{img_p.name} 画面整体偏肉/模糊 (sharpness={sharp})")

        image_reports.append(
            {
                "file": img_p.name,
                "resolution": f"{w}x{h}",
                "sharpness": sharp,
                "face_status": face_note,
                "face_similarity_vs_ref1": vs_ref1,
            }
        )

    cross_slide_min = None
    if len(slide_sigs) >= 2:
        sims = [
            _cosine_pct(slide_sigs[i][1], slide_sigs[j][1])
            for i in range(len(slide_sigs))
            for j in range(i + 1, len(slide_sigs))
        ]
        cross_slide_min = min(sims)
        if cross_slide_min < 62.0:
            warnings.append(f"套图跨张人脸最低一致度为 {cross_slide_min}，注意正侧脸过渡是否像同一个人")

    return {
        "ok": True,
        "bundle_dir": str(bundle_dir),
        "ref1_face_status": ref1_status,
        "cross_slide_min_similarity": cross_slide_min,
        "warnings_count": len(warnings),
        "warnings": warnings,
        "images": image_reports,
    }
