import codecs
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import appapi
import harness


TASK_BYTES = "https://app.notion.com/p/example/task\r\nT62 — Preview\r\n[ ] HUMAN: Playtest\r\n".encode()


class HarnessTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        self.project = root / "project"
        self.project.mkdir()
        (self.project / "relay.sh").touch()
        self.snapshot = self.project / "CURRENT_TASK.md"
        for mock in (
            patch.object(appapi, "APPDATA", root / "appdata"),
            patch.object(appapi, "relay_tree", return_value=([], [])),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def test_comparison_is_read_only_and_repairs_only_the_marker(self):
        original = codecs.BOM_UTF8 + TASK_BYTES
        self.snapshot.write_bytes(original)
        report = harness.compare(self.project)
        self.assertEqual(report["status"], "repair-available")
        self.assertFalse(report["baselinePassed"])
        self.assertTrue(report["candidatePassed"])
        self.assertEqual(self.snapshot.read_bytes(), original)
        self.assertIsNone(report["lesson"])

        result = harness.repair(self.project, report["beforeSha256"])
        self.assertTrue(result["ok"])
        self.assertEqual(self.snapshot.read_bytes(), TASK_BYTES)
        saved = harness.compare(self.project)
        self.assertEqual(saved["status"], "valid")
        self.assertTrue(saved["baselinePassed"])
        self.assertEqual(saved["lesson"]["task"], "T62")
        self.assertEqual(saved["lesson"]["beforeSha256"], report["beforeSha256"])
        self.assertEqual(saved["lesson"]["afterSha256"], report["afterSha256"])
        self.assertNotIn("notion.com", json.dumps(saved["lesson"]))
        self.assertFalse((self.project / ".relay.lock").exists())

    def test_invalid_missing_and_unsupported_inputs_have_no_repair(self):
        self.assertEqual(harness.compare(self.project)["status"], "no-task")
        for data, status in (
            (b"NO_TASKS\r\n", "no-task"),
            (codecs.BOM_UTF8 + b"https://example.com/no\r\nT1 Task", "unresolved"),
            (codecs.BOM_UTF8 + b"https://notion.so/yes\r\nNo task", "unresolved"),
            (codecs.BOM_UTF8 + b"\xff", "unresolved"),
        ):
            with self.subTest(data=data):
                self.snapshot.write_bytes(data)
                self.assertEqual(harness.compare(self.project)["status"], status)
        (self.project / "relay.sh").unlink()
        self.assertEqual(harness.compare(self.project)["status"], "unsupported")

    def test_local_handoff_requires_the_matching_project_task(self):
        (self.project / "relay.sh").unlink()
        (self.project / "relay-files.sh").touch()
        (self.project / "relay.project.json").write_text("{}")
        tasks = self.project / "tasks"
        tasks.mkdir()
        self.snapshot.write_bytes(codecs.BOM_UTF8 + b"tasks/T62.md\nT62 Preview\n")
        self.assertEqual(harness.compare(self.project)["status"], "unresolved")
        (tasks / "T62.md").touch()
        report = harness.compare(self.project)
        self.assertEqual(report["status"], "repair-available")
        self.assertTrue(harness.repair(self.project, report["beforeSha256"])["ok"])
        self.assertEqual(self.snapshot.read_bytes(), b"tasks/T62.md\nT62 Preview\n")

    def test_repair_rejects_changed_snapshot_or_active_worker(self):
        self.snapshot.write_bytes(codecs.BOM_UTF8 + TASK_BYTES)
        before = harness.compare(self.project)["beforeSha256"]
        changed = self.snapshot.read_bytes() + b"changed"
        self.snapshot.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "changed"):
            harness.repair(self.project, before)
        self.assertEqual(self.snapshot.read_bytes(), changed)
        self.assertFalse((self.project / ".relay.lock").exists())

        lock = self.project / ".relay.lock"
        lock.mkdir()
        with self.assertRaisesRegex(ValueError, "Stop Relay"):
            harness.repair(self.project, harness.compare(self.project)["beforeSha256"])
        self.assertTrue(lock.is_dir())

    def test_repair_preserves_pending_checkpoint(self):
        self.snapshot.write_bytes(codecs.BOM_UTF8 + TASK_BYTES)
        runtime = appapi.runtime_for(self.project)
        state = runtime.state()
        state["phase"] = "reviewing"
        runtime.save(state)
        with self.assertRaisesRegex(ValueError, "in-progress checkpoint"):
            harness.repair(self.project, harness.compare(self.project)["beforeSha256"])
        self.assertEqual(self.snapshot.read_bytes(), codecs.BOM_UTF8 + TASK_BYTES)
        self.assertEqual(runtime.state()["phase"], "reviewing")
