import json
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "xhs-muse-studio"


class SkillFlowTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="xhs-skill-test-")
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name) / "中文素材空间"

    def cli(self, *args, success=True):
        run = subprocess.run(
            [sys.executable, "-B", str(SKILL / "scripts/studio.py"),
             "--workspace", str(self.workspace), *map(str, args)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(run.returncode == 0, success, run.stderr or run.stdout)
        return json.loads(run.stdout)

    def test_single_skill_and_confirmed_deck(self):
        self.assertEqual(list(ROOT.rglob("SKILL.md")), [SKILL / "SKILL.md"])
        self.cli("init", "--demo")
        plan = self.cli(
            "plan-shoot", "--character", "demo-character", "--outfit", "random", "--outfit-style", "性感",
            "--bg", "random", "--bg-category", "室内", "--poses-per-bg", "3", "--seed", "11",
        )
        self.assertEqual(plan["total_shots"], 3)
        self.assertEqual(plan["status"], "preview")
        self.cli("new", "--plan", plan["plan_id"], success=False)
        self.cli("confirm-plan", plan["plan_id"])
        bundle = self.cli("new", "--plan", plan["plan_id"])
        root = Path(bundle["bundle_dir"])
        meta = json.loads((root / "meta.json").read_text(encoding="utf-8"))
        self.assertTrue((root / meta["image_stage"]["ref_images"][0]).is_file())
        self.assertEqual(meta["image_stage"]["aspect_ratio"], "3:4")
        self.assertEqual(meta["image_stage"]["shots"][1]["ref_images_ordered"][-1], "slide_01.png")
        self.cli("new", "--plan", plan["plan_id"], success=False)

    def test_notes_import_is_local_and_deduplicated(self):
        manifest = Path(self.temp.name) / "notes.json"
        payload = {
            "schema_version": 1, "source": "xiaohongshu", "items": [{
                "source_url": "https://www.xiaohongshu.com/explore/0123456789abcdef01234567",
                "title": "", "body": "一条测试记录", "hashtags": ["#穿搭"],
                "images": [{"url": "https://sns-webpic-qc.xhscdn.com/reference.jpg", "kind": "note"}],
            }],
        }
        manifest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        first = self.cli("xhs-import", manifest)
        self.assertEqual(first["imported"], 1)
        self.assertEqual(first["images_saved"], 0)
        self.assertEqual(self.cli("xhs-import", manifest)["unchanged"], 1)
        payload["items"][0]["images"][0]["url"] = "https://sns-webpic-qc.xhscdn.com/second.jpg"
        manifest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.cli("xhs-import", manifest)["unchanged"], 1)
        notes = list((self.workspace / "notes").glob("*/note.json"))
        self.assertEqual(len(notes), 1)
        self.assertEqual(len(json.loads(notes[0].read_text(encoding="utf-8"))["images"]), 2)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "需安装图片依赖")
    def test_single_image_and_external_pack_use_the_existing_indexes(self):
        demo = SKILL / "assets/demo/assets/refs"
        photo = next((demo / "characters").glob("*.jpg"))
        added = self.cli("import-assets", "character", photo)
        self.assertTrue(Path(added["assets"][0]["path"]).is_file())
        self.assertEqual(self.cli("import-assets", "character", photo)["unchanged"], 1)

        pack = Path(self.temp.name) / "素材包.zip"
        with ZipFile(pack, "w") as archive:
            archive.write(photo, "pack/人物/新名字.jpg")
            archive.write(demo / "real_backgrounds/cafe_indoor/demo-bench.jpg", "pack/场景/cafe_indoor/沙发.jpg")
            archive.writestr("pack/场景/坏图.jpg", "invalid JPEG")
            archive.writestr("pack/场景/run.py", "raise RuntimeError('must not run')")
        result = self.cli("import-pack", pack)
        self.assertEqual(result["imports"]["character"]["unchanged"], 1)
        background = result["imports"]["background"]
        self.assertEqual(background["imported"], 1)
        self.assertEqual(len(result["errors"]), 1)
        index = json.loads(Path(background["index"]).read_text(encoding="utf-8"))
        self.assertEqual(index["locations"][0]["import_source"], {"pack": pack.name, "path": "场景/cafe_indoor/沙发.jpg"})

    def test_archive_with_escaping_path_never_reaches_the_workspace(self):
        pack = Path(self.temp.name) / "invalid.zip"
        with ZipFile(pack, "w") as archive:
            archive.writestr("../escaped.jpg", "image")
        self.assertIn("无效的相对路径", self.cli("import-pack", pack, "--kind", "character", success=False)["reason"])
        self.assertFalse(self.workspace.exists())

    @unittest.skipUnless(importlib.util.find_spec("cv2") and importlib.util.find_spec("PIL"), "需安装图片依赖")
    def test_every_demo_slide_is_processed_and_reviewed(self):
        self.cli("init", "--demo")
        plan = self.cli("plan-shoot", "--character", "demo-character", "--bg-count", "1", "--seed", "11")
        self.cli("confirm-plan", plan["plan_id"])
        experiment = self.cli("new", "--plan", plan["plan_id"])
        number = experiment["exp_id"]
        root = Path(experiment["bundle_dir"])
        sample = self.workspace / "examples/finished"
        for image in sorted(sample.glob("*.jpg")):
            self.cli("add-slide", number, image.with_suffix(".png").name, image)
        self.cli("auto-qa", number)
        self.cli("post-photo", number, "--preset", "subtle", "--seed", "3")
        self.cli("save-copy", number, sample / "copy.json")
        self.assertIn("质检后", self.cli("finalize", number, success=False)["reason"])
        qa = self.cli("auto-qa", number)
        self.assertEqual([image["file"] for image in qa["images"]], experiment["slide_files"])
        complete = self.cli("finalize", number)
        self.assertEqual(complete["status"], "review_ready")
        self.assertTrue((root / "references/ref_01.jpg").is_file())
        self.assertTrue((root / "raw_images/slide_01.png").is_file())
        self.assertEqual(self.cli("finalize", number)["status"], "review_ready")

    @unittest.skipUnless(importlib.util.find_spec("cv2") and importlib.util.find_spec("PIL"), "需安装图片依赖")
    def test_local_taobao_manifest_creates_only_one_wardrobe_entry(self):
        base = Path(self.temp.name)
        shutil.copy2(SKILL / "assets/demo/assets/refs/wardrobe/连衣裙/night-blue.jpg", base / "dress.jpg")
        manifest = base / "product.json"
        manifest.write_text(json.dumps({
            "schema_version": 1, "source": "taobao", "items": [{
                "source_url": "https://detail.tmall.hk/item.htm?id=1234&example_tracking=123",
                "product_id": "1234", "title": "测试蓝色连衣裙",
                "images": [{"path": "dress.jpg", "kind": "main"}],
            }],
        }, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.cli("taobao-import", manifest)["images_saved"], 1)
        self.assertEqual(self.cli("taobao-import", manifest)["unchanged"], 1)
        wardrobe = self.workspace / "assets/refs/wardrobe"
        entries = json.loads((wardrobe / "index.json").read_text(encoding="utf-8"))["items"]
        self.assertEqual(len(entries), 1)
        self.assertTrue((wardrobe / entries[0]["relative_path"]).is_file())
        self.assertEqual(entries[0]["product"]["source_url"], "https://detail.tmall.hk/item.htm?id=1234")

    @unittest.skipUnless(importlib.util.find_spec("cv2"), "需安装 OpenCV")
    def test_pose_scan_and_match_enforce_scene_constraints(self):
        source = SKILL / "assets/demo/examples/finished"
        scan = self.cli("pose-scan", source)
        self.assertEqual(scan["newly_added"], 3)
        self.assertTrue(Path(scan["contact_sheets"][0]).is_file())
        batch = json.loads(Path(scan["batch_files"][0]).read_text(encoding="utf-8"))
        annotations = Path(self.temp.name) / "annotations.json"
        annotations.write_text(json.dumps([
            {
                "pose_id": item["pose_id"],
                "environment": {"required_anchor": "railing"},
                "camera": {"framing": "full"},
                "pose_prompt_en": "Stand with one hand on the railing, framed head to toe.",
            } for item in batch
        ]), encoding="utf-8")
        self.assertEqual(self.cli("pose-upsert", annotations)["updated"], 3)
        compatible = self.cli("match-poses", "--max-framing", "full", "--anchors", "railing")
        self.assertEqual(compatible["count"], 3)
        incompatible = self.cli("match-poses", "--max-framing", "half", "--anchors", "chair_seat", success=False)
        self.assertEqual(incompatible["count"], 0)
        plan = self.cli(
            "plan-shoot", "--character", source / "slide_01.jpg", "--outfit", source / "slide_02.jpg",
            "--bg", source / "slide_03.jpg", "--bg-max-framing", "full", "--bg-anchors", "railing",
            "--bg-lighting", "overcast",
        )
        self.assertEqual(plan["total_shots"], 3)

    def test_cli_declares_no_video_operations(self):
        run = subprocess.run(
            [sys.executable, "-B", str(SKILL / "scripts/studio.py"), "--help"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        for command in ("concat", "trim", "best-window", "prep-9x16", "publish"):
            self.assertNotIn(command, run.stdout)


if __name__ == "__main__":
    unittest.main()
