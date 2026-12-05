import contextlib
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "integrations/project_x"


def load(name):
    spec = importlib.util.spec_from_file_location(name, INTEGRATION / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CustomCaptureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "tasks").mkdir()
        (self.root / "tasks/T01.md").write_text("- [ ] HUMAN: Watch the action\n")
        (self.root / "PLAYTEST_QUEUE.md").write_text("T01 — Trial — Watch the action\n", encoding="utf-8")
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        (self.scripts / "trial.json").write_text("{}")
        self.ready = load("relay_review_ready")
        self.document = {"task": "T01", "question": "Watch the action", "events": [{"at": 1}]}
        self.record_count = 0
        recorder = SimpleNamespace(ROOT=self.root, SCRIPT_ROOT=self.scripts,
                                   load_scenario=lambda _: self.document, record_one=self.record_clip,
                                   resolve_binary=lambda explicit, name: explicit or name)
        with patch.dict(sys.modules, {"record_review_video": recorder, "relay_review_ready": self.ready}):
            self.capture = load("relay_review_clip")
        self.review = {"id": "old", "number": 1, "build": "build", "codeHash": "code", "status": "pending",
                       "taskHash": self.digest(self.root / "tasks/T01.md")}
        self.state = {"reviews": {"T01": [self.review]}, "artifacts": {}}
        case = self
        class LegacyRuntime:
            root = case.root
            def lock(self): return contextlib.nullcontext()
            def state(self): return case.state
            def save(self, state): case.state = state
            def code_fingerprint(self): return "code"
            def safe_path(self, path, extensions=True):
                result = (self.root / path).resolve()
                result.relative_to(self.root)
                return result
        self.runtime = LegacyRuntime()
        self.module = SimpleNamespace(Runtime=lambda _: self.runtime, digest=self.digest, git=lambda *_: "build")
        self.enterContext(patch.object(self.ready.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="")))
        self.enterContext(patch.object(self.capture, "probe_video", return_value={"durationSeconds": 3.5, "hasAudio": True}))

    @staticmethod
    def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()

    def record_clip(self, scenario, camera, output, *args, **kwargs):
        self.record_count += 1
        output.mkdir(parents=True)
        clip = output / "clip.mp4"
        clip.write_bytes(b"new recorded fixture")
        return clip

    def test_stale_same_commit_review_gets_new_revision_and_keeps_feedback(self):
        self.review.update(codeHash="old code", feedback="Keep this feedback")
        self.assertTrue(self.capture.publish("T01", "godot", self.module))
        latest = self.state["reviews"]["T01"][-1]
        self.assertEqual(latest["number"], 2)
        self.assertEqual(self.review["status"], "superseded")
        self.assertEqual(self.review["feedback"], "Keep this feedback")
        self.assertEqual(latest["status"], "pending")
        self.assertTrue(self.state["artifacts"]["T01"][-1]["media"]["hasAudio"])
        self.assertIn("[ ] HUMAN", (self.root / "tasks/T01.md").read_text())

    def test_corrupt_cached_video_is_recaptured_for_same_revision(self):
        corrupt = self.root / "broken.mp4"
        corrupt.write_bytes(b"not video")
        self.state["artifacts"]["T01"] = [{"path": "broken.mp4", "reviewId": "old", "head": "build", "sha256": self.digest(corrupt)}]
        with patch.object(self.ready, "probe_video", side_effect=ValueError("invalid video")):
            self.assertTrue(self.capture.publish("T01", "godot", self.module))
        self.assertEqual(self.record_count, 1)
        self.assertEqual(len(self.state["reviews"]["T01"]), 1)
        self.assertEqual(self.state["artifacts"]["T01"][-1]["reviewId"], "old")

    def test_missing_scenario_remains_failed_capture_instead_of_success(self):
        self.document["task"] = "T02"
        self.assertFalse(self.capture.publish("T01", "godot", self.module))
        self.assertEqual(self.state["reviews"]["T01"][-1]["capture"]["status"], "failed")
        self.assertFalse(self.state["artifacts"].get("T01"))

    def test_existing_local_scenario_is_found_without_asking_owner_to_record(self):
        local = self.root / ".relay/review-scenarios"
        local.mkdir(parents=True)
        scenario = local / "t01.json"
        scenario.write_text("{}")
        def document(path):
            return {**self.document, "task": "T01" if path == scenario else "T02"}
        with patch.object(self.capture, "load_scenario", side_effect=document):
            self.assertTrue(self.capture.publish("T01", "godot", self.module))
        self.assertEqual(self.record_count, 1)

    def test_retry_pending_includes_reviews_from_previous_builds(self):
        self.review["build"] = "previous"
        with patch.object(sys, "argv", ["relay_review_clip.py", "--retry-pending"]), \
                patch.object(self.capture, "load_runtime", return_value=self.module), \
                patch.object(self.capture, "publish", return_value=False) as publish:
            self.assertEqual(self.capture.main(), 1)
        publish.assert_called_once_with("T01", None, self.module)


if __name__ == "__main__": unittest.main()
