"""Asset selection engine for xhs-muse-studio:
- Supports specifying OR randomly picking outfits from assets/refs/wardrobe/ (Taobao Wardrobe Kit index.json + loose files)
  including complete outfits (套装/连衣裙/全套礼服) AND mix-and-match combos (上衣 + 下衣 [+ 鞋子]).
- Supports specifying OR randomly picking real backgrounds from assets/refs/real_backgrounds/index.json (260+ locations / 296+ views)
  with Chinese/English alias filters and usage-balanced rotation.
- Provides all-in-one plan_shoot() resolving Ref 1 (character) + Ref 2.. (outfit) + Ref N (background) + Ref N+1 (3 poses per bg).
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pose_ingestor import _infer_allowed_anchors, match_poses_for_background
from workspace import WORKSPACE

ROOT_DIR = WORKSPACE
REFS_DIR = ROOT_DIR / "assets" / "refs"
WARDROBE_DIR = REFS_DIR / "wardrobe"
WARDROBE_INDEX = WARDROBE_DIR / "index.json"
WARDROBE_USAGE_PATH = WARDROBE_DIR / "usage_stats.json"
PROPS_SCENES_DIR = REFS_DIR / "props_scenes"
BG_DIR = REFS_DIR / "real_backgrounds"
BG_INDEX = BG_DIR / "index.json"
CHARS_DIR = REFS_DIR / "characters"
DB_PATH = ROOT_DIR / "data" / "experiments.db"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

RANDOM_TOKENS = {"", "random", "rand", "随机", "任意", "盲盒", "auto"}

ONE_PIECE_TITLE_HINTS = (
    "连衣裙",
    "长裙",
    "礼服",
    "套装",
    "两件套",
    "三件套",
    "制服",
    "睡衣裙",
    "战袍",
    "吊带裙",
    "抹胸裙",
    "背心裙",
    "包臀裙套装",
)

BG_CATEGORY_ALIASES = {
    "室内": "cafe_indoor",
    "咖啡": "cafe_indoor",
    "咖啡馆": "cafe_indoor",
    "探店": "cafe_indoor",
    "居家": "cafe_indoor",
    "餐厅": "cafe_indoor",
    "indoor": "cafe_indoor",
    "cafe": "cafe_indoor",
    "cafe_indoor": "cafe_indoor",
    "公园": "park_nature",
    "自然": "park_nature",
    "户外": "park_nature",
    "风景": "park_nature",
    "海边": "park_nature",
    "雪景": "park_nature",
    "园林": "park_nature",
    "park": "park_nature",
    "nature": "park_nature",
    "park_nature": "park_nature",
    "街拍": "street_city",
    "街道": "street_city",
    "城市": "street_city",
    "商业街": "street_city",
    "street": "street_city",
    "city": "street_city",
    "street_city": "street_city",
    "校园": "campus",
    "学校": "campus",
    "操场": "campus",
    "campus": "campus",
}

BG_LIGHTING_ALIASES = {
    "阳光": "sunlight",
    "晴天": "sunlight",
    "晴日": "sunlight",
    "正午": "sunlight",
    "sun": "sunlight",
    "sunlight": "sunlight",
    "日落": "sunset",
    "夕阳": "sunset",
    "黄昏": "sunset",
    "暮色": "sunset",
    "sunset": "sunset",
    "逆光": "backlight",
    "窗边光": "backlight",
    "backlight": "backlight",
    "阴天": "overcast",
    "漫射": "overcast",
    "多云": "overcast",
    "柔光": "overcast",
    "overcast": "overcast",
    "夜景": "night",
    "夜晚": "night",
    "暖灯": "night",
    "室内灯": "night",
    "night": "night",
}

BG_FRAMING_ALIASES = {
    "全身": "full",
    "远景": "full",
    "full": "full",
    "半身": "half",
    "中景": "half",
    "近景": "half",
    "half": "half",
    "坐姿": "seat",
    "坐": "seat",
    "座位": "seat",
    "seat": "seat",
}

WARDROBE_CAT_ALIASES = {
    "top": "上衣",
    "tops": "上衣",
    "上装": "上衣",
    "上衣": "上衣",
    "bottom": "下衣",
    "bottoms": "下衣",
    "下装": "下衣",
    "裤": "下衣",
    "半裙": "下衣",
    "下衣": "下衣",
    "dress": "连衣裙",
    "连衣裙": "连衣裙",
    "裙子": "连衣裙",
    "礼服": "连衣裙",
    "set": "套装",
    "suit": "套装",
    "套装": "套装",
    "shoes": "鞋子",
    "shoe": "鞋子",
    "鞋": "鞋子",
    "高跟鞋": "鞋子",
    "鞋子": "鞋子",
    "accessory": "饰品",
    "配饰": "饰品",
    "饰品": "饰品",
    "other": "其他",
    "其他": "其他",
}


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _is_random(val: str | None) -> bool:
    return (val or "").strip().lower() in RANDOM_TOKENS


def _norm_rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT_DIR.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _load_db_ref_usage() -> dict[str, int]:
    """Count distinct non-rejected experiments referencing each asset path."""
    usage: dict[str, int] = defaultdict(int)
    if not DB_PATH.exists():
        return usage
    try:
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT exp_id, image_stage_json FROM experiments WHERE status != 'rejected'"
        ).fetchall()
        conn.close()
        for r in rows:
            stage = json.loads(r["image_stage_json"] or "{}")
            unique_refs = {str(ref).replace("\\", "/") for ref in (stage.get("ref_images") or []) if ref}
            for norm in unique_refs:
                usage[norm] += 1
    except Exception:
        pass
    return usage


def _load_db_wardrobe_two_level_usage(catalog: dict[str, Any]) -> tuple[dict[str, int], dict[str, int]]:
    """Compute distinct-experiment usage counts at BOTH product level (item_id) and image level (ref_path)."""
    ref_to_prod: dict[str, str] = {}
    for p in catalog.get("products") or []:
        for img in p.get("all_images") or []:
            ref_to_prod[img["_ref_path"]] = p["item_id"]

    prod_usage: dict[str, int] = defaultdict(int)
    img_usage: dict[str, int] = defaultdict(int)
    if not DB_PATH.exists():
        return prod_usage, img_usage
    try:
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT exp_id, image_stage_json FROM experiments WHERE status != 'rejected'"
        ).fetchall()
        conn.close()
        for r in rows:
            stage = json.loads(r["image_stage_json"] or "{}")
            refs = {str(ref).replace("\\", "/") for ref in (stage.get("ref_images") or []) if ref}
            seen_prods: set[str] = set()
            for norm in refs:
                if norm in ref_to_prod:
                    img_usage[norm] += 1
                    seen_prods.add(ref_to_prod[norm])
            for pid in seen_prods:
                prod_usage[pid] += 1
    except Exception:
        pass
    return prod_usage, img_usage


def load_wardrobe_usage_stats() -> dict[str, Any]:
    if WARDROBE_USAGE_PATH.exists():
        try:
            data = _read_json(WARDROBE_USAGE_PATH)
            if isinstance(data, dict):
                data.setdefault("version", 1)
                data.setdefault("products", {})
                data.setdefault("images", {})
                return data
        except Exception:
            pass
    return {"version": 1, "updated_at": "", "products": {}, "images": {}}


def save_wardrobe_usage_stats(stats: dict[str, Any]) -> Path:
    WARDROBE_USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    stats["version"] = 1
    stats["updated_at"] = _now_iso()
    stats.setdefault("products", {})
    stats.setdefault("images", {})
    WARDROBE_USAGE_PATH.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return WARDROBE_USAGE_PATH




def _get_effective_wardrobe_counts(catalog: dict[str, Any]) -> tuple[dict[str, int], dict[str, int], dict[str, Any]]:
    """Return (product_counts[item_id], image_counts[uid_or_ref], raw_stats) reconciling usage_stats.json with SQLite."""
    stored = load_wardrobe_usage_stats()
    db_prod, db_img = _load_db_wardrobe_two_level_usage(catalog)
    stored_prods = stored.get("products") or {}
    stored_imgs = stored.get("images") or {}

    # Also build ref_path lookup for stored images in case keyed by uid
    stored_by_ref: dict[str, int] = {}
    for uid_k, rec in stored_imgs.items():
        if isinstance(rec, dict):
            c = int(rec.get("usage_count") or 0)
            rp = str(rec.get("ref_path") or "").replace("\\", "/")
            if rp:
                stored_by_ref[rp] = max(stored_by_ref.get(rp, 0), c)

    prod_counts: dict[str, int] = {}
    img_counts: dict[str, int] = {}
    for p in catalog.get("products") or []:
        pid = p["item_id"]
        sp_c = int((stored_prods.get(pid) or {}).get("usage_count") or 0)
        prod_counts[pid] = max(sp_c, db_prod.get(pid, 0))
        for img in p.get("all_images") or []:
            uid = str(img.get("uid") or img["_ref_path"])
            rp = img["_ref_path"]
            si_c = int((stored_imgs.get(uid) or {}).get("usage_count") or 0)
            eff_i = max(si_c, stored_by_ref.get(rp, 0), db_img.get(rp, 0))
            img_counts[uid] = eff_i
            img_counts[rp] = eff_i
    return prod_counts, img_counts, stored


def record_wardrobe_usage(
    pieces: list[dict[str, Any]],
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Increment Level-1 product_usage_count (+1 per distinct item_id) and Level-2 image_usage_count (+1 per chosen image)."""
    cat = catalog or load_wardrobe_catalog()
    prod_counts, img_counts, stats = _get_effective_wardrobe_counts(cat)
    now = _now_iso()

    seen_prods: set[str] = set()
    updated_prods: dict[str, int] = {}
    updated_imgs: dict[str, int] = {}

    for pc in pieces:
        pid = str(pc.get("item_id") or "")
        title = str(pc.get("title") or "")
        if pid and pid not in seen_prods:
            seen_prods.add(pid)
            new_pc = prod_counts.get(pid, 0) + 1
            stats.setdefault("products", {})[pid] = {
                "usage_count": new_pc,
                "last_used_at": now,
                "title": title,
            }
            updated_prods[pid] = new_pc

        chosen_entries = pc.get("_chosen_image_entries") or [
            {"uid": pc.get("uid") or pc.get("ref_path"), "ref_path": pc.get("ref_path")}
        ]
        for ent in chosen_entries:
            uid = str(ent.get("uid") or ent.get("ref_path") or "")
            rp = str(ent.get("ref_path") or "")
            if not uid:
                continue
            cur_ic = max(img_counts.get(uid, 0), img_counts.get(rp, 0))
            new_ic = cur_ic + 1
            stats.setdefault("images", {})[uid] = {
                "item_id": pid,
                "ref_path": rp,
                "usage_count": new_ic,
                "last_used_at": now,
            }
            img_counts[uid] = new_ic
            if rp:
                img_counts[rp] = new_ic
            updated_imgs[uid] = new_ic

    save_wardrobe_usage_stats(stats)
    return {
        "ok": True,
        "updated_products": updated_prods,
        "updated_images": updated_imgs,
        "usage_stats_path": str(WARDROBE_USAGE_PATH),
    }




def get_wardrobe_usage_report(item_id: str = "") -> dict[str, Any]:
    cat = load_wardrobe_catalog()
    prod_counts, img_counts, _ = _get_effective_wardrobe_counts(cat)
    rows = []
    for p in cat["products"]:
        pid = p["item_id"]
        if item_id and pid != item_id:
            continue
        imgs = []
        for im in p["all_images"]:
            uid = str(im.get("uid") or im["_ref_path"])
            imgs.append(
                {
                    "uid": uid,
                    "category": im.get("category") or p["primary_category"],
                    "ref_path": im["_ref_path"],
                    "image_usage_count": img_counts.get(uid, 0),
                }
            )
        imgs.sort(key=lambda x: (x["image_usage_count"], x["uid"]))
        rows.append(
            {
                "item_id": pid,
                "title": p["title"],
                "primary_category": p["primary_category"],
                "roles": p["roles"],
                "product_usage_count": prod_counts.get(pid, 0),
                "image_count": len(imgs),
                "min_image_usage": min((x["image_usage_count"] for x in imgs), default=0),
                "max_image_usage": max((x["image_usage_count"] for x in imgs), default=0),
                "images": imgs,
            }
        )
    rows.sort(key=lambda r: (r["product_usage_count"], r["min_image_usage"], r["item_id"]))
    return {
        "ok": True,
        "usage_stats_path": str(WARDROBE_USAGE_PATH),
        "total_products": len(rows),
        "products": rows,
    }


def _pick_lowest_usage_product(
    rng: random.Random,
    products: list[dict[str, Any]],
    prod_counts: dict[str, int],
    img_counts: dict[str, int],
) -> dict[str, Any]:
    """Level-1 rotation: strictly select from products with the lowest product_usage_count first;
    tie-break randomly among products in that lowest tier (favoring ones with unused images)."""
    min_pu = min(prod_counts.get(p["item_id"], 0) for p in products)
    tier = [p for p in products if prod_counts.get(p["item_id"], 0) == min_pu]
    # Soft preference if some products in same product_usage tier still have 0-use images
    min_iu = min(
        min((img_counts.get(str(im.get("uid") or im["_ref_path"]), 0) for im in p["orig_images"]), default=0)
        for p in tier
    )
    best_tier = [
        p
        for p in tier
        if min((img_counts.get(str(im.get("uid") or im["_ref_path"]), 0) for im in p["orig_images"]), default=0) == min_iu
    ] or tier
    return rng.choice(best_tier)


def _select_lowest_usage_images(
    rng: random.Random,
    imgs: list[dict[str, Any]],
    max_refs: int,
    img_counts: dict[str, int],
) -> list[dict[str, Any]]:
    """Level-2 rotation: within the chosen product, strictly prefer images with the lowest image_usage_count,
    rotating through clean main angles before repeating any image."""
    remaining = list(imgs)
    picked: list[dict[str, Any]] = []
    for _ in range(max(1, max_refs)):
        if not remaining:
            break
        min_u = min(img_counts.get(str(im.get("uid") or im["_ref_path"]), 0) for im in remaining)
        low_tier = [im for im in remaining if img_counts.get(str(im.get("uid") or im["_ref_path"]), 0) == min_u]
        low_tier.sort(key=_score_garment_image)
        # Keep top quality band within this min_u tier (same is_main / adequate_res / good_ratio)
        best_q = _score_garment_image(low_tier[0])[:3]
        q_band = [im for im in low_tier if _score_garment_image(im)[:3] == best_q] or low_tier
        chosen = rng.choice(q_band)
        picked.append(chosen)
        remaining = [im for im in remaining if im["_ref_path"] != chosen["_ref_path"]]
    return picked


def _weighted_choice(rng: random.Random, items: list[Any], usage_fn: Any) -> Any:
    weights = [1.0 / (1.0 + max(0, int(usage_fn(it))) * 2.0) for it in items]
    return rng.choices(items, weights=weights, k=1)[0]


def _resolve_wardrobe_file(item: dict[str, Any], remote_files: dict[str, Any]) -> tuple[Path, str] | None:
    rel = str(item.get("relative_path") or "").replace("\\", "/").lstrip("/")
    if rel:
        p = WARDROBE_DIR / rel
        ref_posix = f"assets/refs/wardrobe/{rel}"
        if p.exists():
            return p, _norm_rel(p)
        if ref_posix in remote_files:
            return p, ref_posix
    fp = str(item.get("file_path") or "")
    if fp:
        p2 = Path(fp)
        if p2.exists():
            return p2, _norm_rel(p2)
    return None


def _score_garment_image(it: dict[str, Any]) -> tuple[Any, ...]:
    w = int(it.get("width") or 0)
    h = int(it.get("height") or 0)
    area = w * h
    ratio = (w / float(h)) if h > 0 else 1.0
    good_ratio = 1 if (0.35 <= ratio <= 1.25) else 0
    is_main = 1 if (it.get("section") or "main") == "main" else 0
    # Prefer main_01 / main_02 hero product angles when resolution is adequate
    fname = str(it.get("relative_path") or "")
    m = re.search(r"_main_(?:[^_]*_)?(\d{2})_", fname)
    order_idx = int(m.group(1)) if m else 99
    adequate_res = 1 if max(w, h) >= 650 else 0
    return (-is_main, -adequate_res, -good_ratio, order_idx, -area, str(it.get("uid") or ""))


def _infer_pose_style_from_wardrobe(title: str, hints: dict[str, Any]) -> str:
    styles = " ".join(hints.get("style") or [])
    fabrics = " ".join(hints.get("fabric") or [])
    text = f"{title} {styles} {fabrics}"
    if any(k in text for k in ("学院", "百褶", "西装", "jk", "JK", "领结")):
        return "preppy_academy"
    if any(k in text for k in ("法式", "千金", "名媛", "礼服", "高级感", "赫本", "蕾丝", "高跟鞋")):
        return "chic_old_money"
    if any(k in text for k in ("街头", "甜酷", "辣妹", "皮裙", "工装", "夜店", "挂脖")):
        return "sweet_cool_street"
    if any(k in text for k in ("纯欲", "居家", "针织", "露肩", "修身", "温柔", "吊带")):
        return "pure_cozy_indoor"
    return "korean_casual"


def load_wardrobe_catalog() -> dict[str, Any]:
    """Load deduplicated wardrobe items & product-level groups from index.json + local/remote unindexed files."""
    seen_uids: set[str] = set()
    indexed_refs: set[str] = set()
    valid_items: list[dict[str, Any]] = []
    remote_files: dict[str, Any] = {}

    if WARDROBE_INDEX.exists():
        raw = _read_json(WARDROBE_INDEX)
        for it in raw.get("items") or []:
            uid = str(it.get("uid") or "")
            if uid and uid in seen_uids:
                continue
            resolved = _resolve_wardrobe_file(it, remote_files)
            if not resolved:
                continue
            fpath, ref_posix = resolved
            if uid:
                seen_uids.add(uid)
            indexed_refs.add(ref_posix)
            entry = dict(it)
            entry["_abs_path"] = fpath
            entry["_ref_path"] = ref_posix
            valid_items.append(entry)

    # Also auto-discover any loose local image files in wardrobe/<cat>/ or props_scenes/
    for scan_dir, default_cat in ((WARDROBE_DIR, "其他"), (PROPS_SCENES_DIR, "套装")):
        if not scan_dir.exists():
            continue
        for p in sorted(scan_dir.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in IMAGE_EXTS:
                continue
            if any(part.startswith("_") for part in p.relative_to(scan_dir).parts):
                continue
            ref_posix = _norm_rel(p)
            if ref_posix in indexed_refs:
                continue
            indexed_refs.add(ref_posix)
            rel_parts = p.relative_to(scan_dir).parts
            cat = rel_parts[0] if (scan_dir == WARDROBE_DIR and len(rel_parts) >= 2) else default_cat
            uid = f"local_{p.stem}"
            valid_items.append(
                {
                    "uid": uid,
                    "status": "local_loose",
                    "category": cat,
                    "split_from_set": "",
                    "relative_path": p.relative_to(scan_dir).as_posix(),
                    "width": 1000,
                    "height": 1000,
                    "section": "main",
                    "faces_blurred": 0,
                    "product": {"item_id": uid, "title": p.stem, "attributes": {}},
                    "keyword_analysis": {"grouped_hints": {}},
                    "_abs_path": p,
                    "_ref_path": ref_posix,
                }
            )

    by_prod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in valid_items:
        pid = str((it.get("product") or {}).get("item_id") or it.get("uid") or it["_ref_path"])
        by_prod[pid].append(it)

    products: list[dict[str, Any]] = []
    for pid, grp in by_prod.items():
        orig = [x for x in grp if not x.get("split_from_set")]
        splits = [x for x in grp if x.get("split_from_set")]
        primary_src = orig or grp
        primary_cat = str(primary_src[0].get("category") or "其他")
        prod_meta = primary_src[0].get("product") or {}
        title = str(prod_meta.get("title") or Path(primary_src[0]["_ref_path"]).stem)
        hints = (primary_src[0].get("keyword_analysis") or {}).get("grouped_hints") or {}

        # Merge best commerce metadata across all images of this product
        best_commerce: dict[str, Any] | None = None
        for x in grp:
            xc = (x.get("product") or {}).get("commerce")
            if isinstance(xc, dict) and xc:
                if best_commerce is None:
                    best_commerce = dict(xc)
                elif bool(xc.get("in_my_showcase")) and not bool(best_commerce.get("in_my_showcase")):
                    best_commerce = dict(xc)
                elif xc.get("xhs_goods_id") and not best_commerce.get("xhs_goods_id"):
                    best_commerce = dict(xc)

        raw_plat = str(prod_meta.get("platform") or "").strip().lower()
        if not raw_plat and best_commerce:
            raw_plat = str(best_commerce.get("source_platform") or "").strip().lower()
        platform = "xhs_market" if (raw_plat in {"xhs_market", "xhs", "xiaohongshu"} or str(primary_src[0].get("uid") or "").startswith("xhs_")) else (raw_plat or "taobao")
        xhs_goods_id = str((best_commerce or {}).get("xhs_goods_id") or (pid if platform == "xhs_market" else "")).strip()
        is_xhs_bound = bool(platform == "xhs_market" or xhs_goods_id)
        is_showcase_eligible = bool(
            best_commerce
            and best_commerce.get("in_my_showcase")
            and (xhs_goods_id or best_commerce.get("showcase_search_keyword") or title)
        )

        # Determine usable garment roles
        roles: set[str] = set()
        if primary_cat in {"套装", "连衣裙", "其他"}:
            roles.add("complete")
        elif primary_cat == "下衣" and any(k in title for k in ("连衣裙", "长裙", "礼服", "一字肩")):
            # Full-length dress misclassified into 下衣 by keyword rule (e.g. 长裙/礼服)
            roles.add("complete")
        if primary_cat == "上衣" or any(x.get("category") == "上衣" for x in splits):
            roles.add("top")
        if primary_cat == "下衣" or any(x.get("category") == "下衣" for x in splits):
            if any(x.get("category") == "下衣" for x in splits) or "complete" not in roles:
                roles.add("bottom")
        if primary_cat == "鞋子":
            roles.add("shoes")
        if primary_cat == "饰品":
            roles.add("accessory")

        images_by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for x in grp:
            images_by_cat[str(x.get("category") or primary_cat)].append(x)
        for cat_k in images_by_cat:
            images_by_cat[cat_k].sort(key=_score_garment_image)

        orig_sorted = sorted(primary_src, key=_score_garment_image)
        kw_flat = []
        for vals in hints.values():
            if isinstance(vals, list):
                kw_flat.extend(str(v) for v in vals)
        attrs_str = " ".join(f"{k}:{v}" for k, v in (prod_meta.get("attributes") or {}).items())
        search_text = " ".join(
            [
                pid,
                xhs_goods_id,
                platform,
                str(prod_meta.get("shop_name") or ""),
                title,
                primary_cat,
                " ".join(sorted(images_by_cat.keys())),
                " ".join(kw_flat),
                attrs_str,
                " ".join(x["_ref_path"] for x in grp),
                " ".join(str(x.get("uid") or "") for x in grp),
            ]
        ).lower()

        products.append(
            {
                "item_id": pid,
                "platform": platform,
                "title": title,
                "primary_category": primary_cat,
                "all_categories": sorted(images_by_cat.keys()),
                "roles": sorted(roles),
                "hints": hints,
                "inferred_pose_style": _infer_pose_style_from_wardrobe(title, hints),
                "price": str(prod_meta.get("price") or (best_commerce or {}).get("price") or ""),
                "shop_name": str(prod_meta.get("shop_name") or (best_commerce or {}).get("shop_name") or ""),
                "commerce": best_commerce,
                "xhs_goods_id": xhs_goods_id,
                "is_xhs_bound": is_xhs_bound,
                "is_showcase_eligible": is_showcase_eligible,
                "orig_images": orig_sorted,
                "images_by_cat": dict(images_by_cat),
                "all_images": sorted(grp, key=_score_garment_image),
                "search_text": search_text,
            }
        )

    return {"products": products, "items": valid_items}


def list_wardrobe_summary(
    category: str = "",
    style: str = "",
    keyword: str = "",
    exclude: str = "",
    platform: str = "",
    showcase_only: bool = False,
) -> dict[str, Any]:
    cat_norm = WARDROBE_CAT_ALIASES.get(category.strip().lower(), category.strip()) if category else ""
    cat = load_wardrobe_catalog()
    prod_counts, img_counts, _ = _get_effective_wardrobe_counts(cat)
    prods = _filter_wardrobe_products(
        cat["products"],
        category=cat_norm,
        style=style,
        keyword=keyword,
        exclude=exclude,
        platform=platform,
        showcase_only=showcase_only,
    )
    out = []
    for p in prods:
        pid = p["item_id"]
        comm = p.get("commerce") or {}
        orig_img_usages = [img_counts.get(str(im.get("uid") or im["_ref_path"]), 0) for im in p["orig_images"]]
        best_next = min(
            p["orig_images"],
            key=lambda im: (img_counts.get(str(im.get("uid") or im["_ref_path"]), 0), _score_garment_image(im)),
        )
        out.append(
            {
                "item_id": pid,
                "platform": p.get("platform", "taobao"),
                "title": p["title"],
                "shop_name": p.get("shop_name", ""),
                "price": p.get("price", ""),
                "xhs_goods_id": p.get("xhs_goods_id", ""),
                "commission_rate": str(comm.get("commission_rate") or ""),
                "in_my_showcase": bool(comm.get("in_my_showcase")),
                "is_showcase_eligible": bool(p.get("is_showcase_eligible")),
                "primary_category": p["primary_category"],
                "all_categories": p["all_categories"],
                "roles": p["roles"],
                "style_tags": (p["hints"].get("style") or []),
                "color_tags": (p["hints"].get("color") or []),
                "season_tags": (p["hints"].get("season") or []),
                "inferred_pose_style": p["inferred_pose_style"],
                "product_usage_count": prod_counts.get(pid, 0),
                "min_image_usage": min(orig_img_usages, default=0),
                "max_image_usage": max(orig_img_usages, default=0),
                "image_count": len(p["all_images"]),
                "next_low_usage_ref": best_next["_ref_path"],
                "hero_ref": p["orig_images"][0]["_ref_path"],
            }
        )
    out.sort(key=lambda x: (x["product_usage_count"], x["min_image_usage"], x["item_id"]))
    all_prods = cat["products"]
    return {
        "ok": True,
        "total_products": len(out),
        "total_unique_images": len(cat["items"]),
        "xhs_market_products": sum(1 for p in all_prods if p.get("is_xhs_bound")),
        "showcase_ready_products": sum(1 for p in all_prods if p.get("is_showcase_eligible")),
        "products": out,
    }


PLATFORM_ALIASES = {
    "xhs": "xhs_market",
    "xhs_market": "xhs_market",
    "xiaohongshu": "xhs_market",
    "小红书": "xhs_market",
    "小红书集市": "xhs_market",
    "集市": "xhs_market",
    "taobao": "taobao",
    "tb": "taobao",
    "淘宝": "taobao",
    "all": "",
    "全部": "",
}


def _filter_wardrobe_products(
    products: list[dict[str, Any]],
    category: str = "",
    style: str = "",
    season: str = "",
    color: str = "",
    keyword: str = "",
    exclude: str = "",
    role: str = "",
    platform: str = "",
    showcase_only: bool = False,
) -> list[dict[str, Any]]:
    cat_norm = WARDROBE_CAT_ALIASES.get(category.strip().lower(), category.strip()) if category else ""
    plat_norm = PLATFORM_ALIASES.get(platform.strip().lower(), platform.strip().lower()) if platform else ""
    ex_terms = [t.strip().lower() for t in exclude.split(",") if t.strip()]
    res = []
    for p in products:
        if showcase_only and not p.get("is_showcase_eligible"):
            continue
        if plat_norm:
            if plat_norm == "xhs_market":
                if not p.get("is_xhs_bound"):
                    continue
            elif plat_norm == "taobao":
                if p.get("platform") not in {"taobao", "tmall", "1688"}:
                    continue
            elif p.get("platform") != plat_norm:
                continue
        if role and role not in p["roles"]:
            continue
        if cat_norm and cat_norm not in p["all_categories"] and p["primary_category"] != cat_norm:
            continue
        if style and style.lower() not in p["search_text"]:
            continue
        if season and season.lower() not in p["search_text"]:
            continue
        if color and color.lower() not in p["search_text"]:
            continue
        if keyword:
            terms = [t.strip().lower() for t in re.split(r"[\s,，+]+", keyword) if t.strip()]
            if not all(t in p["search_text"] for t in terms):
                continue
        if ex_terms and any(t in p["search_text"] for t in ex_terms):
            continue
        res.append(p)
    return res


def _fuzzy_match_score(query: str, title: str, search_text: str) -> int:
    """Score fuzzy Chinese/English queries, supporting both space-separated terms and unspaced Chinese compounds like '酒红抹胸'."""
    q = query.strip().lower()
    if not q:
        return 0
    title_low = title.lower()
    terms = [t.strip() for t in re.split(r"[\s,，+]+", q) if t.strip()]

    # Tier 1: All explicit terms match verbatim
    if all(t in search_text for t in terms):
        score = 0
        for t in terms:
            score += 20 if t in title_low else 10
        return score

    # Tier 2: Unspaced Chinese compound query fallback (e.g. '酒红抹胸' -> bigrams '酒红', '抹胸')
    cjk_chars = [ch for ch in q if "\u4e00" <= ch <= "\u9fff"]
    if len(cjk_chars) >= 3:
        char_hits = sum(1 for ch in set(cjk_chars) if ch in search_text)
        coverage = char_hits / float(len(set(cjk_chars)))
        bigrams = [q[i : i + 2] for i in range(len(q) - 1) if all("\u4e00" <= c <= "\u9fff" for c in q[i : i + 2])]
        bg_title_hits = sum(1 for bg in bigrams if bg in title_low)
        bg_text_hits = sum(1 for bg in bigrams if bg in search_text)
        if coverage >= 0.75 and bg_text_hits >= max(1, len(bigrams) // 2):
            return bg_title_hits * 12 + bg_text_hits * 6 + char_hits
    return 0


def _match_specific_wardrobe(
    query: str,
    catalog: dict[str, Any],
    preferred_cat: str = "",
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Match an explicit path, uid, item_id, or fuzzy Chinese/English keyword against wardrobe."""
    q = query.strip()
    norm_q = q.replace("\\", "/")

    # 1. Exact file path on disk (even outside wardrobe/)
    direct_candidates = [Path(q), ROOT_DIR / norm_q, WARDROBE_DIR / norm_q]
    for cand in direct_candidates:
        if cand.exists() and cand.is_file() and cand.suffix.lower() in IMAGE_EXTS:
            ref_p = _norm_rel(cand)
            for p in catalog["products"]:
                for img in p["all_images"]:
                    if img["_abs_path"].resolve() == cand.resolve():
                        return p, [img]
            # External/unindexed custom outfit photo
            fake_img = {
                "uid": f"custom_{cand.stem}",
                "category": preferred_cat or "自定义穿搭",
                "faces_blurred": 0,
                "_abs_path": cand,
                "_ref_path": ref_p,
            }
            fake_prod = {
                "item_id": fake_img["uid"],
                "title": cand.stem,
                "primary_category": preferred_cat or "自定义穿搭",
                "all_categories": [preferred_cat or "自定义穿搭"],
                "roles": ["complete"],
                "hints": {},
                "inferred_pose_style": "korean_casual",
                "orig_images": [fake_img],
                "images_by_cat": {preferred_cat or "自定义穿搭": [fake_img]},
                "all_images": [fake_img],
            }
            return fake_prod, [fake_img]

    # 2. Exact UID or item_id match
    low_q = norm_q.lower()
    for p in catalog["products"]:
        if p["item_id"].lower() == low_q:
            imgs = p["images_by_cat"].get(preferred_cat) if preferred_cat else None
            return p, imgs or p["orig_images"]
        for img in p["all_images"]:
            if str(img.get("uid") or "").lower() == low_q or img["_ref_path"].lower().endswith(low_q):
                return p, [img]

    # 3. Fuzzy keyword scoring (supports space/comma separated AND unspaced Chinese compounds like "酒红抹胸")
    scored: list[tuple[int, dict[str, Any]]] = []
    for p in catalog["products"]:
        if preferred_cat and preferred_cat not in p["all_categories"] and p["primary_category"] != preferred_cat:
            continue
        sc = _fuzzy_match_score(q, p["title"], p["search_text"])
        if sc > 0:
            scored.append((sc, p))

    if scored:
        scored.sort(key=lambda pair: (-pair[0], pair[1]["item_id"]))
        best_p = scored[0][1]
        imgs = best_p["images_by_cat"].get(preferred_cat) if preferred_cat else None
        return best_p, imgs or best_p["orig_images"]

    return None, []


def _format_piece(
    role: str,
    prod: dict[str, Any],
    imgs: list[dict[str, Any]],
    max_refs: int,
    prod_counts: dict[str, int],
    img_counts: dict[str, int],
    rng: random.Random,
    preserve_exact_order: bool = False,
) -> dict[str, Any]:
    chosen = imgs[: max(1, max_refs)] if preserve_exact_order else _select_lowest_usage_images(rng, imgs, max_refs, img_counts)
    primary = chosen[0]
    p_uid = str(primary.get("uid") or primary["_ref_path"])
    chosen_refs = {x["_ref_path"] for x in chosen}
    alts = [x["_ref_path"] for x in imgs if x["_ref_path"] not in chosen_refs][:2]
    return {
        "role": role,
        "item_id": prod["item_id"],
        "platform": prod.get("platform", "taobao"),
        "uid": p_uid,
        "title": prod["title"],
        "shop_name": prod.get("shop_name", ""),
        "price": prod.get("price", ""),
        "category": primary.get("category") or prod["primary_category"],
        "is_split_piece": bool(primary.get("split_from_set")),
        "commerce": prod.get("commerce"),
        "is_showcase_eligible": bool(prod.get("is_showcase_eligible")),
        "ref_path": primary["_ref_path"],
        "extra_ref_paths": [x["_ref_path"] for x in chosen[1:]],
        "alt_ref_paths": alts,
        "product_usage_before": prod_counts.get(prod["item_id"], 0),
        "image_usage_before": img_counts.get(p_uid, 0),
        "style_tags": (prod.get("hints") or {}).get("style") or [],
        "color_tags": (prod.get("hints") or {}).get("color") or [],
        "season_tags": (prod.get("hints") or {}).get("season") or [],
        "faces_blurred": int(primary.get("faces_blurred") or 0),
        "_chosen_image_entries": [
            {"uid": str(x.get("uid") or x["_ref_path"]), "ref_path": x["_ref_path"]}
            for x in chosen
        ],
    }


SHOWCASE_ROLE_PRIORITY = {
    "complete": 0,
    "top": 1,
    "bottom": 2,
    "shoes": 3,
    "accessory": 4,
}








def build_outfit_ref_instruction(pieces: list[dict[str, Any]], start_ref_idx: int = 2) -> tuple[str, list[dict[str, Any]]]:
    """Generate Muse Image English garment & hairstyle-priority prompt lines + exact Ref index mapping."""
    ref_slots: list[dict[str, Any]] = []
    clauses: list[str] = []
    hair_ref_idx: int | None = None
    idx = start_ref_idx
    role_en = {
        "complete": "the exact complete outfit (garment silhouette, cut, fabric texture, pattern, and color)",
        "top": "the exact top/upper garment (collar, sleeves, fabric texture, and color)",
        "bottom": "the exact bottom skirt/pants (waistline, length, cut, and color)",
        "shoes": "the exact shoes/footwear (heel shape, toe silhouette, material, and details)",
        "accessory": "the exact accessory piece",
    }
    for pc in pieces:
        paths = [pc["ref_path"]] + list(pc.get("extra_ref_paths") or [])
        assigned = []
        for p in paths:
            if hair_ref_idx is None and pc["role"] in {"complete", "top"}:
                hair_ref_idx = idx
            ref_slots.append({"ref_index": idx, "role": f"outfit_{pc['role']}", "path": p, "title": pc["title"]})
            assigned.append(f"Reference {idx}")
            idx += 1
        ref_str = " & ".join(assigned)
        clauses.append(f"wear {role_en.get(pc['role'], 'the exact garment')} from {ref_str}")

    if hair_ref_idx is not None:
        hair_clause = (
            f"Hairstyle priority: by default adopt the hairstyle, hair styling, and any visible hair accessories from Reference {hair_ref_idx} "
            f"(if Reference {hair_ref_idx} clearly shows hair); ONLY if Reference {hair_ref_idx} does not show a usable hairstyle "
            "(e.g., cropped below the neck, flat-lay, or obscured), fall back to Reference 1's default hairstyle."
        )
    else:
        hair_clause = "Hairstyle: keep Reference 1's default hairstyle (since the wardrobe reference only shows lower garments/footwear)."

    instruction = (
        "Outfit lock: "
        + "; ".join(clauses)
        + f". {hair_clause} "
        "Still completely ignore any blurred/obscured model face, facial features, mannequin pose, or e-commerce crop/studio background in the wardrobe photo(s)."
    )
    return instruction, ref_slots


def pick_outfit(
    query: str = "random",
    mode: str = "auto",
    top_query: str = "",
    bottom_query: str = "",
    shoes_query: str = "",
    category: str = "",
    style: str = "",
    season: str = "",
    color: str = "",
    keyword: str = "",
    exclude: str = "",
    platform: str = "",
    showcase_only: bool = False,
    with_shoes: bool = False,
    max_refs_per_item: int = 1,
    seed: int | None = None,
    record_usage: bool = True,
    exclude_item_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Pick an outfit using two-level low-usage rotation:
    Level 1: Rotate by lowest product_usage_count (item_id) first.
    Level 2: Within the chosen product, rotate by lowest image_usage_count (uid/angle) second.
    """
    catalog = load_wardrobe_catalog()
    ex_ids = exclude_item_ids or set()
    products = [p for p in catalog["products"] if p["item_id"] not in ex_ids] or catalog["products"]
    rng = random.Random(seed)
    prod_counts, img_counts, _ = _get_effective_wardrobe_counts(catalog)

    pieces: list[dict[str, Any]] = []
    selection_mode = "specified"
    inferred_pose_style = "korean_casual"

    # Case A: Explicit piece-by-piece mix-and-match (--top / --bottom)
    if top_query or bottom_query:
        selection_mode = "custom_mix"
        # Resolve Top
        if top_query and not _is_random(top_query):
            tp, timgs = _match_specific_wardrobe(top_query, catalog, preferred_cat="上衣")
            if not tp:
                return {"ok": False, "reason": f"未在衣橱中找到匹配上衣：{top_query}"}
            exact_top = len(timgs) == 1
        else:
            tops = _filter_wardrobe_products(products, role="top", style=style, season=season, color=color, keyword=keyword, exclude=exclude, platform=platform, showcase_only=showcase_only)
            if not tops:
                return {"ok": False, "reason": "衣橱中没有符合筛选条件的上衣"}
            tp = _pick_lowest_usage_product(rng, tops, prod_counts, img_counts)
            timgs = tp["images_by_cat"].get("上衣") or tp["orig_images"]
            exact_top = False
        pieces.append(_format_piece("top", tp, timgs, max_refs_per_item, prod_counts, img_counts, rng, preserve_exact_order=exact_top))
        inferred_pose_style = tp["inferred_pose_style"]

        # Resolve Bottom
        if bottom_query and not _is_random(bottom_query):
            bp, bimgs = _match_specific_wardrobe(bottom_query, catalog, preferred_cat="下衣")
            if not bp:
                return {"ok": False, "reason": f"未在衣橱中找到匹配下衣：{bottom_query}"}
            exact_bot = len(bimgs) == 1
        else:
            bottoms = _filter_wardrobe_products(products, role="bottom", style=style, season=season, exclude=exclude, platform=platform, showcase_only=showcase_only)
            if not bottoms:
                return {"ok": False, "reason": "衣橱中没有符合筛选条件的下衣"}
            diff_bottoms = [b for b in bottoms if b["item_id"] != tp["item_id"]]
            bp = _pick_lowest_usage_product(rng, diff_bottoms or bottoms, prod_counts, img_counts)
            bimgs = bp["images_by_cat"].get("下衣") or bp["orig_images"]
            exact_bot = False
        pieces.append(_format_piece("bottom", bp, bimgs, max_refs_per_item, prod_counts, img_counts, rng, preserve_exact_order=exact_bot))

    # Case B: Specified single outfit query (path / item_id / uid / Chinese keyword)
    elif not _is_random(query):
        cat_norm = WARDROBE_CAT_ALIASES.get(category.strip().lower(), category.strip()) if category else ""
        p, imgs = _match_specific_wardrobe(query, catalog, preferred_cat=cat_norm)
        if not p:
            return {
                "ok": False,
                "reason": f"未在衣橱中找到匹配服装：{query}（可运行 `python scripts/studio.py wardrobe-list` 查看现有服装清单）",
            }
        role = "complete" if "complete" in p["roles"] else (p["roles"][0] if p["roles"] else "complete")
        if cat_norm == "上衣":
            role = "top"
        elif cat_norm == "下衣":
            role = "bottom"
        elif cat_norm == "鞋子":
            role = "shoes"
        # Even when user specifies a product by keyword/item_id, Level-2 still rotates across its unused angles!
        pieces.append(_format_piece(role, p, imgs, max_refs_per_item, prod_counts, img_counts, rng, preserve_exact_order=(len(imgs) == 1)))
        inferred_pose_style = p["inferred_pose_style"]
        selection_mode = "specified"

    # Case C: Random outfit from wardrobe (Level-1 product_usage_count -> Level-2 image_usage_count)
    else:
        cat_norm = WARDROBE_CAT_ALIASES.get(category.strip().lower(), category.strip()) if category else ""
        if mode == "mix" or cat_norm in {"上衣", "下衣"}:
            tops = _filter_wardrobe_products(products, role="top", style=style, season=season, color=color, keyword=keyword, exclude=exclude, platform=platform, showcase_only=showcase_only)
            bottoms = _filter_wardrobe_products(products, role="bottom", style=style, season=season, exclude=exclude, platform=platform, showcase_only=showcase_only)
            if cat_norm == "上衣" and not bottoms:
                if not tops:
                    return {"ok": False, "reason": "衣橱中没有符合筛选条件的上衣"}
                tp = _pick_lowest_usage_product(rng, tops, prod_counts, img_counts)
                pieces.append(_format_piece("top", tp, tp["images_by_cat"].get("上衣") or tp["orig_images"], max_refs_per_item, prod_counts, img_counts, rng))
                inferred_pose_style = tp["inferred_pose_style"]
                selection_mode = "random_single_top"
            elif tops and bottoms:
                tp = _pick_lowest_usage_product(rng, tops, prod_counts, img_counts)
                diff_bottoms = [b for b in bottoms if b["item_id"] != tp["item_id"]]
                bp = _pick_lowest_usage_product(rng, diff_bottoms or bottoms, prod_counts, img_counts)
                pieces.append(_format_piece("top", tp, tp["images_by_cat"].get("上衣") or tp["orig_images"], max_refs_per_item, prod_counts, img_counts, rng))
                pieces.append(_format_piece("bottom", bp, bp["images_by_cat"].get("下衣") or bp["orig_images"], max_refs_per_item, prod_counts, img_counts, rng))
                inferred_pose_style = tp["inferred_pose_style"]
                selection_mode = "random_mix"
            else:
                return {"ok": False, "reason": "衣橱中上衣或下衣数量不足，无法完成混搭（可改用 --outfit-mode complete）"}
        else:
            completes = _filter_wardrobe_products(
                products,
                role="complete" if not cat_norm else "",
                category=cat_norm,
                style=style,
                season=season,
                color=color,
                keyword=keyword,
                exclude=exclude,
                platform=platform,
                showcase_only=showcase_only,
            )
            tops = _filter_wardrobe_products(products, role="top", style=style, season=season, color=color, keyword=keyword, exclude=exclude, platform=platform, showcase_only=showcase_only)
            bottoms = _filter_wardrobe_products(products, role="bottom", style=style, season=season, exclude=exclude, platform=platform, showcase_only=showcase_only)

            standalone_tops = [t for t in tops if "complete" not in t["roles"]]
            # In auto mode without explicit category, put complete outfits & standalone tops in the SAME Level-1 product_usage_count rotation!
            if mode == "auto" and not cat_norm and standalone_tops and bottoms:
                primary_pool = completes + standalone_tops
                if not primary_pool:
                    return {"ok": False, "reason": "衣橱中没有符合当前筛选条件的服装"}
                picked_primary = _pick_lowest_usage_product(rng, primary_pool, prod_counts, img_counts)
                if "complete" in picked_primary["roles"]:
                    pieces.append(_format_piece("complete", picked_primary, picked_primary["orig_images"], max_refs_per_item, prod_counts, img_counts, rng))
                    inferred_pose_style = picked_primary["inferred_pose_style"]
                    selection_mode = "random_complete"
                else:
                    bp = _pick_lowest_usage_product(rng, bottoms, prod_counts, img_counts)
                    pieces.append(_format_piece("top", picked_primary, picked_primary["images_by_cat"].get("上衣") or picked_primary["orig_images"], max_refs_per_item, prod_counts, img_counts, rng))
                    pieces.append(_format_piece("bottom", bp, bp["images_by_cat"].get("下衣") or bp["orig_images"], max_refs_per_item, prod_counts, img_counts, rng))
                    inferred_pose_style = picked_primary["inferred_pose_style"]
                    selection_mode = "random_mix"
            else:
                if not completes:
                    return {"ok": False, "reason": "衣橱中没有符合当前筛选条件的整套服装/连衣裙"}
                cp = _pick_lowest_usage_product(rng, completes, prod_counts, img_counts)
                imgs = cp["images_by_cat"].get(cat_norm) if cat_norm else cp["orig_images"]
                role = "complete" if "complete" in cp["roles"] else (cp["roles"][0] if cp["roles"] else "complete")
                pieces.append(_format_piece(role, cp, imgs or cp["orig_images"], max_refs_per_item, prod_counts, img_counts, rng))
                inferred_pose_style = cp["inferred_pose_style"]
                selection_mode = "random_complete"

    # Optional Shoes attachment (--shoes "<query|random>" or --with-shoes)
    if shoes_query or with_shoes:
        if shoes_query and not _is_random(shoes_query):
            sp, simgs = _match_specific_wardrobe(shoes_query, catalog, preferred_cat="鞋子")
            if sp:
                pieces.append(_format_piece("shoes", sp, simgs, 1, prod_counts, img_counts, rng, preserve_exact_order=(len(simgs) == 1)))
        else:
            shoe_prods = _filter_wardrobe_products(products, role="shoes", exclude=exclude, platform=platform, showcase_only=showcase_only)
            if shoe_prods:
                sp = _pick_lowest_usage_product(rng, shoe_prods, prod_counts, img_counts)
                pieces.append(_format_piece("shoes", sp, sp["images_by_cat"].get("鞋子") or sp["orig_images"], 1, prod_counts, img_counts, rng))

    usage_update = None
    if record_usage and pieces:
        usage_update = record_wardrobe_usage(pieces, catalog=catalog)
        for pc in pieces:
            pc["product_usage_after"] = usage_update["updated_products"].get(pc["item_id"], pc["product_usage_before"])
            pc["image_usage_after"] = usage_update["updated_images"].get(pc["uid"], pc["image_usage_before"])
    else:
        for pc in pieces:
            pc["product_usage_after"] = pc["product_usage_before"]
            pc["image_usage_after"] = pc["image_usage_before"]

    # Clean internal helper key before returning JSON
    for pc in pieces:
        pc.pop("_chosen_image_entries", None)

    ref_paths: list[str] = []
    for pc in pieces:
        ref_paths.append(pc["ref_path"])
        ref_paths.extend(pc.get("extra_ref_paths") or [])

    instruction_en, ref_slots = build_outfit_ref_instruction(pieces, start_ref_idx=2)
    summary_parts = [f"[{pc['category']}] {pc['title'][:28]}" for pc in pieces]
    return {
        "ok": True,
        "selection_mode": selection_mode,
        "usage_recorded": bool(record_usage and usage_update),
        "summary_zh": " + ".join(summary_parts),
        "inferred_pose_style": inferred_pose_style,
        "ref_paths": ref_paths,
        "pieces": pieces,
        "default_ref_slots": ref_slots,
        "muse_outfit_instruction_en": instruction_en,
    }


def load_backgrounds_catalog() -> list[dict[str, Any]]:
    """Load flattened background views from assets/refs/real_backgrounds/index.json (local + remote manifest)."""
    if not BG_INDEX.exists():
        return []
    raw = _read_json(BG_INDEX)
    remote_files: dict[str, Any] = {}
    views: list[dict[str, Any]] = []
    for loc in raw.get("locations") or []:
        loc_id = str(loc.get("id") or "")
        cat = str(loc.get("category") or "")
        loc_zh = str(loc.get("location") or "")
        for v in loc.get("views") or []:
            rel = str(v.get("path") or "").replace("\\", "/").lstrip("/")
            abs_p = BG_DIR / rel
            ref_posix = f"assets/refs/real_backgrounds/{rel}"
            if not abs_p.exists() and ref_posix not in remote_files:
                continue
            framing = str(v.get("framing") or "full")
            lighting = str(v.get("lighting") or "")
            anchors = sorted(set(v.get("anchors") or _infer_allowed_anchors(rel, framing, location_zh=loc_zh, category=cat)))
            max_frm = v.get("max_framing") or ("half" if framing == "half" else "full")
            views.append(
                {
                    "location_id": loc_id,
                    "location_zh": loc_zh,
                    "category": cat,
                    "rel_path": rel,
                    "ref_path": _norm_rel(abs_p) if abs_p.exists() else ref_posix,
                    "framing": framing,
                    "max_framing": max_frm,
                    "lighting": lighting,
                    "light_direction": str(v.get("light_direction") or ""),
                    "camera_angle": str(v.get("camera_angle") or ""),
                    "source_type": str(v.get("source_type") or ""),
                    "lighting_reference": str(v.get("lighting_reference") or ""),
                    "source_image_id": str(v.get("source_image_id") or loc.get("source_image_id") or ""),
                    "source_map_file": str(v.get("source_map_file") or ""),
                    "usage_count": int(v.get("usage_count") or 0),
                    "inferred_anchors": anchors,
                    "search_text": f"{loc_id} {loc_zh} {cat} {rel} {framing} {lighting} {v.get('light_direction', '')} {v.get('camera_angle', '')}".lower(),
                }
            )
    return views


def _filter_backgrounds(
    views: list[dict[str, Any]],
    category: str = "",
    lighting: str = "",
    framing: str = "",
    keyword: str = "",
    source_type: str = "",
) -> list[dict[str, Any]]:
    cat_norm = BG_CATEGORY_ALIASES.get(category.strip().lower(), category.strip().lower()) if category else ""
    lgt_norm = BG_LIGHTING_ALIASES.get(lighting.strip().lower(), lighting.strip().lower()) if lighting else ""
    frm_norm = BG_FRAMING_ALIASES.get(framing.strip().lower(), framing.strip().lower()) if framing else ""
    src_norm = source_type.strip().lower()

    res = []
    for v in views:
        if cat_norm and v["category"].lower() != cat_norm:
            continue
        if lgt_norm and v["lighting"].lower() != lgt_norm:
            continue
        if frm_norm and v["framing"].lower() != frm_norm:
            continue
        if src_norm == "photo" and not v["source_type"].startswith("photo"):
            continue
        if src_norm == "ai" and not v["source_type"].startswith("ai"):
            continue
        if keyword:
            terms = [t.strip().lower() for t in re.split(r"[\s,，+]+", keyword) if t.strip()]
            if not all(t in v["search_text"] for t in terms):
                continue
        res.append(v)
    return res


def list_backgrounds_summary(
    category: str = "",
    lighting: str = "",
    framing: str = "",
    keyword: str = "",
    source_type: str = "",
    limit: int = 30,
) -> dict[str, Any]:
    all_views = load_backgrounds_catalog()
    filtered = _filter_backgrounds(
        all_views,
        category=category,
        lighting=lighting,
        framing=framing,
        keyword=keyword,
        source_type=source_type,
    )
    by_cat: dict[str, int] = defaultdict(int)
    by_lgt: dict[str, int] = defaultdict(int)
    by_frm: dict[str, int] = defaultdict(int)
    for v in filtered:
        by_cat[v["category"]] += 1
        by_lgt[v["lighting"]] += 1
        by_frm[v["framing"]] += 1

    return {
        "ok": True,
        "total_matched": len(filtered),
        "total_library_views": len(all_views),
        "by_category": dict(by_cat),
        "by_lighting": dict(by_lgt),
        "by_framing": dict(by_frm),
        "sample_items": [
            {
                "location_id": v["location_id"],
                "location_zh": v["location_zh"],
                "category": v["category"],
                "framing": v["framing"],
                "lighting": v["lighting"],
                "ref_path": v["ref_path"],
                "usage_count": v["usage_count"],
            }
            for v in filtered[: max(1, limit)]
        ],
    }


def _match_specific_background(query: str, views: list[dict[str, Any]], rng: random.Random) -> dict[str, Any] | None:
    q = query.strip()
    norm_q = q.replace("\\", "/")

    # 1. Exact path on disk
    for cand in (Path(q), ROOT_DIR / norm_q, BG_DIR / norm_q):
        if cand.exists() and cand.is_file() and cand.suffix.lower() in IMAGE_EXTS:
            ref_p = _norm_rel(cand)
            for v in views:
                if v["ref_path"].lower() == ref_p.lower():
                    return v
            # Ad-hoc background file outside index.json
            return {
                "location_id": cand.stem,
                "location_zh": cand.stem,
                "category": "custom",
                "rel_path": ref_p,
                "ref_path": ref_p,
                "framing": "full",
                "max_framing": "",
                "lighting": "",
                "light_direction": "",
                "camera_angle": "临时自定义背景（请先看图核对景别与物理支点）",
                "source_type": "custom_upload",
                "usage_count": 0,
                "inferred_anchors": ["none"],
                "is_adhoc": True,
            }

    # 2. Exact location_id or rel_path suffix
    low_q = norm_q.lower()
    exact_matches = [v for v in views if v["rel_path"].lower() == low_q or v["location_id"].lower() == low_q]
    if exact_matches:
        return exact_matches[0]

    # 3. Fuzzy Chinese/English keyword match (supports unspaced Chinese compounds & prefers least used among top tier)
    scored_bg = [(sc, v) for v in views if (sc := _fuzzy_match_score(q, v["location_zh"], v["search_text"])) > 0]
    if scored_bg:
        top_sc = max(sc for sc, _ in scored_bg)
        pool = [v for sc, v in scored_bg if sc >= top_sc - 4]
        return _weighted_choice(rng, pool, lambda x: x["usage_count"])
    return None


def pick_backgrounds(
    queries: list[str] | None = None,
    count: int = 1,
    category: str = "",
    lighting: str = "",
    framing: str = "",
    keyword: str = "",
    source_type: str = "",
    distinct_locations: bool = True,
    seed: int | None = None,
) -> dict[str, Any]:
    """Pick 1..N backgrounds (each can be specified by path/id/Chinese keyword OR 'random')."""
    all_views = load_backgrounds_catalog()
    rng = random.Random(seed)
    db_usage = _load_db_ref_usage()
    for v in all_views:
        v["effective_usage"] = max(v["usage_count"], db_usage.get(v["ref_path"], 0))

    raw_queries = [q for q in (queries or []) if q is not None and str(q).strip() != ""]
    if not raw_queries:
        raw_queries = ["random"] * max(1, count)
    elif len(raw_queries) == 1 and _is_random(raw_queries[0]) and count > 1:
        raw_queries = ["random"] * count

    filtered_pool = _filter_backgrounds(
        all_views,
        category=category,
        lighting=lighting,
        framing=framing,
        keyword=keyword,
        source_type=source_type,
    )

    picked: list[dict[str, Any]] = []
    used_refs: set[str] = set()
    used_loc_bases: set[str] = set()

    def _loc_group_key(v: dict[str, Any]) -> str:
        # Collapse multi-angle ids like m2_garden_pond_stool_002_01 / _02 into one logical scene when distinct_locations=True
        return re.sub(r"_\d{2}$", "", v["location_id"]) if v["location_id"].startswith("m2_") else v["location_id"]

    for q in raw_queries:
        if _is_random(q):
            avail = [
                v
                for v in filtered_pool
                if v["ref_path"] not in used_refs
                and (not distinct_locations or _loc_group_key(v) not in used_loc_bases)
            ]
            if not avail:
                avail = [v for v in filtered_pool if v["ref_path"] not in used_refs]
            if not avail:
                return {"ok": False, "reason": "符合当前筛选条件的真实背景数量不足"}
            chosen = _weighted_choice(rng, avail, lambda x: x["effective_usage"])
            item = dict(chosen)
            item["selection_mode"] = "random"
        else:
            chosen = _match_specific_background(q, all_views, rng)
            if not chosen:
                return {
                    "ok": False,
                    "reason": f"未在真实背景库中找到匹配场景：{q}（可运行 `python scripts/studio.py bg-list --keyword <词>` 查询）",
                }
            item = dict(chosen)
            item["selection_mode"] = "specified"

        item.pop("search_text", None)
        used_refs.add(item["ref_path"])
        used_loc_bases.add(_loc_group_key(item))
        picked.append(item)

    return {
        "ok": True,
        "count": len(picked),
        "backgrounds": picked,
    }


def _resolve_character(char_query: str, rng: random.Random) -> dict[str, Any]:
    q = (char_query or "").strip()
    local_refs = (
        [_norm_rel(p) for p in sorted(CHARS_DIR.rglob("*")) if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
        if CHARS_DIR.exists()
        else []
    )
    all_char_refs = local_refs

    if q and not _is_random(q):
        norm_q = q.replace("\\", "/")
        for cand in (Path(q), ROOT_DIR / norm_q, CHARS_DIR / norm_q):
            if cand.exists() and cand.is_file():
                return {"mode": "specified", "ref_path": _norm_rel(cand), "note": "已绑定指定人物 Ref 1"}
        for ref_p in all_char_refs:
            if q.lower() in Path(ref_p).name.lower() or ref_p.lower().endswith(norm_q.lower()):
                src_note = "已匹配本地人物 Ref 1" if ref_p in local_refs else "已匹配远程电脑人物 Ref 1（将按需拉取）"
                return {"mode": "specified", "ref_path": ref_p, "note": src_note}
        return {"mode": "chat_upload_or_custom", "ref_path": q, "note": "未在本地/远程库找到该文件，请使用对话中上传的人物图作为 Ref 1"}

    if q and all_char_refs:
        chosen = rng.choice(all_char_refs)
        mode = "random_local" if chosen in local_refs else "random_remote"
        note = "已从 assets/refs/characters/ 选取人物 Ref 1" if chosen in local_refs else "已从远程电脑 assets/refs/characters/ 选取人物 Ref 1（将按需拉取）"
        return {"mode": mode, "ref_path": chosen, "note": note}
    return {
        "mode": "chat_upload_required",
        "ref_path": "",
        "note": "assets/refs/characters/ 当前为空；请直接使用用户在对话中附图上传的人物作为 Ref 1",
    }


DEFAULT_MAKEUP_LOCK_EN = (
    "Strictly match the EXACT same understated natural daily makeup of Reference 1 across EVERY shot: "
    "clean, smooth, even-toned fair translucent complexion completely free of blemishes, acne, red spots, or rough dry patches "
    "(healthy hydrated natural satin glow, neither rough/bumpy nor waxy plastic), "
    "thin soft-brown tightline eyeliner, light natural lashes, natural eyebrow shape, "
    "very faint muted peach-nude cheek flush, and sheer muted dusty-rose lip tint "
    "(NEVER bright red, orange-red, or glossy lipstick; NEVER heavy pink undereye blush)."
)


def _anchor_priority_key(pm: dict[str, Any]) -> tuple[int, int]:
    """Prefer a clear frontal/half/three-quarter shot as slide_01 so it serves as a clean makeup & face anchor."""
    framing_rank = {"half": 0, "three_quarter": 1, "closeup": 2, "full": 3}.get(str(pm.get("framing") or ""), 2)
    gaze = str(pm.get("gaze_target") or "").lower()
    gaze_rank = 0 if ("camera" in gaze or "lens" in gaze or "front" in gaze) else 1
    return (gaze_rank, framing_rank)


def plan_shoot(
    character: str = "",
    outfit: str = "random",
    outfit_count: int = 1,
    outfit_mode: str = "auto",
    top: str = "",
    bottom: str = "",
    shoes: str = "",
    outfit_category: str = "",
    outfit_style: str = "",
    outfit_season: str = "",
    outfit_color: str = "",
    outfit_keyword: str = "",
    outfit_exclude: str = "",
    outfit_platform: str = "",
    showcase_only: bool = False,
    with_shoes: bool = False,
    bg_queries: list[str] | None = None,
    bg_count: int = 1,
    bg_category: str = "",
    bg_lighting: str = "",
    bg_framing: str = "",
    bg_keyword: str = "",
    bg_source: str = "",
    pose_style: str = "",
    poses_per_bg: int = 3,
    bg_max_framing: str = "",
    bg_anchors: str = "",
    seed: int | None = None,
    record_usage: bool = True,
) -> dict[str, Any]:
    """One-shot planner: Character (Ref 1) + 1..M Outfits (Ref 2..) + 1..N Backgrounds (Ref B) + P Poses/bg (Ref P).
    Supports BOTH:
      - 1 outfit × N backgrounds × 3 poses (default: outfit_count=1, poses_per_bg=3)
      - 1 background × 1 pose × M outfits blind-box swap (outfit_count=4, bg_count=1, poses_per_bg=1)
    """
    rng = random.Random(seed)
    char_info = _resolve_character(character, rng)

    n_outfits = max(1, int(outfit_count or 1))
    outfit_results: list[dict[str, Any]] = []
    used_outfit_item_ids: set[str] = set()
    for oi in range(n_outfits):
        ores = pick_outfit(
            query=outfit,
            mode=outfit_mode,
            top_query=top,
            bottom_query=bottom,
            shoes_query=shoes,
            category=outfit_category,
            style=outfit_style,
            season=outfit_season,
            color=outfit_color,
            keyword=outfit_keyword,
            exclude=outfit_exclude,
            platform=outfit_platform,
            showcase_only=showcase_only,
            with_shoes=with_shoes,
            seed=None if seed is None else (seed + oi * 101),
            record_usage=False,
            exclude_item_ids=used_outfit_item_ids if _is_random(outfit) else None,
        )
        if not ores.get("ok"):
            return {"ok": False, "stage": "outfit", "reason": ores.get("reason")}
        outfit_results.append(ores)
        for pc in ores.get("pieces") or []:
            if pc.get("role") in {"complete", "top"} and pc.get("item_id"):
                used_outfit_item_ids.add(pc["item_id"])

    bg_res = pick_backgrounds(
        queries=bg_queries,
        count=bg_count,
        category=bg_category,
        lighting=bg_lighting,
        framing=bg_framing,
        keyword=bg_keyword,
        source_type=bg_source,
        distinct_locations=True,
        seed=None if seed is None else (seed + 17),
    )
    if not bg_res.get("ok"):
        return {"ok": False, "stage": "background", "reason": bg_res.get("reason")}

    # The standalone skill records approved and finished plans in its local ledger.
    if record_usage:
        for ores in outfit_results:
            if ores.get("pieces"):
                upd = record_wardrobe_usage(ores["pieces"])
                ores["usage_recorded"] = True
                for pc in ores["pieces"]:
                    pc["product_usage_after"] = upd["updated_products"].get(pc["item_id"], pc["product_usage_before"])
                    pc["image_usage_after"] = upd["updated_images"].get(pc["uid"], pc["image_usage_before"])

    outfit_res = outfit_results[0]
    eff_pose_style = pose_style.strip() or (outfit_res.get("inferred_pose_style", "") if n_outfits == 1 else "")

    shots_by_bg: list[dict[str, Any]] = []
    global_slide_idx = 1
    used_pose_ids: set[str] = set()
    for b_idx, bg in enumerate(bg_res["backgrounds"], start=1):
        match_res = match_poses_for_background(
            bg_query=bg["rel_path"],
            style=eff_pose_style,
            max_framing=bg_max_framing or bg.get("max_framing", ""),
            anchors_override=bg_anchors or ",".join(bg.get("inferred_anchors", [])),
            lighting_override=bg_lighting or bg.get("lighting", ""),
            count=poses_per_bg,
            seed=None if seed is None else (seed + b_idx * 31),
            exclude_ids=used_pose_ids,
        )
        matches_ordered = list(match_res.get("matches") or [])
        if not match_res.get("ok") or len(matches_ordered) != poses_per_bg:
            return {
                "ok": False, "stage": "pose", "background": bg["ref_path"],
                "required": poses_per_bg, "available": len(matches_ordered),
                "reason": match_res.get("reason") or "符合场景支点、景别和去重条件的动作数量不足。",
            }
        if b_idx == 1 and len(matches_ordered) >= 2 and n_outfits == 1:
            matches_ordered.sort(key=_anchor_priority_key)
        for pm in matches_ordered:
            used_pose_ids.add(pm["pose_id"])
        shots: list[dict[str, Any]] = []
        for pm in matches_ordered:
            for o_idx, cur_outfit in enumerate(outfit_results, start=1):
                cur_outfit_refs = list(cur_outfit["ref_paths"])
                bg_ref_idx = 2 + len(cur_outfit_refs)
                pose_ref_idx = bg_ref_idx + 1
                cont_ref_idx = pose_ref_idx + 1
                is_anchor_shot = global_slide_idx == 1

                ref_list = []
                if char_info["ref_path"]:
                    ref_list.append(char_info["ref_path"])
                else:
                    ref_list.append("<USER_UPLOADED_CHARACTER_REF_1>")
                ref_list.extend(cur_outfit_refs)
                ref_list.append(bg["ref_path"])
                ref_list.append(pm["ref4_workspace_path"])

                lock_extra = (
                    " Maintain IDENTICAL camera angle, framing position, and body posture across all outfit-swap slides so the outfits align cleanly in the same scene."
                    if n_outfits > 1
                    else ""
                )
                continuity_clause = (
                    " This is Slide 1 (the group's visual face, makeup & hairstyle anchor—keep her complexion clean, smooth, clear, and naturally lit by the actual scene)."
                    if is_anchor_shot
                    else (
                        f" Also attach the already-generated slide_01.png as Reference {cont_ref_idx} (Continuity Anchor): "
                        f"strictly lock the EXACT same clean smooth complexion, makeup (lip tint shade/finish, blush level, eyeliner/eyelash weight, eyebrow shape), "
                        f"skin tone established in Reference {cont_ref_idx} so every shot in the set looks like the same continuous photo session with zero makeup shift. "
                        + ("Follow the current outfit's hairstyle instruction above." if n_outfits > 1
                           else f"Keep the same hairstyle as Reference {cont_ref_idx}.")
                    )
                )
                binding_en = (
                    f"Use Reference 1 for the exact person's face, facial features, skin tone, and body proportion (and as fallback default hairstyle only if the outfit reference shows no hair). "
                    f"{DEFAULT_MAKEUP_LOCK_EN} "
                    f"{cur_outfit['muse_outfit_instruction_en']} "
                    f"Place her naturally inside the real-world physical environment and uneven natural lighting of Reference {bg_ref_idx} "
                    f"(preserve the exact room/outdoor structure, materials, light direction, and color temperature; reframe with portrait focal length so empty wall/floor stays under 30%). "
                    f"Follow Reference {pose_ref_idx} STRICTLY for camera focal length, framing scale, body posture, limb placement, and head/gaze angle ONLY "
                    f"(ignore Reference {pose_ref_idx}'s face, makeup, hair, clothing, and background; apply the pose and camera guidance only, ignoring any location, props and light described in it): {pm['pose_prompt_en']}{lock_extra}{continuity_clause}"
                )
                ref_map: dict[str, Any] = {
                    "character_ref": "Reference 1",
                    "outfit_refs": [f"Reference {2 + i}" for i in range(len(cur_outfit_refs))],
                    "background_ref": f"Reference {bg_ref_idx}",
                    "pose_ref": f"Reference {pose_ref_idx}",
                }
                if not is_anchor_shot:
                    ref_map["continuity_anchor_ref"] = f"Reference {cont_ref_idx} (<bundle_dir>/slide_01.png)"

                shot_entry: dict[str, Any] = {
                    "slide_name": f"slide_{global_slide_idx:02d}.png",
                    "continuity_role": "anchor_slide_01" if is_anchor_shot else "anchored_to_slide_01",
                    "slot_in_bg": pm["slot"],
                    "outfit_index": o_idx,
                    "outfit_summary_zh": cur_outfit["summary_zh"],
                    "pose_id": pm["pose_id"],
                    "pose_summary_zh": pm["summary_zh"],
                    "framing": pm["framing"],
                    "focal_feel": pm["focal_feel"],
                    "gaze_target": pm["gaze_target"],
                    "ref_images_ordered": ref_list,
                    "continuity_anchor_append": (
                        None
                        if is_anchor_shot
                        else {
                            "ref_slot": f"Reference {cont_ref_idx}",
                            "file": "slide_01.png",
                            "note": "先生成 slide_01.png 确认妆容/发型自然满意，再把 slide_01.png 追加为最后一张参考图生成本张，彻底锁死跨图妆容一致",
                        }
                    ),
                    "ref_map": ref_map,
                    "ref_binding_prompt_en": binding_en,
                }
                shots.append(shot_entry)
                global_slide_idx += 1

        shots_by_bg.append(
            {
                "bg_index": b_idx,
                "background": bg,
                "inferred_allowed_anchors": match_res.get("inferred_allowed_anchors", []),
                "shots": shots,
            }
        )

    outfits_summary = [
        {
            "outfit_index": idx + 1,
            "selection_mode": ores["selection_mode"],
            "usage_recorded": bool(ores.get("usage_recorded")),
            "summary_zh": ores["summary_zh"],
            "inferred_pose_style": ores.get("inferred_pose_style", ""),
            "ref_paths": list(ores["ref_paths"]),
            "pieces": ores["pieces"],
        }
        for idx, ores in enumerate(outfit_results)
    ]


    return {
        "ok": True,
        "shoot_pattern": "same_bg_same_pose_multi_outfit" if (n_outfits > 1 and bg_count == 1 and poses_per_bg == 1) else "standard",
        "character": char_info,
        "outfit": outfits_summary[0],
        "outfits": outfits_summary,
        "total_outfits": len(outfits_summary),
        "total_backgrounds": len(shots_by_bg),
        "total_shots": global_slide_idx - 1,
        "plan": shots_by_bg,
    }
