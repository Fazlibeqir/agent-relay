import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("project_x_review_ready", ROOT / "integrations/project_x/relay_review_ready.py")
ready = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ready)
PROBE_VIDEO = ready.probe_video


class ProjectReviewReady(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.clip = self.root / "clip.mp4"
        self.clip.write_bytes(b"registered fixture clip")
        (self.root / "tasks").mkdir()
        self.task = self.root / "tasks/T01.md"
        self.task.write_text("- [ ] HUMAN: Review the clip\n")
        self.review = {"id": "revision", "status": "pending", "build": "build", "codeHash": "code",
                       "taskHash": hashlib.sha256(self.task.read_bytes()).hexdigest()}
        self.item = {"path": "clip.mp4", "head": "build", "reviewId": "revision", "sha256": hashlib.sha256(self.clip.read_bytes()).hexdigest()}
        self.changed = False
        case = self
        class Runtime:
            root = case.root
            def state(self): return {"reviews": {"T01": [case.review]}, "artifacts": {"T01": [case.item]}}
            def code_fingerprint(self): return "changed" if case.changed else "code"
            def safe_path(self, path, extensions=True):
                result = (case.root / path).resolve()
                result.relative_to(case.root)
                return result
        self.runtime = Runtime()
        self.git = self.enterContext(patch.object(ready.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="")))
        self.probe = self.enterContext(patch.object(ready, "probe_video", return_value={"durationSeconds": 2, "hasAudio": True}))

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

    def test_changed_task_or_committed_code_is_not_current(self):
        self.task.write_text("changed task")
        self.assertFalse(ready.ready(self.runtime, "T01"))
        self.review["taskHash"] = hashlib.sha256(self.task.read_bytes()).hexdigest()
        self.git.return_value.stdout = "game/changed.gd\n"
        self.assertFalse(ready.ready(self.runtime, "T01"))
        self.git.return_value = SimpleNamespace(returncode=128, stdout="")
        self.assertFalse(ready.ready(self.runtime, "T01"))

    def test_corrupt_video_and_missing_ffprobe_are_not_ready(self):
        for error in (ValueError("bad video"), FileNotFoundError("ffprobe"), subprocess.TimeoutExpired("ffprobe", 30)):
            self.probe.side_effect = error
            self.assertFalse(ready.ready(self.runtime, "T01"))

    def test_probe_reports_real_audio_presence_and_rejects_invalid_duration(self):
        streams = [{"codec_type": "video", "width": 1280, "height": 720}]
        data = {"format": {"duration": "2"}, "streams": streams}
        self.git.return_value.stdout = json.dumps(data)
        self.assertFalse(PROBE_VIDEO(self.clip)["hasAudio"])
        streams.append({"codec_type": "audio"})
        self.git.return_value.stdout = json.dumps(data)
        self.assertTrue(PROBE_VIDEO(self.clip)["hasAudio"])
        for duration in ("nan", "inf", "0", "181"):
            data["format"]["duration"] = duration
            self.git.return_value.stdout = json.dumps(data)
            with self.assertRaises(ValueError): PROBE_VIDEO(self.clip)
        self.assertIs(self.git.call_args.kwargs["stdin"], subprocess.DEVNULL)


if __name__ == "__main__": unittest.main()
