"""Import local reference images and user-selected marketplace/note manifests."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from workspace import IMAGE_EXTS, REFS, WORKSPACE, read_json, write_json, within

TAOBAO_SITES = ("taobao.com", "tmall.com", "tmall.hk", "1688.com")
XHS_SITES = ("xiaohongshu.com",)
MEDIA_SITES = {
    "taobao": ("alicdn.com", "tbcdn.cn", "taobaocdn.com"),
    "xiaohongshu": ("xhscdn.com", "xhsimg.com"),
}
MAX_IMAGE = 20 * 1024 * 1024
CATEGORIES = {
    "套装": ("套装", "两件套", "三件套"),
    "连衣裙": ("连衣裙", "长裙", "礼服", "裙装", "dress"),
    "上衣": ("上衣", "衬衫", "毛衣", "外套", "吊带", "tank", "blouse", "jacket"),
    "下衣": ("下衣", "半身裙", "裤", "skirt", "pants"),
    "鞋子": ("鞋", "靴", "sneaker"),
    "饰品": ("首饰", "项链", "耳环", "包包", "accessory"),
    "其他": (),
}
BACKGROUND_CATEGORIES = {"室内": "cafe_indoor", "自然": "park_nature", "街拍": "street_city", "校园": "campus"}


def match_host(host, domains):
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def clean_https(value, domains):
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if (parsed.scheme != "https" or parsed.username or parsed.password
            or parsed.port not in (None, 443) or not match_host(host, domains)):
        raise ValueError(f"链接不在支持的 HTTPS 域名内：{host}")
    return urlunsplit(("https", host, parsed.path or "/", "", ""))


class PublicImageRedirect(HTTPRedirectHandler):
    def __init__(self, domains):
        self.domains = domains

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, clean_https(newurl, self.domains))


def public_image(value, platform):
    domains = MEDIA_SITES[platform]
    opener = build_opener(PublicImageRedirect(domains))
    request = Request(clean_https(value, domains), headers={"User-Agent": "xhs-muse-studio-skill"})
    with opener.open(request, timeout=12) as response:
        if not response.headers.get_content_type().startswith("image/"):
            raise ValueError("资源未返回图片。")
        data = response.read(MAX_IMAGE + 1)
    if len(data) > MAX_IMAGE:
        raise ValueError("图片超过 20 MiB。")
    return data


def local_bytes(path):
    if path.stat().st_size > MAX_IMAGE:
        raise ValueError(f"图片超过 20 MiB：{path.name}")
    return path.read_bytes()


def decode(data):
    from PIL import Image, ImageOps

    try:
        with Image.open(BytesIO(data)) as loaded:
            if loaded.format not in {"JPEG", "PNG", "WEBP", "AVIF"} or loaded.width * loaded.height > 36_000_000:
                raise ValueError("仅支持不超过 3600 万像素的 JPEG、PNG、WebP 或 AVIF。")
            return ImageOps.exif_transpose(loaded).convert("RGB")
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("无法解码图片。") from error


def classify(title, requested=""):
    if requested in CATEGORIES:
        return requested
    text = f"{title} {requested}".lower()
    return next((name for name, aliases in CATEGORIES.items() if any(alias in text for alias in aliases)), "其他")


def prepare_wardrobe(data):
    from PIL import Image, ImageChops
    import numpy as np
    from pose_ingestor import blur_faces_in_bgr

    image = decode(data)
    # Keep hairstyle and garment together. Only trim nearly white borders.
    white = Image.new("RGB", image.size, (255, 255, 255))
    difference = ImageChops.difference(image, white).convert("L").point(lambda pixel: 255 if pixel > 30 else 0)
    box = difference.getbbox()
    if box and image.width * image.height > (box[2] - box[0]) * (box[3] - box[1]) * 1.15:
        margin = max(6, round(min(image.size) * 0.025))
        image = image.crop((
            max(0, box[0] - margin), max(0, box[1] - margin),
            min(image.width, box[2] + margin), min(image.height, box[3] + margin),
        ))
    bgr = np.asarray(image)[:, :, ::-1].copy()
    blurred, faces = blur_faces_in_bgr(bgr)
    return Image.fromarray(blurred[:, :, ::-1]), len(faces)


def identifier(value):
    return sha256(value.encode("utf-8")).hexdigest()[:18]


def save_image(image, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        image.save(path, "JPEG", quality=92)


def wardrobe_item(data, title, product_id, category, origin, section, index, provenance=None):
    digest = sha256(data).hexdigest()
    uid = f"{product_id}_{digest[:16]}"
    existing = next((item for item in index["items"] if item.get("uid") == uid), None)
    if existing:
        output = within(REFS / "wardrobe", existing["relative_path"])
        if not output.is_file():
            image, _ = prepare_wardrobe(data)
            save_image(image, output)
        return False
    image, count = prepare_wardrobe(data)
    relative = f"{category}/{identifier(uid)}.jpg"
    save_image(image, REFS / "wardrobe" / relative)
    row = {
        "uid": uid, "status": "imported", "category": category, "relative_path": relative,
        "width": image.width, "height": image.height, "section": section, "faces_blurred": count,
        "source_sha256": digest, "product": {"item_id": product_id, "title": title, "source_url": origin},
    }
    if provenance:
        row["import_source"] = provenance
    index["items"].append(row)
    return True


def import_assets(args, files=None, pack_root=None, pack_source=None):
    if files is None:
        source = args.directory.expanduser().resolve()
        if not source.exists():
            raise FileNotFoundError(f"找不到素材 {source}。")
        candidates = source.iterdir() if source.is_dir() else [source]
        files = sorted(path for path in candidates if path.is_file() and path.suffix.lower() in IMAGE_EXTS)
    if not files:
        raise ValueError("没有找到支持的图片。")
    errors = []
    if args.kind == "pose":
        from pose_ingestor import scan_pose_directory

        target = REFS / "pose_library" / "sources"
        found = False
        for file in files:
            try:
                data = local_bytes(file)
                sha = sha256(data).hexdigest()[:18]
                save_image(decode(data), target / f"{sha}.jpg")
                found = True
            except (OSError, ValueError) as error:
                errors.append({"file": file.name, "reason": str(error)})
        return {"ok": found, "errors": errors, **(scan_pose_directory(target) if found else {})}
    target = REFS / {"character": "characters", "wardrobe": "wardrobe", "background": "real_backgrounds"}[args.kind]
    index_path = target / "index.json"
    list_key = "locations" if args.kind == "background" else "items"
    index = read_json(index_path) if index_path.exists() else {list_key: []}
    imported = 0
    accepted = []
    light_ref = ""
    if args.lighting_reference:
        raw = local_bytes(args.lighting_reference)
        path = REFS / "styles" / f"light-{sha256(raw).hexdigest()[:18]}.jpg"
        save_image(decode(raw), path)
        light_ref = path.relative_to(WORKSPACE).as_posix()
    for file in files:
        try:
            data = local_bytes(file)
            title = (args.title or file.stem).strip()
            digest = sha256(data).hexdigest()
            asset_id = digest[:18]
            provenance = {**pack_source, "path": file.relative_to(pack_root).as_posix()} if pack_source else None
            category = args.category
            if not category and pack_root:
                categories = CATEGORIES if args.kind == "wardrobe" else {*BACKGROUND_CATEGORIES, *BACKGROUND_CATEGORIES.values()}
                category = next((part for part in reversed(file.relative_to(pack_root).parts[:-1]) if part in categories), "")
            if args.kind == "wardrobe":
                imported += wardrobe_item(data, title, asset_id, classify(title, category), "", "main", index, provenance)
                uid = f"{asset_id}_{digest[:16]}"
                row = next(item for item in reversed(index["items"]) if item.get("uid") == uid)
                accepted.append({"id": uid, "path": str(target / row["relative_path"])})
                continue
            existing = next((item for item in index[list_key] if item.get("id") == asset_id), None)
            if existing is None:
                row, relative = local_asset_row(args, title, asset_id, category, light_ref)
                save_image(decode(data), within(target, relative))
                if provenance:
                    row["import_source"] = provenance
                index[list_key].append(row)
                imported += 1
            else:
                relative = existing["views"][0]["path"] if args.kind == "background" else existing["path"]
                output = within(target, relative)
                if not output.is_file():
                    save_image(decode(data), output)
            accepted.append({"id": asset_id, "path": str(within(target, relative))})
        except (OSError, ValueError) as error:
            errors.append({"file": file.name, "reason": str(error)})
    if imported:
        write_json(index_path, index)
    return {"ok": bool(accepted), "imported": imported, "unchanged": len(accepted) - imported,
            "index": str(index_path), "assets": accepted, "errors": errors}


def local_asset_row(args, title, asset_id, category, light_ref):
    if args.kind == "background":
        category = BACKGROUND_CATEGORIES.get(category, category or "cafe_indoor")
        relative = f"{category}/{asset_id}.jpg"
        row = {"id": asset_id, "category": category, "location": title, "views": [{
            "path": relative, "source_type": args.source_type, "lighting": args.lighting,
            "framing": args.max_framing, "max_framing": args.max_framing,
            "anchors": [part.strip() for part in args.anchors.split(",") if part.strip()],
            "lighting_reference": light_ref, "usage_count": 0,
        }]}
        return row, relative
    label = re.sub(r'[^\w-]+', "-", title).strip("-")[:30] or "character"
    relative = f"{label}-{asset_id}.jpg"
    return {"id": asset_id, "title": title, "path": relative}, relative


def read_image_reference(image, manifest_dir, platform, allow_download):
    if image.get("path"):
        path = Path(image["path"])
        if path.is_absolute():
            raise ValueError("清单中的图片文件必须使用相对路径。")
        return local_bytes(within(manifest_dir, path))
    if allow_download and image.get("url"):
        return public_image(image["url"], platform)
    return None


def import_manifest(args):
    source = "taobao" if args.command == "taobao-import" else "xiaohongshu"
    path = args.manifest.resolve()
    data = read_json(path)
    if (
        not isinstance(data, dict) or data.get("schema_version") != 1
        or data.get("source") != source or not isinstance(data.get("items"), list)
    ):
        raise ValueError("清单来源、版本或 items 格式不正确。")
    imported = unchanged = saved = 0
    errors = []
    wardrobe_path = REFS / "wardrobe" / "index.json"
    wardrobe = read_json(wardrobe_path) if source == "taobao" and wardrobe_path.is_file() else {"items": []}
    for item in data["items"]:
        try:
            if not isinstance(item, dict):
                raise ValueError("清单记录必须是对象。")
            title = str(item.get("title") or "").strip()
            body = str(item.get("body") or "").strip()
            images = item.get("images") or []
            if not isinstance(images, list):
                raise ValueError("images 必须是数组。")
            if not title and (source == "taobao" or not (body or images)):
                raise ValueError("清单记录缺少可导入内容。")
            site = TAOBAO_SITES if source == "taobao" else XHS_SITES
            origin = clean_https(str(item.get("source_url") or ""), site)
            native_key = str(item.get("product_id") or item.get("note_id") or "")
            if source == "xiaohongshu":
                item_id = identifier(f"{source}:{origin}")
            elif re.fullmatch(r"[0-9]{1,30}", native_key):
                item_id = native_key
                if urlsplit(origin).path.endswith("/item.htm"):
                    origin = f"{origin}?id={native_key}"
            else:
                item_id = identifier(f"{source}:{origin}:{native_key or title}")
            records = []
            for entry in images:
                if not isinstance(entry, dict):
                    errors.append({"item_id": item_id, "reason": "图片条目必须是对象。"})
                    continue
                kind = entry.get("kind")
                record = {"kind": kind if item.get("content_type") == "product" and kind in ("main", "detail") else "note"}
                if source == "xiaohongshu" and entry.get("url"):
                    try:
                        record["url"] = clean_https(str(entry["url"]), MEDIA_SITES[source])
                    except (TypeError, ValueError) as error:
                        errors.append({"item_id": item_id, "reason": str(error)})
                try:
                    payload = read_image_reference(entry, path.parent, source, args.download)
                    if source == "taobao":
                        if payload is not None:
                            added = wardrobe_item(payload, title, item_id, classify(title, item.get("category", "")),
                                                  origin, str(entry.get("kind") or "main"), wardrobe)
                            saved += added
                            records.append({"saved": True, "added": added})
                    else:
                        if payload is not None:
                            digest = sha256(payload).hexdigest()[:18]
                            relative = f"images/{digest}.jpg"
                            output = WORKSPACE / "notes" / item_id / relative
                            existed = output.exists()
                            save_image(decode(payload), output)
                            record["path"] = relative
                            saved += not existed
                except (OSError, ValueError, TypeError, ImportError) as error:
                    errors.append({"item_id": item_id, "reason": str(error)})
                if source == "xiaohongshu" and (record.get("url") or record.get("path")):
                    records.append(record)
            if source == "taobao":
                added = any(record["added"] for record in records)
                if not records:
                    errors.append({"item_id": item_id, "reason": "没有可入库图片。请提供相对本地路径，或明确使用 --download。"})
                    continue
            else:
                out = WORKSPACE / "notes" / item_id / "note.json"
                previous = read_json(out) if out.is_file() else {}
                merged = {
                    entry.get("url") or entry.get("path"): entry for entry in previous.get("images", [])
                    if entry.get("url") or entry.get("path")
                }
                for record in records:
                    key = record.get("url") or record["path"]
                    merged[key] = {**merged.get(key, {}), **record}
                exported = {
                    "source": source, "source_url": origin, "title": title or previous.get("title", ""),
                    "body": body or previous.get("body", ""),
                    "hashtags": item.get("hashtags") or previous.get("hashtags", []),
                    "author": str(item.get("author") or previous.get("author") or ""), "images": list(merged.values()),
                }
                if item.get("content_type") == "product" or previous.get("content_type") == "product":
                    exported["content_type"] = "product"
                added = not out.exists()
                if added or previous != exported:
                    write_json(out, exported)
            imported += added
            unchanged += not added
        except (OSError, ValueError, TypeError) as error:
            errors.append({"reason": str(error)})
    if source == "taobao" and saved:
        write_json(wardrobe_path, wardrobe)
    return {"ok": not errors or bool(imported or unchanged), "imported": imported,
            "unchanged": unchanged, "images_saved": saved, "errors": errors}
