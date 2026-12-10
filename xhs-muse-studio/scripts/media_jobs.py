"""Run photo styling and image QA on review bundles."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterator

from image_qa import run_bundle_auto_qa
from photo_realism import PRESETS, apply_realism


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def _review_bundle(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    review = Path(args.workspace) / "queue" / "01_review"
    bundles = []
    if review.is_dir():
        for folder in sorted(review.iterdir()):
            meta_path = folder / "meta.json"
            if not folder.is_dir() or folder.is_symlink() or not meta_path.is_file() or meta_path.is_symlink():
                continue
            if folder.resolve().parent != review.resolve():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                if folder.name == args.exp_id:
                    raise ValueError(f"无法读取实验包元数据：{meta_path}") from exc
                continue
            if isinstance(meta, dict) and (folder.name == args.exp_id or meta.get("exp_id") == args.exp_id):
                bundles.append((folder, meta))
    if not bundles:
        raise FileNotFoundError(f"在待审核目录 {review} 找不到实验包 {args.exp_id}")
    if len(bundles) > 1:
        raise ValueError(f"待审核目录中有多个实验包匹配 {args.exp_id}")
    return bundles[0]


def _within(root: Path, name: str | Path) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"路径需位于 {root} 下：{name}")
    return path


def _existing_image(path: Path) -> Path:
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        raise ValueError(f"不支持的图片格式：{path}")
    if not path.is_file():
        raise FileNotFoundError(f"找不到图片文件：{path}")
    return path


def _stage(meta: dict[str, Any]) -> dict[str, Any]:
    stage = meta.setdefault("image_stage", {})
    if not isinstance(stage, dict):
        raise ValueError("meta.json 的 image_stage 必须是对象")
    return stage


def _declared_images(bundle: Path, stage: dict[str, Any]) -> list[Path]:
    names = stage.get("slide_files") or []
    if not isinstance(names, list) or any(not isinstance(name, str) or not name for name in names):
        raise ValueError("meta.json 的 image_stage.slide_files 必须为图片文件名列表")
    paths = []
    for name in names:
        path = _within(bundle, name)
        if path.parent != bundle.resolve():
            raise ValueError(f"生成的照片须位于实验包顶层：{name}")
        paths.append(_existing_image(path))
    if len(set(paths)) != len(paths):
        raise ValueError("meta.json 中存在重复的生成图片")
    return paths


def _ref1(bundle: Path, stage: dict[str, Any], explicit: str | None) -> Path | None:
    if explicit:
        return _existing_image((bundle / explicit).resolve())
    refs = stage.get("ref_images") or []
    if not refs:
        return None
    if not isinstance(refs, list) or not isinstance(refs[0], str):
        raise ValueError("meta.json 的 image_stage.ref_images 必须为参考图文件名列表")
    return _existing_image(_within(bundle, refs[0]))


def _hidden_faces(bundle: Path, stage: dict[str, Any]) -> set[Path]:
    hidden = set()
    for shot in stage.get("shots") or []:
        if not isinstance(shot, dict) or shot.get("face_visible") is not False:
            continue
        slide = shot.get("slide_name") or shot.get("slide_file")
        if isinstance(slide, str) and slide:
            hidden.add(_within(bundle, slide))
    return hidden


@contextmanager
def _staged_file(target: Path, *, keep_existing: bool = False) -> Iterator[Path]:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=f".{target.stem}-", suffix=target.suffix, dir=target.parent, delete=False,
    ) as artifact:
        staged = Path(artifact.name)
    try:
        yield staged
        if not keep_existing or not target.exists():
            os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def _save_json(target: Path, data: dict[str, Any]) -> None:
    with _staged_file(target) as staged:
        staged.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _copy_pristine(source: Path, backup: Path) -> None:
    if not backup.is_file():
        with _staged_file(backup, keep_existing=True) as staged:
            shutil.copy2(source, staged)


def _post_photo(args: argparse.Namespace) -> dict[str, Any]:
    bundle, meta = _review_bundle(args)
    stage = _stage(meta)
    photos = _declared_images(bundle, stage)
    if not photos:
        raise FileNotFoundError("请先在 image_stage.slide_files 登记生成图片")
    if args.seed is not None and args.seed < 0:
        raise ValueError("seed 必须为非负整数")
    raw_dir = _within(bundle, "raw_images")
    backups = [_within(raw_dir, photo.name) for photo in photos]
    processed = []
    # Render every slide before replacing any, so a bad source can be fixed and retried.
    with ExitStack() as renders:
        for index, (photo, backup) in enumerate(zip(photos, backups)):
            staged = renders.enter_context(_staged_file(photo))
            seed = args.seed + index if args.seed is not None else None
            source = backup if backup.is_file() else photo
            result = apply_realism(source, staged, preset=args.preset, seed=seed)
            processed.append({"file": photo.name, **result})
        for photo, backup in zip(photos, backups):
            _copy_pristine(photo, backup)
    stage["post_photo"] = {
        "applied": True,
        "preset": args.preset,
        "backend": processed[0]["backend"],
        "grain_sigma": processed[0]["grain_sigma"],
        "backup_dir": "raw_images",
        "files": [photo.name for photo in photos],
        "sha256": {photo.name: sha256(photo.read_bytes()).hexdigest() for photo in photos},
    }
    meta["status"] = "draft"
    _save_json(_within(bundle, "meta.json"), meta)
    return {
        "ok": True, "exp_id": args.exp_id, "preset": args.preset,
        "backend": processed[0]["backend"], "backup_dir": str(raw_dir), "processed": processed,
    }


def _auto_qa(args: argparse.Namespace) -> dict[str, Any]:
    bundle, meta = _review_bundle(args)
    stage = _stage(meta)
    images = _declared_images(bundle, stage)
    if not images:
        raise FileNotFoundError("请先在 image_stage.slide_files 登记生成图片")
    report = run_bundle_auto_qa(
        bundle, ref1_path=_ref1(bundle, stage, args.ref1),
        images=images, hidden_faces=_hidden_faces(bundle, stage),
    )
    report["report_file"] = str(_within(bundle, "qa_report.json"))
    report["sha256"] = {photo.name: sha256(photo.read_bytes()).hexdigest() for photo in images}
    _save_json(Path(report["report_file"]), report)
    return report


def register(subparsers: Any) -> None:
    post = subparsers.add_parser("post-photo", help="应用轻量手机相机质感并保留原始生成图")
    post.add_argument("exp_id")
    post.add_argument("--preset", choices=tuple(PRESETS), default="subtle")
    post.add_argument("--seed", type=int)
    post.set_defaults(handler=_post_photo)

    qa = subparsers.add_parser("auto-qa", help="检查图片分辨率、清晰度与脸部一致性")
    qa.add_argument("exp_id")
    qa.add_argument("--ref1")
    qa.set_defaults(handler=_auto_qa)
