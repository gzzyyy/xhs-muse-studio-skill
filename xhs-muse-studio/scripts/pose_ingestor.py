"""Read-only scanner, thumbnail generator, index merger, and background-compatible pose matcher
for assets/refs/pose_library/index.json."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import sqlite3
import struct
from collections import Counter
from pathlib import Path
from typing import Any

os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")

from workspace import WORKSPACE, SKILL_DIR

ROOT_DIR = WORKSPACE
POSE_LIB_DIR = ROOT_DIR / "assets" / "refs" / "pose_library"
POSE_INDEX_PATH = POSE_LIB_DIR / "index.json"
BG_INDEX_PATH = ROOT_DIR / "assets" / "refs" / "real_backgrounds" / "index.json"
THUMBS_DIR = ROOT_DIR / "data" / "pose_thumbs"
YUNET_MODEL_PATH = Path(os.environ.get("XHS_MUSE_YUNET_MODEL", SKILL_DIR / "assets/models/face_detection_yunet_2023mar.onnx"))
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

_YUNET_DETECTOR: Any = False


def _get_yunet_detector() -> Any:
    global _YUNET_DETECTOR
    if _YUNET_DETECTOR is not False:
        return _YUNET_DETECTOR
    try:
        import cv2
        import numpy as np

        if hasattr(cv2, "FaceDetectorYN") and YUNET_MODEL_PATH.exists():
            model_bytes = np.fromfile(str(YUNET_MODEL_PATH), dtype=np.uint8)
            _YUNET_DETECTOR = cv2.FaceDetectorYN.create(
                "onnx",
                model_bytes,
                np.empty(0, dtype=np.uint8),
                (320, 320),
                0.38,
                0.30,
                5000,
            )
            return _YUNET_DETECTOR
    except Exception:
        pass
    _YUNET_DETECTOR = None
    return None


def _yunet_detect_crop(
    det: Any,
    crop_bgr: Any,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    max_side: int = 960,
    min_score: float = 0.45,
) -> list[dict[str, Any]]:
    import cv2

    ch, cw = crop_bgr.shape[:2]
    if ch < 32 or cw < 32:
        return []
    scale = min(1.0, float(max_side) / float(max(cw, ch)))
    sw = max(32, int(round(cw * scale)))
    sh = max(32, int(round(ch * scale)))
    resized = cv2.resize(crop_bgr, (sw, sh), interpolation=cv2.INTER_AREA) if scale < 1.0 else crop_bgr
    det.setInputSize((sw, sh))
    _, raw_faces = det.detect(resized)
    if raw_faces is None or len(raw_faces) == 0:
        return []
    out: list[dict[str, Any]] = []
    for row in raw_faces:
        score = float(row[-1])
        if score < min_score:
            continue
        x = float(row[0]) / scale + offset_x
        y = float(row[1]) / scale + offset_y
        bw = float(row[2]) / scale
        bh = float(row[3]) / scale
        if bw < 14 or bh < 14:
            continue
        lms = None
        if len(row) >= 14:
            lms = [
                (float(row[4]) / scale + offset_x, float(row[5]) / scale + offset_y),
                (float(row[6]) / scale + offset_x, float(row[7]) / scale + offset_y),
                (float(row[8]) / scale + offset_x, float(row[9]) / scale + offset_y),
                (float(row[10]) / scale + offset_x, float(row[11]) / scale + offset_y),
                (float(row[12]) / scale + offset_x, float(row[13]) / scale + offset_y),
            ]
        out.append({"x": x, "y": y, "w": bw, "h": bh, "score": score, "landmarks": lms})
    return out


def _nms_face_dicts(faces: list[dict[str, Any]], iou_thresh: float = 0.35) -> list[dict[str, Any]]:
    ordered = sorted(faces, key=lambda f: f["score"], reverse=True)
    kept: list[dict[str, Any]] = []
    for cand in ordered:
        dup = False
        for prev in kept:
            ix1 = max(cand["x"], prev["x"])
            iy1 = max(cand["y"], prev["y"])
            ix2 = min(cand["x"] + cand["w"], prev["x"] + prev["w"])
            iy2 = min(cand["y"] + cand["h"], prev["y"] + prev["h"])
            inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
            union = cand["w"] * cand["h"] + prev["w"] * prev["h"] - inter
            iou = (inter / union) if union > 0 else 0.0
            if iou >= iou_thresh:
                dup = True
                break
            cx, cy = cand["x"] + cand["w"] * 0.5, cand["y"] + cand["h"] * 0.5
            if prev["x"] <= cx <= prev["x"] + prev["w"] and prev["y"] <= cy <= prev["y"] + prev["h"]:
                if min(cand["w"] * cand["h"], prev["w"] * prev["h"]) / max(cand["w"] * cand["h"], prev["w"] * prev["h"]) > 0.35:
                    dup = True
                    break
        if not dup:
            kept.append(cand)
    return kept


def _haar_face_boxes(img_bgr: Any) -> list[dict[str, Any]]:
    """Use the OpenCV cascades installed with the public Skill."""
    import cv2
    from image_qa import _get_haar_classifier

    h, w = img_bgr.shape[:2]
    scale = min(1.0, 960.0 / max(w, h))
    small = cv2.resize(img_bgr, (max(1, int(w * scale)), max(1, int(h * scale))))
    gray = cv2.equalizeHist(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
    candidates = []
    for filename, turns in (
        ("haarcascade_frontalface_default.xml", (False,)),
        ("haarcascade_profileface.xml", (False, True)),
    ):
        detector = _get_haar_classifier(filename)
        if detector is None:
            continue
        for mirrored in turns:
            source = cv2.flip(gray, 1) if mirrored else gray
            for x, y, width, height in detector.detectMultiScale(source, scaleFactor=1.07, minNeighbors=5, minSize=(24, 24)):
                x = gray.shape[1] - x - width if mirrored else x
                candidates.append({
                    "x": x / scale, "y": y / scale, "w": width / scale, "h": height / scale,
                    "score": 0.6, "landmarks": None,
                })
    return candidates


def _yunet_face_boxes(det: Any, img_bgr: Any) -> list[dict[str, Any]]:
    import cv2

    h, w = img_bgr.shape[:2]
    cands = []

    # Pass 1: Full frame
    cands.extend(_yunet_detect_crop(det, img_bgr, 0.0, 0.0, max_side=960, min_score=0.45))

    # Pass 2: Horizontal flip (boosts side-profile recall)
    flipped = cv2.flip(img_bgr, 1)
    for f in _yunet_detect_crop(det, flipped, 0.0, 0.0, max_side=880, min_score=0.46):
        mx = w - (f["x"] + f["w"])
        mlm = None
        if f["landmarks"]:
            lm = [(w - lx, ly) for (lx, ly) in f["landmarks"]]
            mlm = [lm[1], lm[0], lm[2], lm[4], lm[3]]
        cands.append({"x": mx, "y": f["y"], "w": f["w"], "h": f["h"], "score": f["score"] * 0.96, "landmarks": mlm})

    # Pass 3: Upper-60% zoom pass for full-body shots where face is small
    if h >= 500:
        upper_h = int(round(h * 0.60))
        if upper_h >= 120:
            cands.extend(_yunet_detect_crop(det, img_bgr[:upper_h, :], 0.0, 0.0, max_side=960, min_score=0.44))

    # Pass 4: Border-padded pass + slight +/-22 deg tilt pass when still 0 faces detected
    if not cands:
        pad = int(round(max(w, h) * 0.20))
        padded = cv2.copyMakeBorder(img_bgr, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
        for f in _yunet_detect_crop(det, padded, -pad, -pad, max_side=760, min_score=0.42):
            nx1, ny1 = max(0.0, f["x"]), max(0.0, f["y"])
            nx2, ny2 = min(float(w), f["x"] + f["w"]), min(float(h), f["y"] + f["h"])
            if nx2 - nx1 >= 18 and ny2 - ny1 >= 18:
                cands.append({"x": nx1, "y": ny1, "w": nx2 - nx1, "h": ny2 - ny1, "score": f["score"] * 0.94, "landmarks": f["landmarks"]})

    if not cands:
        center_pt = (w * 0.5, h * 0.5)
        for deg in (-22.0, 22.0, 180.0):
            M = cv2.getRotationMatrix2D(center_pt, deg, 1.0)
            rot = cv2.warpAffine(img_bgr, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
            invM = cv2.getRotationMatrix2D(center_pt, -deg, 1.0)
            for f in _yunet_detect_crop(det, rot, 0.0, 0.0, max_side=800, min_score=0.40):
                rcx, rcy = f["x"] + f["w"] * 0.5, f["y"] + f["h"] * 0.5
                ox = invM[0, 0] * rcx + invM[0, 1] * rcy + invM[0, 2]
                oy = invM[1, 0] * rcx + invM[1, 1] * rcy + invM[1, 2]
                nx1 = max(0.0, ox - f["w"] * 0.55)
                ny1 = max(0.0, oy - f["h"] * 0.55)
                nw = min(float(w) - nx1, f["w"] * 1.10)
                nh = min(float(h) - ny1, f["h"] * 1.10)
                if nw >= 18 and nh >= 18:
                    cands.append({"x": nx1, "y": ny1, "w": nw, "h": nh, "score": f["score"] * 0.90, "landmarks": None})
    return cands


def blur_faces_in_bgr(
    img_bgr: Any, strength: int = 75,
) -> tuple[Any, list[dict[str, Any]]]:
    """Blur detected faces with feathered masks while retaining visible hair."""
    import cv2
    import numpy as np

    if img_bgr is None or img_bgr.size == 0:
        return img_bgr, []
    h, w = img_bgr.shape[:2]
    detector = _get_yunet_detector()
    cands = _yunet_face_boxes(detector, img_bgr) if detector is not None else _haar_face_boxes(img_bgr)
    min_dim = max(16.0, min(w, h) * 0.020)
    cands = [f for f in cands if f["w"] >= min_dim and f["h"] >= min_dim]
    faces = _nms_face_dicts(cands, iou_thresh=0.35)
    if not faces:
        return img_bgr, []

    out = img_bgr.copy()
    strength_f = max(0.1, min(1.0, float(strength) / 100.0))
    records: list[dict[str, Any]] = []
    for f in faces:
        cx = f["x"] + f["w"] * 0.5
        cy = f["y"] + f["h"] * 0.5
        angle_deg = 0.0
        lms = f.get("landmarks")
        if lms and len(lms) >= 5:
            re_pt, le_pt, _nose, rm_pt, lm_pt = lms[:5]
            dx, dy = le_pt[0] - re_pt[0], le_pt[1] - re_pt[1]
            if abs(dx) > 4.0:
                raw_ang = math.degrees(math.atan2(dy, dx))
                if -45.0 <= raw_ang <= 45.0:
                    angle_deg = raw_ang
            cx = cx * 0.6 + ((re_pt[0] + le_pt[0]) * 0.5 + (rm_pt[0] + lm_pt[0]) * 0.5) * 0.2

        rx = max(6, int(round(f["w"] * 0.60)))
        ry = max(6, int(round(f["h"] * 0.64)))
        center = (int(round(cx)), int(round(cy)))

        pad_r = int(round(max(rx, ry) * 1.45)) + 12
        x1, y1 = max(0, center[0] - pad_r), max(0, center[1] - pad_r)
        x2, y2 = min(w, center[0] + pad_r), min(h, center[1] + pad_r)
        if x2 - x1 < 8 or y2 - y1 < 8:
            continue

        roi = out[y1:y2, x1:x2]
        rh, rw = roi.shape[:2]
        local_center = (center[0] - x1, center[1] - y1)
        sigma = max(6.0, max(f["w"], f["h"]) * (0.12 + 0.18 * strength_f))
        effect = cv2.GaussianBlur(roi, (0, 0), sigmaX=sigma, sigmaY=sigma)

        mask = np.zeros((rh, rw), dtype=np.float32)
        cv2.ellipse(mask, local_center, (rx, ry), angle_deg, 0, 360, 1.0, thickness=-1, lineType=cv2.LINE_AA)
        feather = max(3, int(round(min(rx, ry) * 0.24)))
        if feather % 2 == 0:
            feather += 1
        mask = np.clip(cv2.GaussianBlur(mask, (feather * 2 + 1, feather * 2 + 1), sigmaX=feather * 0.55), 0.0, 1.0)
        alpha3 = mask[:, :, None]
        blended = roi.astype(np.float32) * (1.0 - alpha3) + effect.astype(np.float32) * alpha3
        out[y1:y2, x1:x2] = np.clip(blended, 0, 255).astype(np.uint8)
        records.append({
            "bbox": [int(round(f["x"])), int(round(f["y"])), int(round(f["w"])), int(round(f["h"]))],
            "score": round(float(f["score"]), 3),
            "angle_deg": round(angle_deg, 1),
        })
    return out, records


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_pose_index() -> dict[str, Any]:
    if POSE_INDEX_PATH.exists():
        return _read_json(POSE_INDEX_PATH)
    return {"version": 1, "source_roots": [], "total_count": 0, "analyzed_count": 0, "items": []}


def save_pose_index(data: dict[str, Any]) -> Path:
    items = data.get("items", [])
    data["total_count"] = len(items)
    data["analyzed_count"] = sum(1 for it in items if it.get("status") == "analyzed")
    POSE_LIB_DIR.mkdir(parents=True, exist_ok=True)
    POSE_INDEX_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return POSE_INDEX_PATH


def classify_aspect(w: int, h: int) -> str:
    if w <= 0 or h <= 0:
        return "3:4"
    if w > h * 1.05:
        return "landscape"
    ratio = w / h
    buckets = [
        ("9:16", 9 / 16),
        ("2:3", 2 / 3),
        ("3:4", 3 / 4),
        ("4:5", 4 / 5),
        ("1:1", 1.0),
    ]
    return min(buckets, key=lambda kv: abs(ratio - kv[1]))[0]


def _rel_thumb_str(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT_DIR.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _probe_dimensions_and_thumb(
    src: Path,
    thumb_dst: Path | None = None,
    max_side: int = 960,
    blur_faces: bool = True,
    blur_strength: int = 75,
) -> tuple[int, int, str]:
    """Read image dimensions (and optionally generate a face-blurred lightweight JPEG preview) without modifying src."""
    try:
        import cv2
        import numpy as np

        buf = np.fromfile(str(src), dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if img is not None:
            h, w = img.shape[:2]
            saved_thumb = ""
            if thumb_dst is not None:
                thumb_dst.parent.mkdir(parents=True, exist_ok=True)
                scale = min(1.0, float(max_side) / float(max(w, h)))
                resized = (
                    cv2.resize(img, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
                    if scale < 1.0
                    else img
                )
                if blur_faces:
                    resized, _ = blur_faces_in_bgr(resized, strength=blur_strength)
                ok, out_buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
                if ok:
                    out_buf.tofile(str(thumb_dst))
                    saved_thumb = _rel_thumb_str(thumb_dst)
            return w, h, saved_thumb
    except ImportError:
        pass

    try:
        from PIL import Image

        with Image.open(src) as im:
            w, h = im.size
            saved_thumb = ""
            if thumb_dst is not None:
                thumb_dst.parent.mkdir(parents=True, exist_ok=True)
                copy_im = im.convert("RGB")
                copy_im.thumbnail((max_side, max_side))
                copy_im.save(thumb_dst, format="JPEG", quality=86)
                saved_thumb = _rel_thumb_str(thumb_dst)
            return w, h, saved_thumb
    except ImportError:
        pass

    # Minimal pure-stdlib header fallback for PNG / JPEG
    data = src.read_bytes()[:65536]
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h), ""
    return 0, 0, ""


def scan_pose_directory(
    source_dir: Path,
    make_thumbs: bool = True,
    batch_size: int = 10,
    max_thumb_side: int = 960,
) -> dict[str, Any]:
    """Read-only scan of external pose reference folder; deduplicates by SHA1 and prepares batch manifests."""
    src_root = source_dir.resolve()
    if not src_root.exists() or not src_root.is_dir():
        raise FileNotFoundError(f"找不到素材库目录：{src_root}")

    index_data = load_pose_index()
    roots: list[str] = index_data.setdefault("source_roots", [])
    if str(src_root) not in roots:
        roots.append(str(src_root))

    existing_by_sha1: dict[str, dict[str, Any]] = {
        it["sha1"]: it for it in index_data.get("items", []) if it.get("sha1")
    }
    max_num = 0
    for it in index_data.get("items", []):
        pid = str(it.get("pose_id", ""))
        if pid.startswith("pose_") and pid[5:].isdigit():
            max_num = max(max_num, int(pid[5:]))

    files = sorted(
        p for p in src_root.rglob("*")
        if p.is_file()
        and p.suffix.lower() in IMAGE_EXTS
        and not any(part.startswith("_") for part in p.relative_to(src_root).parts)
    )

    added = 0
    skipped_dup = 0
    for fpath in files:
        sha1 = hashlib.sha1(fpath.read_bytes()).hexdigest()
        if sha1 in existing_by_sha1:
            existing_item = existing_by_sha1[sha1]
            existing_item["source_path"] = str(fpath)
            tp_existing = str(existing_item.get("thumb_path") or "")
            tp_abs = Path(tp_existing) if tp_existing else None
            if tp_abs and not tp_abs.is_absolute():
                tp_abs = ROOT_DIR / tp_abs
            if make_thumbs and not (tp_abs and tp_abs.exists()):
                tpath = THUMBS_DIR / f"{existing_item['pose_id']}.jpg"
                _, _, saved_t = _probe_dimensions_and_thumb(fpath, tpath, max_thumb_side)
                existing_item["thumb_path"] = saved_t
            skipped_dup += 1
            continue

        max_num += 1
        pose_id = f"pose_{max_num:04d}"
        tpath = (THUMBS_DIR / f"{pose_id}.jpg") if make_thumbs else None
        w, h, saved_t = _probe_dimensions_and_thumb(fpath, tpath, max_thumb_side)
        if w <= 0 or h <= 0:
            continue

        rel_hint = fpath.relative_to(src_root).as_posix()
        item = {
            "pose_id": pose_id,
            "source_path": str(fpath),
            "relative_path": rel_hint,
            "folder_hint": fpath.parent.name if fpath.parent != src_root else "",
            "thumb_path": saved_t,
            "sha1": sha1,
            "width": w,
            "height": h,
            "aspect_bucket": classify_aspect(w, h),
            "status": "pending",
            "quality_score": 4,
            "usage_count": 0,
            "environment": {
                "indoor_outdoor": "outdoor",
                "scene_type": "",
                "required_anchor": "none",
                "env_notes": "",
            },
            "lighting": {
                "type": "overcast",
                "direction": "",
                "contrast": "medium_natural",
            },
            "camera": {
                "framing": "half",
                "focal_feel": "2x_48mm",
                "camera_height": "chest_level",
                "pitch": "level",
                "subject_occupancy_pct": 75,
                "composition_rule": "rule_of_thirds",
                "camera_notes": "",
            },
            "pose": {
                "base_posture": "standing",
                "pose_category": "cover_hero",
                "torso_angle": "",
                "hands_action": "",
                "legs_action": "",
                "head_tilt": "",
                "needed_prop": "none",
            },
            "expression_gaze": {
                "gaze_target": "off_camera_side",
                "mood": "",
            },
            "style": {
                "primary_style": "korean_casual",
                "vibe_tags": [],
            },
            "pose_prompt_en": "",
            "summary_zh": "",
        }
        existing_by_sha1[sha1] = item
        index_data.setdefault("items", []).append(item)
        added += 1

    index_data["items"].sort(key=lambda x: x["pose_id"])
    save_pose_index(index_data)

    # Emit pending batches for parallel visual recognition
    pending = [
        {
            "pose_id": it["pose_id"],
            "inspect_path": it.get("thumb_path") or it["source_path"],
            "source_path": it["source_path"],
            "folder_hint": it.get("folder_hint", ""),
            "width": it["width"],
            "height": it["height"],
            "aspect_bucket": it["aspect_bucket"],
        }
        for it in index_data["items"]
        if it.get("status") == "pending"
    ]

    batches_dir = THUMBS_DIR / "batches"
    batches_dir.mkdir(parents=True, exist_ok=True)
    for old_b in batches_dir.glob("batch_*.json"):
        old_b.unlink()

    batch_files: list[str] = []
    step = max(1, batch_size)
    for i in range(0, len(pending), step):
        chunk = pending[i : i + step]
        bfile = batches_dir / f"batch_{(i // step) + 1:03d}.json"
        bfile.write_text(json.dumps(chunk, ensure_ascii=False, indent=2), encoding="utf-8")
        batch_files.append(str(bfile))

    return {
        "source_root": str(src_root),
        "scanned_files": len(files),
        "newly_added": added,
        "existing_or_duplicate": skipped_dup,
        "total_in_index": index_data["total_count"],
        "analyzed_count": index_data["analyzed_count"],
        "pending_count": len(pending),
        "batch_files": batch_files,
        "contact_sheets": build_contact_sheets(batch_files) if make_thumbs else [],
        "index_path": str(POSE_INDEX_PATH),
    }


def build_contact_sheets(batch_files: list[str] | None = None) -> list[str]:
    """Generate crisp 5x2 labeled contact sheets (~220KB each) for fast, low-bandwidth multimodal recognition."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return []

    sheets_dir = THUMBS_DIR / "sheets"
    sheets_dir.mkdir(parents=True, exist_ok=True)
    for old_s in sheets_dir.glob("sheet_*.jpg"):
        old_s.unlink()

    if batch_files is None:
        batch_files = [str(p) for p in sorted((THUMBS_DIR / "batches").glob("batch_*.json"))]

    cell_w, cell_h, hdr_h = 360, 480, 34
    cols = 5
    saved: list[str] = []
    for idx_b, bstr in enumerate(batch_files, start=1):
        items = _read_json(Path(bstr))
        if not items:
            continue
        rows = max(1, (len(items) + cols - 1) // cols)
        canvas = np.full((rows * (cell_h + hdr_h), cols * cell_w, 3), 24, dtype=np.uint8)
        for idx, it in enumerate(items):
            r, c = divmod(idx, cols)
            x0, y0 = c * cell_w, r * (cell_h + hdr_h)
            cv2.rectangle(canvas, (x0, y0), (x0 + cell_w - 2, y0 + hdr_h), (15, 15, 15), -1)
            label = f"{it['pose_id']} ({it['aspect_bucket']})"
            cv2.putText(canvas, label, (x0 + 10, y0 + 24), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (80, 255, 160), 2, cv2.LINE_AA)

            ipath = Path(it["inspect_path"])
            if not ipath.is_absolute():
                ipath = ROOT_DIR / ipath
            if ipath.exists():
                img = cv2.imdecode(np.fromfile(str(ipath), dtype=np.uint8), cv2.IMREAD_COLOR)
                if img is not None:
                    ih, iw = img.shape[:2]
                    scale = min((cell_w - 8) / iw, (cell_h - 8) / ih)
                    nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
                    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
                    ox = x0 + (cell_w - nw) // 2
                    oy = y0 + hdr_h + (cell_h - nh) // 2
                    canvas[oy : oy + nh, ox : ox + nw] = resized
            cv2.rectangle(canvas, (x0, y0), (x0 + cell_w - 1, y0 + hdr_h + cell_h - 1), (70, 70, 70), 1)

        out_p = sheets_dir / f"sheet_{idx_b:02d}.jpg"
        ok, buf = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 84])
        if ok:
            buf.tofile(str(out_p))
            saved.append(str(out_p))
    return saved




def blur_all_pose_thumbnails(
    strength: int = 75,
    max_side: int = 960,
    force: bool = False,
) -> dict[str, Any]:
    """Apply rotated feathered YuNet Gaussian face blur to all analyzed pose_thumbs copies (strictly read-only on source_path)."""
    import cv2
    import numpy as np

    index_data = load_pose_index()
    processed = 0
    skipped_already = 0
    total_faces_blurred = 0
    zero_face_ids: list[str] = []
    missing_ids: list[str] = []

    for it in index_data.get("items", []):
        if it.get("status") != "analyzed":
            continue
        pid = it["pose_id"]
        tp_rel = str(it.get("thumb_path") or f"data/pose_thumbs/{pid}.jpg").replace("\\", "/")
        thumb_abs = Path(tp_rel) if Path(tp_rel).is_absolute() else (ROOT_DIR / tp_rel)
        if not force and it.get("blur_mode") == "gaussian" and thumb_abs.exists():
            skipped_already += 1
            continue

        # Prefer reading crisp original source_path (read-only!) so we never double-compress; fallback to existing thumb
        src_p = Path(str(it.get("source_path") or ""))
        read_p = src_p if src_p.exists() else thumb_abs
        if not read_p.exists():
            missing_ids.append(pid)
            continue

        buf = np.fromfile(str(read_p), dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if img is None:
            missing_ids.append(pid)
            continue

        h, w = img.shape[:2]
        scale = min(1.0, float(max_side) / float(max(w, h)))
        resized = (
            cv2.resize(img, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
            if scale < 1.0
            else img
        )
        blurred, faces = blur_faces_in_bgr(resized, strength=strength)
        thumb_abs.parent.mkdir(parents=True, exist_ok=True)
        ok, out_buf = cv2.imencode(".jpg", blurred, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
        if ok:
            out_buf.tofile(str(thumb_abs))
        it["thumb_path"] = _rel_thumb_str(thumb_abs)
        it["blur_mode"] = "gaussian"
        it["faces_blurred"] = len(faces)
        total_faces_blurred += len(faces)
        if len(faces) == 0:
            zero_face_ids.append(pid)
        processed += 1

    # Remove stale unblurred contact sheets in data/pose_thumbs/sheets/ so no unblurred copies linger
    sheets_dir = THUMBS_DIR / "sheets"
    removed_sheets = 0
    if sheets_dir.exists():
        for sf in sheets_dir.glob("*.jpg"):
            sf.unlink()
            removed_sheets += 1

    save_pose_index(index_data)
    return {
        "ok": True,
        "processed": processed,
        "skipped_already_blurred": skipped_already,
        "total_faces_blurred": total_faces_blurred,
        "zero_face_count": len(zero_face_ids),
        "zero_face_ids": zero_face_ids,
        "missing_ids": missing_ids,
        "removed_unblurred_sheets": removed_sheets,
    }


def upsert_analyzed_poses(records: list[dict[str, Any]]) -> dict[str, Any]:
    index_data = load_pose_index()
    by_id = {it["pose_id"]: it for it in index_data.get("items", [])}
    updated = 0
    errors: list[str] = []

    for rec in records:
        pid = rec.get("pose_id")
        if not pid or pid not in by_id:
            errors.append(f"未知 pose_id: {pid}")
            continue
        target = by_id[pid]
        rec_status = str(rec.get("status") or "analyzed").strip()
        if rec_status == "skipped":
            target["status"] = "skipped"
            target["quality_score"] = 0
            target["summary_zh"] = str(rec.get("summary_zh") or "非人像/纯空镜/静物跳过").strip()
            target["pose_prompt_en"] = ""
            updated += 1
            continue

        prompt_en = (rec.get("pose_prompt_en") or "").strip()
        if not prompt_en:
            errors.append(f"{pid} 缺少必填字段 pose_prompt_en")
            continue

        for key in ("environment", "lighting", "camera", "pose", "expression_gaze", "style"):
            if isinstance(rec.get(key), dict):
                target.setdefault(key, {}).update(rec[key])
        if "quality_score" in rec:
            target["quality_score"] = int(rec["quality_score"])
        if "summary_zh" in rec:
            target["summary_zh"] = str(rec["summary_zh"]).strip()
        target["pose_prompt_en"] = prompt_en
        target["status"] = rec_status
        updated += 1

    save_pose_index(index_data)
    return {
        "updated": updated,
        "errors": errors,
        "total_count": index_data["total_count"],
        "analyzed_count": index_data["analyzed_count"],
    }


def get_pose_stats() -> dict[str, Any]:
    index_data = load_pose_index()
    items = index_data.get("items", [])
    analyzed = [it for it in items if it.get("status") == "analyzed"]
    return {
        "total_count": len(items),
        "analyzed_count": len(analyzed),
        "pending_count": sum(1 for it in items if it.get("status") == "pending"),
        "source_roots": index_data.get("source_roots", []),
        "by_framing": dict(Counter(it.get("camera", {}).get("framing", "unknown") for it in analyzed)),
        "by_anchor": dict(Counter(it.get("environment", {}).get("required_anchor", "unknown") for it in analyzed)),
        "by_pose_category": dict(Counter(it.get("pose", {}).get("pose_category", "unknown") for it in analyzed)),
        "by_style": dict(Counter(it.get("style", {}).get("primary_style", "unknown") for it in analyzed)),
        "by_focal": dict(Counter(it.get("camera", {}).get("focal_feel", "unknown") for it in analyzed)),
    }


def _infer_allowed_anchors(
    bg_hint: str,
    bg_framing: str,
    location_zh: str = "",
    category: str = "",
) -> set[str]:
    low = bg_hint.lower()
    zh = location_zh or ""
    if "mirror" in low or "镜" in zh:
        return {"mirror", "none", "wall", "table_edge"}

    seat_kw_en = ("sofa", "table_chair", "cafe_window", "bench", "stool", "chair", "bed", "dining", "booth", "seat")
    seat_kw_zh = ("凳", "椅", "沙发", "餐桌", "桌", "床", "座", "坐", "卡座", "长凳", "石凳", "木凳", "亭廊")
    if bg_framing == "seat" or any(k in low for k in seat_kw_en) or any(k in zh for k in seat_kw_zh):
        allowed = {"chair_seat", "none"}
        if any(k in low for k in ("steps", "bleachers", "stair")) or any(k in zh for k in ("阶", "梯", "看台")):
            allowed.add("steps")
        if "window" in low or "窗" in zh:
            allowed.add("window_sill")
            allowed.add("table_edge")
        if any(k in low for k in ("table", "cafe", "dining", "bar", "desk")) or any(k in zh for k in ("桌", "餐", "吧台", "咖啡")):
            allowed.add("table_edge")
        if any(k in low for k in ("wall", "room", "indoor")) or category == "cafe_indoor" or any(k in zh for k in ("墙", "厅", "室", "屋")):
            allowed.add("wall")
        return allowed

    allowed = {"none"}
    if (
        category == "cafe_indoor"
        or any(k in low for k in ("wall", "corridor", "hallway", "lobby", "vanity", "bookstore", "mall", "store", "facade", "room", "cafe", "indoor"))
        or any(k in zh for k in ("墙", "廊", "厅", "门", "店", "书", "壁", "室", "馆", "窗帘", "卫浴", "花墙", "木屋", "餐厅"))
    ):
        allowed.add("wall")
    if (
        any(k in low for k in ("rooftop", "promenade", "parapet", "corridor", "bleachers", "mall", "railing", "balcony", "bridge", "terrace", "overlook", "pier", "breakwater", "chain"))
        or any(k in zh for k in ("栏", "护墙", "桥", "阳台", "露台", "天台", "堤", "栈道", "护栏", "铁链", "步道"))
    ):
        allowed.add("railing")
    if any(k in low for k in ("steps", "bleachers", "stair")) or any(k in zh for k in ("台阶", "石阶", "楼梯", "看台")):
        allowed.add("steps")
    if "window" in low or "窗" in zh:
        allowed.add("window_sill")
    if any(k in low for k in ("table", "counter", "bar", "vanity", "desk")) or any(k in zh for k in ("桌", "台", "吧台")):
        allowed.add("table_edge")
    return allowed


FRAMING_ORDER = {"closeup": 1, "half": 2, "three_quarter": 3, "full": 4}


def _load_db_pose_usage() -> dict[str, int]:
    db_path = ROOT_DIR / "data" / "experiments.db"
    usage: dict[str, int] = {}
    if not db_path.exists():
        return usage
    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT image_stage_json FROM experiments WHERE status != 'rejected'").fetchall()
        conn.close()
        for r in rows:
            stage = json.loads(r["image_stage_json"] or "{}")
            for ref in stage.get("ref_images") or []:
                s = str(ref).replace("\\", "/")
                if "pose_" in s:
                    stem = Path(s).stem
                    if stem.startswith("pose_"):
                        usage[stem] = usage.get(stem, 0) + 1
    except Exception:
        pass
    return usage


def match_poses_for_background(
    bg_query: str = "",
    style: str = "",
    framing: str = "",
    max_framing: str = "",
    anchors_override: str = "",
    lighting_override: str = "",
    allow_landscape: bool = False,
    count: int = 3,
    seed: int | None = None,
    exclude_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Select `count` physically-compatible, gaze-diverse poses with top-tier randomized rotation across the full library."""
    index_data = load_pose_index()
    analyzed = [
        it for it in index_data.get("items", [])
        if it.get("status") == "analyzed" and int(it.get("quality_score", 4)) >= 3
    ]
    if not analyzed:
        return {"ok": False, "reason": "pose_library 中暂无已分析完成的动作样片（请先运行 pose-scan 并完成视觉入库）", "matches": []}

    rng = random.Random(seed)
    db_usage = _load_db_pose_usage()
    # Pre-assign random tie-breaker per pose so equal-tier candidates rotate across 素材1 & 素材2 instead of always picking pose_0001
    tie_noise = {it["pose_id"]: rng.random() for it in analyzed}

    bg_framing = framing
    bg_lighting = lighting_override
    bg_location_zh = ""
    bg_category = ""
    matched_bg_path = ""
    if bg_query and BG_INDEX_PATH.exists():
        bg_idx = _read_json(BG_INDEX_PATH)
        norm_q = bg_query.replace("\\", "/").strip()
        low_q = norm_q.lower()
        found = False
        # Exact path or location id match first
        for loc in bg_idx.get("locations", []):
            for v in loc.get("views", []):
                vp = str(v.get("path", "")).replace("\\", "/")
                if norm_q.endswith(vp) or loc.get("id") == norm_q:
                    bg_framing = bg_framing or v.get("framing", "")
                    bg_lighting = bg_lighting or v.get("lighting", "")
                    bg_location_zh = str(loc.get("location", ""))
                    bg_category = str(loc.get("category", ""))
                    matched_bg_path = vp
                    found = True
                    break
            if found:
                break
        # Fuzzy Chinese location / id substring fallback
        if not found:
            for loc in bg_idx.get("locations", []):
                if low_q in str(loc.get("location", "")).lower() or low_q in str(loc.get("id", "")).lower():
                    v0 = (loc.get("views") or [{}])[0]
                    bg_framing = bg_framing or v0.get("framing", "")
                    bg_lighting = bg_lighting or v0.get("lighting", "")
                    bg_location_zh = str(loc.get("location", ""))
                    bg_category = str(loc.get("category", ""))
                    matched_bg_path = str(v0.get("path", "")).replace("\\", "/")
                    break

    if anchors_override:
        allowed_anchors = {a.strip() for a in anchors_override.split(",") if a.strip()}
        allowed_anchors.add("none")
    else:
        allowed_anchors = _infer_allowed_anchors(
            matched_bg_path or bg_query,
            bg_framing,
            location_zh=bg_location_zh,
            category=bg_category,
        )

    # Auto-cap max_framing when the chosen real background is half-body framing so full-body poses aren't forced in
    effective_max_framing = max_framing
    if not effective_max_framing and bg_framing == "half":
        effective_max_framing = "half"
    max_frm_rank = FRAMING_ORDER.get(effective_max_framing, 99) if effective_max_framing else 99

    bg_low = (matched_bg_path or bg_query).lower()
    is_indoor_bg = (
        bg_category == "cafe_indoor"
        or any(k in bg_low for k in ("indoor", "cafe", "mall", "bedroom", "lobby", "vanity", "hallway", "bookstore", "room"))
        or any(k in bg_location_zh for k in ("室内", "餐", "屋", "房", "厅", "卫浴", "咖啡", "沙发", "墙", "镜", "窗帘", "火炉"))
    )
    wants_railing = "railing" in allowed_anchors
    is_seat = bg_framing == "seat" or "chair_seat" in allowed_anchors
    is_mirror = "mirror" in allowed_anchors or "mirror" in bg_low or "镜" in bg_location_zh

    def _compatible(it: dict[str, Any]) -> bool:
        if not allow_landscape and it.get("aspect_bucket") == "landscape":
            return False
        anc = it.get("environment", {}).get("required_anchor", "none")
        if (bg_query or anchors_override) and anc not in allowed_anchors:
            return False
        it_frm = it.get("camera", {}).get("framing", "half")
        if framing and it_frm != framing:
            return False
        if FRAMING_ORDER.get(it_frm, 2) > max_frm_rank:
            return False
        if is_indoor_bg and it.get("pose", {}).get("needed_prop") in {"umbrella", "glasses"}:
            return False
        return True

    pool = [it for it in analyzed if _compatible(it)]

    used_gazes: set[str] = set()

    def _tier_key(
        it: dict[str, Any],
        preferred_cats: set[str],
        preferred_framings: set[str],
        prefer_anchor_bonus: set[str],
    ) -> tuple[Any, ...]:
        anc = it.get("environment", {}).get("required_anchor", "none")
        posture = it.get("pose", {}).get("base_posture", "")
        gaze = it.get("expression_gaze", {}).get("gaze_target", "")
        anc_bonus = 1 if (anc in prefer_anchor_bonus or (is_seat and posture == "seated" and "chair_seat" in prefer_anchor_bonus)) else 0
        cat_match = 1 if it.get("pose", {}).get("pose_category") in preferred_cats else 0
        frm_match = 1 if it.get("camera", {}).get("framing") in preferred_framings else 0
        gaze_fresh = 1 if gaze not in used_gazes else 0
        eff_usage = int(it.get("usage_count", 0)) + db_usage.get(it["pose_id"], 0)
        q_ok = 1 if int(it.get("quality_score", 4)) >= 4 else 0
        return (
            -anc_bonus,
            -frm_match,
            -cat_match,
            -gaze_fresh,
            -q_ok,
            eff_usage,
        )

    def _candidate_weight(it: dict[str, Any]) -> float:
        w = 1.0
        if style and it.get("style", {}).get("primary_style") == style:
            w *= 2.2
        if int(it.get("quality_score", 4)) >= 5:
            w *= 1.35
        if bg_lighting and it.get("lighting", {}).get("type") == bg_lighting:
            w *= 1.15
        eff_usage = int(it.get("usage_count", 0)) + db_usage.get(it["pose_id"], 0)
        return w / (1.0 + eff_usage * 3.0)

    slot1_anc = {"chair_seat", "window_sill", "table_edge"} if is_seat else set()
    slot2_anc = (
        {"mirror"}
        if is_mirror
        else ({"chair_seat", "table_edge"} if is_seat else ({"railing"} if wants_railing else set()))
    )
    if effective_max_framing == "half":
        slot_specs = [
            ({"cover_hero", "prop_interaction"}, {"half"}, slot1_anc),
            ({"prop_interaction", "closeup_mood", "cover_hero"}, {"half", "closeup"}, slot2_anc),
            ({"closeup_mood", "prop_interaction"}, {"closeup", "half"}, set()),
        ]
    else:
        slot_specs = [
            ({"cover_hero", "prop_interaction"}, {"half", "three_quarter"}, slot1_anc),
            (
                {"mirror_selfie"} if is_mirror else ({"full_proportion", "prop_interaction"} if is_seat else {"full_proportion", "candid_motion"}),
                {"full", "three_quarter"},
                slot2_anc,
            ),
            ({"closeup_mood", "prop_interaction"}, {"closeup", "half"}, set()),
        ]

    chosen: list[dict[str, Any]] = []
    used_ids: set[str] = set(exclude_ids or set())
    for idx in range(count):
        pref_cats, pref_frms, pref_anc = slot_specs[idx % len(slot_specs)]
        candidates = [it for it in pool if it["pose_id"] not in used_ids]
        if not candidates:
            break
        keyed = [( _tier_key(it, pref_cats, pref_frms, pref_anc), it) for it in candidates]
        best_tier = min(k for k, _ in keyed)
        # Collect ALL poses in the best compatibility tier (relaxing cat_match slightly if pool < 6)
        top_band = [it for k, it in keyed if k == best_tier]
        if len(top_band) < 6:
            top_band = [it for k, it in keyed if k[:2] == best_tier[:2] and k[3:5] == best_tier[3:5]] or top_band
        weights = [_candidate_weight(it) for it in top_band]
        best = rng.choices(top_band, weights=weights, k=1)[0]
        used_ids.add(best["pose_id"])
        used_gazes.add(best.get("expression_gaze", {}).get("gaze_target", ""))
        raw_thumb = str(best.get("thumb_path", "") or "").replace("\\", "/")
        rel_thumb = ""
        if raw_thumb:
            if "data/pose_thumbs/" in raw_thumb:
                rel_thumb = "data/pose_thumbs/" + raw_thumb.split("data/pose_thumbs/", 1)[1].lstrip("/")
            else:
                try:
                    rel_thumb = Path(raw_thumb).resolve().relative_to(ROOT_DIR.resolve()).as_posix()
                except ValueError:
                    rel_thumb = raw_thumb
        chosen.append(
            {
                "slot": idx + 1,
                "pose_id": best["pose_id"],
                "ref4_workspace_path": rel_thumb or best["source_path"],
                "source_path": best["source_path"],
                "summary_zh": best.get("summary_zh", ""),
                "style": best.get("style", {}).get("primary_style", ""),
                "framing": best.get("camera", {}).get("framing"),
                "focal_feel": best.get("camera", {}).get("focal_feel"),
                "gaze_target": best.get("expression_gaze", {}).get("gaze_target"),
                "required_anchor": best.get("environment", {}).get("required_anchor"),
                "pose_category": best.get("pose", {}).get("pose_category"),
                "needed_prop": best.get("pose", {}).get("needed_prop"),
                "pose_prompt_en": best.get("pose_prompt_en", ""),
            }
        )

    return {
        "ok": len(chosen) == count,
        "reason": "" if len(chosen) == count else f"只找到 {len(chosen)} 个符合条件的不同动作。",
        "bg_query": bg_query,
        "inferred_allowed_anchors": sorted(allowed_anchors),
        "count": len(chosen),
        "matches": chosen,
    }
