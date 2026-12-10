"""Portable paths, local files, and the usage ledger shared by Skill commands."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile

SKILL_DIR = Path(__file__).resolve().parent.parent
WORKSPACE = Path(os.environ.get("XHS_MUSE_STUDIO_WORKSPACE", Path.cwd() / "xhs-workspace")).expanduser().resolve()
REFS = WORKSPACE / "assets" / "refs"
REVIEW = WORKSPACE / "queue" / "01_review"
PLANS = WORKSPACE / "data" / "plans"
DB = WORKSPACE / "data" / "experiments.db"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def source_path(value):
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (WORKSPACE / path).resolve()


def within(root, value):
    result = (root / value).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError(f"路径超出指定目录：{value}")
    return result


def record_usage(exp_id, refs):
    DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS experiments (
                exp_id TEXT PRIMARY KEY, status TEXT NOT NULL, image_stage_json TEXT NOT NULL
            )
        """)
        connection.execute(
            "INSERT OR IGNORE INTO experiments (exp_id, status, image_stage_json) VALUES (?, ?, ?)",
            (exp_id, "review", json.dumps({"ref_images": sorted(set(refs))}, ensure_ascii=False)),
        )
