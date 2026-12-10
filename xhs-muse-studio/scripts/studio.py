"""Local helper commands for the xhs-muse-studio image-generation Skill."""

from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
from uuid import uuid4


def initialize(args):
    from workspace import REFS, REVIEW, SKILL_DIR, WORKSPACE

    for directory in ("characters", "wardrobe", "real_backgrounds", "pose_library", "props_scenes"):
        (REFS / directory).mkdir(parents=True, exist_ok=True)
    REVIEW.mkdir(parents=True, exist_ok=True)
    seeded = []
    if args.demo:
        demo = SKILL_DIR / "assets" / "demo"
        pending = []
        for source in sorted(path for path in demo.rglob("*") if path.is_file()):
            relative = source.relative_to(demo)
            target = WORKSPACE / relative
            if target.exists():
                if target.read_bytes() != source.read_bytes():
                    raise ValueError(f"工作区已有不同的素材或索引：{target}。请用单独的工作区演练。")
                continue
            pending.append((source, target, relative))
        for source, target, relative in pending:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            seeded.append(relative.as_posix())
    return {"ok": True, "workspace": str(WORKSPACE), "demo_files_installed": seeded}


def plan_shoot(args):
    from asset_picker import plan_shoot as choose
    from workspace import PLANS, source_path, write_json

    keys = (
        "character", "outfit", "outfit_mode", "outfit_count", "outfit_category", "outfit_style",
        "outfit_season", "outfit_color", "outfit_keyword", "outfit_exclude", "top", "bottom",
        "shoes", "with_shoes", "bg_count", "bg_category", "bg_lighting", "bg_framing",
        "bg_keyword", "bg_source", "bg_max_framing", "bg_anchors", "pose_style", "poses_per_bg", "seed",
    )
    if not 1 <= args.poses_per_bg <= 12 or not 1 <= args.bg_count <= 12 or not 1 <= args.outfit_count <= 12:
        raise ValueError("动作、背景和穿搭的数量必须在 1 到 12 之间。")
    options = {key: getattr(args, key) for key in keys}
    for key in ("character", "outfit", "top", "bottom", "shoes"):
        options[key] = explicit_input(options[key])
    result = choose(**options, bg_queries=[explicit_input(value) for value in args.bg], record_usage=False)
    if not result.get("ok"):
        return result
    reference = result["character"].get("ref_path")
    if not reference or not source_path(reference).is_file():
        return {"ok": False, "stage": "character", "reason": "请上传人物图并用 --character 指定它，或明确选择人物库。"}
    plan_id = uuid4().hex[:16]
    result.update(plan_id=plan_id, status="preview", created_on=datetime.now().strftime("%Y%m%d"))
    write_json(PLANS / f"{plan_id}.json", result)
    return result


def explicit_input(value):
    from workspace import IMAGE_EXTS, source_path

    if not value or Path(value).suffix.lower() not in IMAGE_EXTS:
        return value
    for candidate in (source_path(value), Path(value).expanduser().resolve()):
        if candidate.is_file():
            return str(candidate)
    return value


def load_plan(plan_id):
    from workspace import PLANS, read_json

    if not re.fullmatch(r"[0-9a-f]{16}", plan_id):
        raise ValueError("请使用 plan-shoot 返回的 plan_id。")
    path = PLANS / f"{plan_id}.json"
    return path, read_json(path)


def confirm_plan(args):
    from workspace import source_path, write_json

    path, plan = load_plan(args.plan_id)
    for shot in (shot for block in plan["plan"] for shot in block["shots"]):
        for reference in shot["ref_images_ordered"]:
            if not source_path(reference).is_file():
                raise FileNotFoundError(f"已选参考图找不到：{reference}。请重新选材。")
    if plan["status"] != "confirmed":
        plan["status"] = "confirmed"
        write_json(path, plan)
    return {"ok": True, "plan_id": args.plan_id, "status": plan["status"]}


def new_bundle(args):
    from workspace import REVIEW, source_path, write_json

    _, plan = load_plan(args.plan)
    if plan.get("status") != "confirmed":
        raise ValueError("需要先按用户确认的服装和场景执行 confirm-plan。")
    if not re.fullmatch(r"[0-9]{8}", plan.get("created_on", "")):
        raise ValueError("计划日期格式不正确，请重新选材。")
    REVIEW.mkdir(parents=True, exist_ok=True)
    # A stable ID makes the same plan safe to resume on another invocation.
    exp_id = f'{plan["created_on"]}_{args.plan[:8]}'
    final_path = REVIEW / exp_id
    if final_path.exists():
        raise ValueError(f"这份计划已经建档，请继续使用 {exp_id}。")
    copied, shots, source_refs = {}, [], []
    with tempfile.TemporaryDirectory(prefix=".new-", dir=REVIEW) as temp:
        staging = Path(temp) / exp_id
        ref_dir = staging / "references"
        ref_dir.mkdir(parents=True)

        def collect(value):
            source = source_path(value)
            if not source.is_file():
                raise FileNotFoundError(f"参考图找不到：{value}")
            if source not in copied:
                safe_name = f"ref_{len(copied) + 1:02d}{source.suffix.lower()}"
                shutil.copy2(source, ref_dir / safe_name)
                copied[source] = f"references/{safe_name}"
            source_refs.append(value)
            return copied[source]

        for block in plan["plan"]:
            lighting = block["background"].get("lighting_reference") or ""
            for raw in block["shots"]:
                shot = dict(raw)
                shot["ref_images_ordered"] = [collect(value) for value in raw["ref_images_ordered"]]
                if raw.get("continuity_anchor_append"):
                    shot["ref_images_ordered"].append("slide_01.png")
                if lighting:
                    shot["lighting_reference"] = collect(lighting)
                shots.append(shot)
        files = [shot["slide_name"] for shot in shots]
        meta = {
            "exp_id": exp_id, "plan_id": args.plan, "topic": args.topic, "status": "draft",
            "content_type": "image_post", "pipeline_mode": "img2img_carousel",
            "batch_id": args.batch,
            "prompt_tags": {"ref_strategy": "same_bg_multi_pose", "realism_mode": "douyin_raw_phone"},
            "image_stage": {
                "aspect_ratio": "3:4", "slide_files": files, "ref_images": list(copied.values()),
                "shots": shots, "asset_sources": sorted(set(source_refs)),
            },
        }
        write_json(staging / "meta.json", meta)
        if final_path.exists():
            raise ValueError(f"这份计划已经建档，请继续使用 {exp_id}。")
        staging.rename(final_path)
    return {"ok": True, "exp_id": exp_id, "bundle_dir": str(final_path), "slide_files": files}


def review_bundle(exp_id):
    from workspace import REVIEW, read_json

    if not re.fullmatch(r"[0-9]{8}_[a-f0-9]{8}", exp_id):
        raise ValueError("实验编号格式不正确，请使用 new 返回的 exp_id。")
    bundle = REVIEW / exp_id
    return bundle, read_json(bundle / "meta.json")


def load_image(path):
    try:
        from PIL import Image, ImageOps
    except ImportError as error:
        raise RuntimeError("请先安装 requirements.txt 中的 Pillow 依赖。") from error
    try:
        with Image.open(path) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > 36_000_000:
                raise ValueError(f"只支持不超过 3600 万像素的 JPEG、PNG 和 WebP：{path}")
            return ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError(f"无法解码图片：{path}") from error


def add_slide(args):
    from workspace import write_json

    bundle, meta = review_bundle(args.exp_id)
    stage = meta["image_stage"]
    if args.name not in stage["slide_files"]:
        raise ValueError(f"这个审核包未声明成片 {args.name}。")
    prompt = args.prompt_file.read_text(encoding="utf-8-sig").strip() if args.prompt_file else ""
    if args.prompt_file and not prompt:
        raise ValueError("实际提示词文件是空的。")
    image = load_image(args.image)
    if image.width * 4 != image.height * 3:
        raise ValueError(f"图文成片应为 3:4，当前为 {image.width}×{image.height}。")
    target = bundle / args.name
    if target.exists() and not args.replace:
        raise FileExistsError(f"{target} 已存在。需要替换时请明确传 --replace。")
    with tempfile.NamedTemporaryFile(suffix=".png", dir=bundle, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        image.save(temporary, format="PNG")
        if target.exists():
            archive = bundle / "revisions" / uuid4().hex[:10]
            archive.mkdir(parents=True)
            for previous in (target, bundle / "raw_images" / args.name, bundle / "qa_report.json"):
                if previous.is_file():
                    previous.rename(archive / (f"raw_{args.name}" if previous.parent.name == "raw_images" else previous.name))
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    shot = next(shot for shot in stage["shots"] if shot["slide_name"] == args.name)
    if prompt:
        shot["prompt_en"] = prompt
    else:
        shot.pop("prompt_en", None)
    if args.note:
        shot["review_note"] = args.note
    shot["face_visible"] = not args.back_view
    stage.pop("post_photo", None)
    meta["status"] = "draft"
    write_json(bundle / "meta.json", meta)
    return {"ok": True, "file": str(target), "width": image.width, "height": image.height}


def check_copy(data):
    from workspace import WORKSPACE, read_json

    if not isinstance(data, dict):
        raise ValueError("文案文件必须是 JSON 对象。")
    rule_file = WORKSPACE / "copy-limits.json"
    limits = read_json(rule_file) if rule_file.exists() else {}
    title_max = int(limits.get("title_max", 20))
    body_max = int(limits.get("body_max", 45))
    tags_min = int(limits.get("tags_min", 1))
    tags_max = int(limits.get("tags_max", 5))
    comment_max = int(limits.get("first_comment_max", 15))
    if not (1 <= title_max <= 20 and body_max >= 0 and 0 <= tags_min <= tags_max and comment_max >= 0):
        raise ValueError("copy-limits.json 的文案限制不合法。")
    title = data.get("selected_title")
    candidates = data.get("title_candidates")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= title_max:
        raise ValueError(f"selected_title 必须为 1 到 {title_max} 个字符。")
    if not isinstance(candidates, list) or len(candidates) != 3 or any(
        not isinstance(item, dict) or not isinstance(item.get("title"), str)
        or not 1 <= len(item["title"].strip()) <= title_max for item in candidates
    ):
        raise ValueError(f"title_candidates 必须包含三个不超过 {title_max} 字的标题对象。")
    if title not in {item["title"] for item in candidates}:
        raise ValueError("selected_title 必须来自三个候选标题。")
    if len({item["title"].strip() for item in candidates}) != 3:
        raise ValueError("三个候选标题需要各不相同。")
    if not isinstance(data.get("body"), str) or len(data["body"]) > body_max:
        raise ValueError(f"正文应为字符串，长度最多 {body_max} 字，可以留空。")
    tags = data.get("hashtags")
    if not isinstance(tags, list) or not tags_min <= len(tags) <= tags_max or any(
        not isinstance(tag, str) or not tag.startswith("#") or len(tag.strip()) <= 1 for tag in tags
    ):
        raise ValueError(f"hashtags 需要 {tags_min} 到 {tags_max} 个以 # 开头的话题。")
    if not data["body"].strip() and not tags:
        raise ValueError("正文与话题不能同时留空。")
    if not isinstance(data.get("first_comment", ""), str) or len(data.get("first_comment", "")) > comment_max:
        raise ValueError(f"首评最多 {comment_max} 字，可以留空。")
    if data.get("ai_disclosure") is not True:
        raise ValueError("AI 生图草稿的 ai_disclosure 必须为 true。")


def save_copy(args):
    from workspace import read_json, write_json

    bundle, meta = review_bundle(args.exp_id)
    data = read_json(args.file)
    if not isinstance(data, dict):
        raise ValueError("文案文件必须是 JSON 对象。")
    check_copy(data)
    write_json(bundle / "copy.json", data)
    meta["status"] = "draft"
    write_json(bundle / "meta.json", meta)
    return {"ok": True, "file": str(bundle / "copy.json")}


def finalize(args):
    from workspace import read_json, record_usage, within, write_json

    bundle, meta = review_bundle(args.exp_id)
    stage = meta["image_stage"]
    files = stage["slide_files"]
    if not files:
        raise ValueError("审核包还没有声明成片。")
    for name in files:
        path = within(bundle, name)
        image = load_image(path)
        if image.width * 4 != image.height * 3:
            raise ValueError(f"{name} 的宽高比应为 3:4。")
    for reference in stage["ref_images"]:
        if not within(bundle, reference).is_file():
            raise FileNotFoundError(f"审核包缺少参考图 {reference}。")
    check_copy(read_json(bundle / "copy.json"))
    qa = read_json(bundle / "qa_report.json")
    results = qa.get("images", [])
    if not qa.get("ok") or {item["file"] for item in results} != set(files):
        raise ValueError("请对声明的全部成片重新执行 auto-qa。")
    current_hashes = {name: sha256(within(bundle, name).read_bytes()).hexdigest() for name in files}
    if stage.get("post_photo", {}).get("sha256") != current_hashes:
        raise ValueError("请对声明的全部成片执行 post-photo。")
    if qa.get("sha256") != current_hashes:
        raise ValueError("成片在上次质检后发生变化，请重新运行 auto-qa。")
    record_usage(args.exp_id, stage["asset_sources"])
    meta["status"] = "review_ready"
    write_json(bundle / "meta.json", meta)
    missing_prompts = [shot["slide_name"] for shot in stage["shots"] if not shot.get("prompt_en")]
    return {"ok": True, "status": meta["status"], "bundle_dir": str(bundle),
            "warnings": qa.get("warnings", []), "slides_without_actual_prompt": missing_prompts}


def library_command(args):
    from library_ingest import import_assets, import_manifest

    if args.command == "import-pack":
        from asset_pack import import_pack

        return import_pack(args)
    return import_assets(args) if args.command == "import-assets" else import_manifest(args)


def capture_command(args):
    from link_capture import capture_links, open_login

    return open_login(args) if args.command == "capture-login" else capture_links(args)


def list_library(args):
    from asset_picker import list_backgrounds_summary, list_wardrobe_summary

    if args.command == "wardrobe-list":
        return list_wardrobe_summary(category=args.category, keyword=args.keyword, style=args.style)
    return list_backgrounds_summary(
        category=args.category, keyword=args.keyword, lighting=args.lighting, limit=args.limit,
    )


def pose_command(args):
    from pose_ingestor import (
        get_pose_stats, match_poses_for_background, scan_pose_directory, upsert_analyzed_poses,
    )
    from workspace import read_json

    if args.command == "pose-scan":
        return scan_pose_directory(args.directory, batch_size=args.batch_size)
    if args.command == "pose-upsert":
        records = read_json(args.file)
        if not isinstance(records, list):
            raise ValueError("动作标注必须是 JSON 数组。")
        result = upsert_analyzed_poses(records)
        return {"ok": not result.get("errors"), **result}
    if args.command == "pose-stats":
        return get_pose_stats()
    return match_poses_for_background(
        bg_query=args.bg, max_framing=args.max_framing, anchors_override=args.anchors,
        lighting_override=args.lighting, count=args.count, seed=args.seed,
    )


def create_parser():
    import media_jobs

    parser = argparse.ArgumentParser(description="小红书生图 Skill 的本地辅助脚本")
    parser.add_argument("--workspace", type=Path, default=Path(os.environ.get("XHS_MUSE_STUDIO_WORKSPACE", "xhs-workspace")))
    commands = parser.add_subparsers(dest="command", required=True)

    def route(name, handler):
        sub = commands.add_parser(name)
        sub.set_defaults(handler=handler)
        return sub

    route("init", initialize).add_argument("--demo", action="store_true")
    plan = route("plan-shoot", plan_shoot)
    plan.add_argument("--character", default="")
    plan.add_argument("--outfit", default="random")
    plan.add_argument("--outfit-mode", choices=("auto", "complete", "mix"), default="auto")
    for name in ("outfit-category", "outfit-style", "outfit-season", "outfit-color", "outfit-keyword",
                 "outfit-exclude", "top", "bottom", "shoes", "bg-category", "bg-lighting",
                 "bg-framing", "bg-keyword", "bg-anchors", "pose-style"):
        plan.add_argument(f"--{name}", default="")
    plan.add_argument("--bg-source", choices=("", "photo", "ai", "all"), default="")
    plan.add_argument("--bg-max-framing", choices=("", "closeup", "half", "three_quarter", "full"), default="")
    plan.add_argument("--with-shoes", action="store_true")
    plan.add_argument("--outfit-count", type=int, default=1)
    plan.add_argument("--bg", action="append", default=[])
    plan.add_argument("--bg-count", type=int, default=1)
    plan.add_argument("--poses-per-bg", type=int, default=3)
    plan.add_argument("--seed", type=int)
    route("confirm-plan", confirm_plan).add_argument("plan_id")
    bundle = route("new", new_bundle)
    bundle.add_argument("--plan", required=True)
    bundle.add_argument("--topic", default="")
    bundle.add_argument("--batch", default="W01_custom_3poses")
    slide = route("add-slide", add_slide)
    slide.add_argument("exp_id")
    slide.add_argument("name")
    slide.add_argument("image", type=Path)
    slide.add_argument("--prompt-file", type=Path)
    slide.add_argument("--note", default="")
    slide.add_argument("--back-view", action="store_true")
    slide.add_argument("--replace", action="store_true")
    copy = route("save-copy", save_copy)
    copy.add_argument("exp_id")
    copy.add_argument("file", type=Path)
    route("finalize", finalize).add_argument("exp_id")
    media_jobs.register(commands)

    importer = route("import-assets", library_command)
    kinds = ("character", "wardrobe", "background", "pose")
    importer.add_argument("kind", choices=kinds)
    importer.add_argument("directory", type=Path)
    importer.add_argument("--category", default="")
    importer.add_argument("--title", default="")
    importer.add_argument("--source-type", choices=("photo", "ai"), default="photo")
    importer.add_argument("--lighting", default="overcast")
    importer.add_argument("--max-framing", choices=("closeup", "half", "three_quarter", "full"), default="full")
    importer.add_argument("--anchors", default="none")
    importer.add_argument("--lighting-reference", type=Path)
    pack = route("import-pack", library_command)
    pack.add_argument("source")
    pack.add_argument("--kind", choices=kinds)
    pack.add_argument("--category", default="", help="Wardrobe or background category")
    pack.add_argument("--ref", help="GitHub branch, tag, or commit")
    pack.add_argument("--subdir", help="Asset directory relative to the source root")
    wardrobe = route("wardrobe-list", list_library)
    backgrounds = route("bg-list", list_library)
    for catalogue in (wardrobe, backgrounds):
        catalogue.add_argument("--category", default="")
        catalogue.add_argument("--keyword", default="")
    wardrobe.add_argument("--style", default="")
    backgrounds.add_argument("--lighting", default="")
    backgrounds.add_argument("--limit", type=int, default=15)
    for command in ("taobao-import", "xhs-import"):
        sub = route(command, library_command)
        sub.add_argument("manifest", type=Path)
        sub.add_argument("--download", action="store_true")
    capture = route("capture-link", capture_command)
    capture.add_argument("share", nargs="*")
    capture.add_argument("--from-file", type=Path)
    capture.add_argument("--links-only", action="store_true")
    capture.add_argument("--visible", action="store_true")
    auth = capture.add_mutually_exclusive_group()
    auth.add_argument("--use-saved-login", action="store_true")
    auth.add_argument("--use-session", action="store_true")
    auth.add_argument("--session-file", type=Path)
    login = route("capture-login", capture_command)
    login.add_argument("platform", choices=("taobao", "xiaohongshu"))
    login.add_argument("--save-session", action="store_true")
    login.add_argument("--session-file", type=Path)
    login.add_argument("--open", help="Open a share link from the selected platform in the login window")
    scan = route("pose-scan", pose_command)
    scan.add_argument("directory", type=Path)
    scan.add_argument("--batch-size", type=int, default=10)
    route("pose-upsert", pose_command).add_argument("file", type=Path)
    route("pose-stats", pose_command)
    poses = route("match-poses", pose_command)
    poses.add_argument("--bg", default="")
    poses.add_argument("--max-framing", default="")
    poses.add_argument("--anchors", default="")
    poses.add_argument("--lighting", default="")
    poses.add_argument("--count", type=int, default=3)
    poses.add_argument("--seed", type=int)
    return parser


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    args = create_parser().parse_args()
    args.workspace = args.workspace.expanduser().resolve()
    os.environ["XHS_MUSE_STUDIO_WORKSPACE"] = str(args.workspace)
    try:
        result = args.handler(args)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error) as error:
        result = {"ok": False, "reason": str(error)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
