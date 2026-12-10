import argparse
import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "xhs-muse-studio" / "scripts"
sys.path.insert(0, str(SCRIPTS))


class MediaJobsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="studio-media-")
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name).resolve() / "中文 工作区"
        self.bundle = self.workspace / "queue" / "01_review" / "batch_a"
        self.bundle.mkdir(parents=True)
        self.parser = argparse.ArgumentParser()
        try:
            media_jobs = importlib.import_module("media_jobs")
        except ModuleNotFoundError as exc:
            if exc.name != "media_jobs":
                raise
            self.fail("media_jobs must register the review bundle commands")
        self.parser.set_defaults(workspace=self.workspace)
        media_jobs.register(self.parser.add_subparsers(required=True))

    def invoke(self, *argv):
        args = self.parser.parse_args(argv)
        return args.handler(args)

    def write_meta(self, **image_stage):
        (self.bundle / "meta.json").write_text(
            json.dumps({"exp_id": "sample", "image_stage": image_stage}),
            encoding="utf-8",
        )

    def image(self, name):
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            self.skipTest(str(exc))
        path = self.bundle / name
        path.parent.mkdir(parents=True, exist_ok=True)
        pixels = np.broadcast_to(np.arange(180, dtype=np.uint8)[None, :, None], (240, 180, 3))
        path.write_bytes(cv2.imencode(".png", pixels)[1].tobytes())
        return path

    def test_post_photo_retries_from_pristine_deck_and_leaves_work_alone(self):
        self.write_meta(slide_files=["slide_01.png"])
        deck = self.image("slide_01.png")
        intermediate = self.image("work/preview.png")
        pristine = deck.read_bytes()
        result = self.invoke("post-photo", "sample", "--preset", "subtle", "--seed", "4")
        processed = deck.read_bytes()
        self.assertNotEqual(processed, pristine)
        self.assertEqual((self.bundle / "raw_images" / deck.name).read_bytes(), pristine)
        self.assertEqual(intermediate.read_bytes(), pristine)
        self.assertEqual(result["processed"][0]["grain_sigma"], 2.2)
        self.invoke("post-photo", self.bundle.name, "--preset", "subtle", "--seed", "4")
        self.assertEqual(deck.read_bytes(), processed)

    def test_post_photo_reports_unreadable_image_without_replacing_it(self):
        self.write_meta(slide_files=["slide_01.png", "slide_02.png"])
        first = self.image("slide_01.png")
        pristine = first.read_bytes()
        malformed = self.image("slide_02.png")
        malformed.write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "slide_02.png"):
            self.invoke("post-photo", "sample")
        self.assertEqual(first.read_bytes(), pristine)
        self.assertEqual(malformed.read_bytes(), b"")
        self.assertFalse((self.bundle / "raw_images" / malformed.name).exists())
        self.image(malformed.name)
        self.assertTrue(self.invoke("post-photo", "sample")["ok"])

    def test_qa_checks_only_declared_deck_and_skips_hidden_face(self):
        self.write_meta(
            slide_files=["slide_01.png"],
            ref_images=["references/ref_01.png"],
            shots=[{"slide_name": "slide_01.png", "face_visible": False}],
        )
        deck = self.image("slide_01.png")
        self.image("unused.png")
        self.image("references/ref_01.png")
        (self.bundle / "unrelated.mp4").write_bytes(b"ignored")
        result = self.invoke("auto-qa", "sample")
        self.assertEqual(result["ref1_face_status"], "no_frontal_or_profile_face_detected")
        self.assertEqual([item["file"] for item in result["images"]], [deck.name])
        self.assertEqual(result["images"][0]["face_status"], "not_expected")
        self.assertTrue((self.bundle / "qa_report.json").is_file())

    def test_one_bad_bundle_does_not_hide_another_experiment(self):
        self.write_meta(slide_files=["slide_01.png"])
        self.image("slide_01.png")
        unrelated = self.bundle.parent / "broken"
        unrelated.mkdir()
        (unrelated / "meta.json").write_text("{unfinished", encoding="utf-8")
        report = self.invoke("auto-qa", "sample")
        self.assertEqual(report["images"][0]["file"], "slide_01.png")

    def test_review_media_does_not_resolve_from_another_stage(self):
        self.write_meta(slide_files=[])
        approved = self.workspace / "queue" / "02_approved" / self.bundle.name
        approved.parent.mkdir()
        self.bundle.rename(approved)
        with self.assertRaises(FileNotFoundError):
            self.invoke("auto-qa", "sample")


if __name__ == "__main__":
    unittest.main()
