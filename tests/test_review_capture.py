import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_reviewmedia as fixtures

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("capture_test", ROOT / "template/relay-capture.py")
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)
reader = fixtures.appapi.task_reader()


class CaptureWork(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ReviewMediaTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root, self.task = self.fixture.root, self.fixture.task
        self.helper = self.root / "record.py"
        self.helper.write_text("""import json, os
from pathlib import Path
p=Path(os.environ['RELAY_REVIEW_OUTPUT'])
(p/'clip.mp4').write_bytes(b'fixture-media')
manifest={'task':os.environ['RELAY_REVIEW_TASK'],'build':os.environ['RELAY_REVIEW_BUILD'],
          'revision':os.environ['RELAY_REVIEW_REVISION'],'path':'clip.mp4','note':'Check the task workflow'}
(p/'capture.json').write_text(json.dumps(manifest))
""")
        self.task.write_text(self.task.read_text() + "Review capture: " + json.dumps([sys.executable, "record.py"]) + "\n")
        self.fixture.git("add", ".")
        self.fixture.git("commit", "-qm", "capture setup")
        self.review = self.fixture.queue_review("Check this workflow.")
        self.runtime = fixtures.appapi.runtime_for(self.root)

    def run_capture(self):
        with patch.object(capture, "probe", return_value={"durationSeconds": 2.0, "hasAudio": True}):
            return capture.capture(self.runtime, "T01")

    def test_capture_runs_and_attaches_to_exact_build_and_revision(self):
        result = self.run_capture()
        self.assertEqual(result["status"], "ready")
        state = self.runtime.state()
        clip = reader.review_clip(self.root, "T01", state)
        self.assertEqual(clip["reviewId"], self.review["id"])
        self.assertEqual(clip["head"], self.review["build"])
        self.assertTrue(clip["media"]["hasAudio"])
        self.assertIn("[ ] HUMAN:", self.task.read_text())
        self.assertEqual(reader.pick(self.root), "NO_TASKS")
        with patch.object(capture, "probe", side_effect=AssertionError("must reuse current clip")):
            self.assertEqual(capture.capture(self.runtime, "T01")["status"], "ready")

    def test_no_clip_keeps_task_eligible_and_hides_manual_recording(self):
        self.assertEqual(reader.pick(self.root), "T01")
        self.assertTrue(fixtures.appapi.list_tasks(self.root)[0]["capturePending"])
        page = fixtures.digest.page(self.root)
        self.assertIn("No clip for this build yet", page)
        self.assertNotIn("Record workflow", page)
        self.assertNotIn('type="file"', page)
        self.assertIn('data-a="approve"', page)                       # the owner can still decide: the page asks "Approve anyway?" when no clip is tied to the build
        self.assertIn('data-tied="0"', page)
        self.assertFalse(fixtures.appapi.decide_review(self.root, "T01", self.review["id"], "approve")["ok"])    # the API default still refuses without the owner's anyway

    def test_broken_capture_stays_automatic_work(self):
        self.helper.write_text("raise SystemExit(1)\n")
        self.fixture.git("add", ".")
        self.fixture.git("commit", "-qm", "new broken capture")
        self.review = self.fixture.queue_review("Retry capturing this changed build.")
        result = self.run_capture()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(reader.pick(self.root), "T01")
        self.assertFalse(reader.review_clip(self.root, "T01", self.runtime.state()))

    def test_changed_build_is_rejected_before_running_capture(self):
        (self.root / "changed.py").write_text("changed=1\n")
        with patch.object(self.runtime, "review_build_matches", return_value=False):
            result = self.run_capture()
        self.assertEqual(result["status"], "failed")
        self.assertIn("Checkout differs", result["reason"])

    def test_wrong_manifest_build_is_rejected(self):
        self.helper.write_text(self.helper.read_text().replace("'path':'clip.mp4'", "'path':'clip.mp4','build':'wrong'"))
        self.fixture.git("add", ".")
        self.fixture.git("commit", "-qm", "wrong manifest")
        self.fixture.queue_review("Capture this build.")
        result = self.run_capture()
        self.assertEqual(result["status"], "failed")
        self.assertIn("does not match", result["reason"])

    def test_tampered_clip_returns_to_automatic_work(self):
        self.run_capture()
        item = reader.review_clip(self.root, "T01", self.runtime.state())
        (self.root / item["path"]).write_bytes(b"changed")
        self.assertIsNone(reader.review_clip(self.root, "T01", self.runtime.state()))
        self.assertEqual(reader.pick(self.root), "T01")

    def test_missing_capture_command_is_reported_as_automatic_repair(self):
        self.task.write_text("\n".join(line for line in self.task.read_text().splitlines() if not line.startswith("Review capture:")) + "\n")
        self.fixture.queue_review("Prepare the missing capture workflow.")
        result = self.run_capture()
        self.assertEqual(result["status"], "failed")
        self.assertIn("AI must add", result["reason"])
        self.assertEqual(reader.pick(self.root), "T01")

    def test_capture_cannot_attach_a_file_outside_its_output_directory(self):
        self.helper.write_text(self.helper.read_text().replace("'path':'clip.mp4'", "'path':'../outside.mp4'"))
        self.fixture.git("add", ".")
        self.fixture.git("commit", "-qm", "bad capture path")
        self.fixture.queue_review("Test capture output isolation.")
        self.assertEqual(self.run_capture()["status"], "failed")
        self.assertIsNone(reader.review_clip(self.root, "T01", self.runtime.state()))

    def test_capture_failure_timeout_is_retained_for_repair(self):
        with patch.object(capture, "run_command", side_effect=capture.subprocess.TimeoutExpired("record.py", 180)):
            result = self.run_capture()
        self.assertEqual(result["status"], "failed")
        self.assertIn("TimeoutExpired", result["reason"])
        self.assertEqual(reader.pick(self.root), "T01")

    def test_review_version_changes_when_a_clip_arrives_or_changes(self):
        before = fixtures.digest.version(self.root)
        self.run_capture()
        after = fixtures.digest.version(self.root)
        self.assertNotEqual(before, after)
        clip = reader.review_clip(self.root, "T01", self.runtime.state())
        (self.root / clip["path"]).write_bytes(b"changed")
        self.assertNotEqual(after, fixtures.digest.version(self.root))


if __name__ == "__main__":
    unittest.main()
