import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("project_x_review_ready", ROOT / "integrations/project_x/relay_review_ready.py")
ready = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ready)


class ProjectReviewReady(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.clip = self.root / "clip.mp4"
        self.clip.write_bytes(b"registered fixture clip")
        self.review = {"id": "revision", "status": "pending", "build": "build"}
        self.item = {"path": "clip.mp4", "head": "build", "reviewId": "revision", "sha256": hashlib.sha256(self.clip.read_bytes()).hexdigest()}
        self.changed = False
        case = self
        class Runtime:
            def state(self): return {"reviews": {"T01": [case.review]}, "artifacts": {"T01": [case.item]}}
            def require_review(self, state, task, revision):
                if case.changed: raise ValueError("task changed")
                return case.review
            def review_build_matches(self, review): return not case.changed
            def safe_path(self, path):
                result = (case.root / path).resolve()
                result.relative_to(case.root)
                return result
        self.runtime = Runtime()

    def test_matching_video_is_ready_without_changing_human_approval(self):
        self.assertTrue(ready.ready(self.runtime, "T01"))
        self.assertEqual(self.review["status"], "pending")

    def test_other_revision_and_build_are_not_ready(self):
        for field in ("head", "reviewId"):
            original = self.item[field]
            self.item[field] = "wrong"
            self.assertFalse(ready.ready(self.runtime, "T01"))
            self.item[field] = original

    def test_missing_changed_or_nonvideo_attachment_is_not_ready(self):
        self.clip.write_bytes(b"changed")
        self.assertFalse(ready.ready(self.runtime, "T01"))
        self.clip.unlink()
        self.assertFalse(ready.ready(self.runtime, "T01"))
        self.item["path"] = "image.png"
        self.assertFalse(ready.ready(self.runtime, "T01"))

    def test_changed_task_or_decided_review_cannot_be_reused(self):
        self.changed = True
        self.assertFalse(ready.ready(self.runtime, "T01"))
        self.changed = False
        self.review["status"] = "approved"
        self.assertFalse(ready.ready(self.runtime, "T01"))


if __name__ == "__main__": unittest.main()
