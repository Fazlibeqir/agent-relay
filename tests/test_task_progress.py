import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi
import digest

spec = importlib.util.spec_from_file_location("progress_test_picker", ROOT / "template/relay-pick.py")
picker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(picker)


class TaskProgress(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "tasks").mkdir()

    def task(self, text, ident="T01"):
        path = self.root / "tasks" / (ident + ".md")
        path.write_text(text, encoding="utf-8")
        return path

    def test_open_auto_gate_overrides_a_false_done_claim(self):
        progress = picker.task_progress("# T01\nStatus: Done | Completion: 100%\n- [x] AUTO: First\n- [ ] AUTO: Second\n- [ ] HUMAN: Review\n")
        self.assertEqual(progress["completion"], 33)
        self.assertEqual(progress["state"], "todo")
        self.assertEqual(progress["open_auto"], 1)

    def test_only_human_work_waits_and_auto_only_can_reach_100(self):
        progress = picker.task_progress("# T01\n- [x] AUTO: Test\n- [ ] HUMAN: Review\n")
        self.assertEqual((progress["completion"], progress["state"]), (50, "owner"))
        progress = picker.task_progress("# T01\n- [x] AUTO: Test\n")
        self.assertEqual((progress["completion"], progress["state"]), (100, "done"))

    def test_rounding_never_calls_unfinished_work_100_percent(self):
        progress = picker.task_progress("# T01\n" + "- [x] AUTO: Done\n" * 200 + "- [ ] HUMAN: Review\n")
        self.assertEqual((progress["completion"], progress["state"]), (99, "owner"))

    def test_external_status_after_followup_notes_and_bold_percent_are_read(self):
        text = "# T01\n\nFollow-up starts at 0%.\n\nMilestone: M0\nDependencies: none\n\nStatus: In progress | Completion: **80% (4/5 gates)**\n## Evidence\n"
        progress = picker.task_progress(text, reported=True)
        self.assertEqual(progress["completion"], 80)
        self.assertEqual(progress["state"], "todo")
        self.assertEqual(progress["progressSource"], "reported")

    def test_reported_done_without_checklist_is_100_not_zero(self):
        progress = picker.task_progress("# T02\nStatus: Done; acceptance verified.\n## Evidence\n", reported=True)
        self.assertEqual((progress["completion"], progress["state"]), (100, "done"))
        self.assertEqual(progress["progressSource"], "reported_status")

    def test_optional_signoff_flags_are_not_acceptance_gates(self):
        progress = picker.task_progress("# T01\nStatus: Done | Completion: 100% (3/3 technical gates)\n- [ ] Human signoff required\n- [ ] Human signed off\n- [x] First\n- [x] Second\n- [x] Third\n", reported=True)
        self.assertEqual((progress["completion"], progress["gatesDone"], progress["gates"]), (100, 3, 3))

    def test_required_human_signoff_cannot_be_claimed_as_done(self):
        progress = picker.task_progress("# T01\nStatus: Done | Completion: 100%\n- [x] Human signoff required\n- [ ] Human signed off\n- [x] AUTO: Test\n", reported=True)
        self.assertEqual(progress["state"], "owner")
        self.assertIsNone(progress["completion"])
        self.assertIn("sign-off", progress["progressWarning"])

    def test_missing_and_invalid_progress_are_unknown_not_invented(self):
        self.assertIsNone(picker.task_progress("# T01\nStatus: In progress\n")["completion"])
        for value in ("101", "-1", "NaN", "Infinity"):
            with self.subTest(value=value):
                progress = picker.task_progress(f"# T01\nStatus: Done | Completion: {value}%\n", reported=True)
                self.assertIsNone(progress["completion"])
                self.assertNotEqual(progress["state"], "done")

    def test_review_guard_restores_human_gate_and_recalculates_status(self):
        path = self.task("# T01\nStatus: Done | Completion: 100%\n- [x] AUTO: Test\n- [x] HUMAN: Review\n")
        backup = self.root / "before.md"
        backup.write_text("# T01\n- [ ] AUTO: Test\n- [ ] HUMAN: Review\n")
        picker.guard(path, backup)
        self.assertIn("Completion: 50% (1/2 gates)", path.read_text())
        self.assertIn("- [ ] HUMAN: Review", path.read_text())
        self.assertEqual(picker.load(self.root)[0]["state"], "owner")

    def test_partial_work_stays_eligible_and_failure_notes_are_not_human_reviews(self):
        self.task("# T01\n- [x] AUTO: First\n- [ ] AUTO: Repair\n- [ ] HUMAN: Review\n")
        (self.root / "relay-files.sh").touch()
        (self.root / "relay.project.json").write_text("{}")
        (self.root / "PLAYTEST_QUEUE.md").write_text("T01 - repair - NEEDS OWNER: parallel build failed twice (tests failed)\n")
        self.assertEqual(picker.pick(self.root), "T01")
        queue = appapi.next_tasks(self.root)
        self.assertEqual(queue["next"][0]["id"], "T01")
        self.assertEqual(queue["waitingCount"], 0)
        (self.root / "PLAYTEST_QUEUE.md").write_text("T01 - review - NEEDS OWNER: approve the asset license\n")
        self.assertEqual(picker.pick(self.root), "NO_TASKS")

    def test_review_guard_preserves_owner_checks_too(self):
        path = self.task("# T01\n- [x] AUTO: Test\n- [x] OWNER: Review\n")
        backup = self.root / "before.md"
        backup.write_text("# T01\n- [ ] AUTO: Test\n- [ ] OWNER: Review\n")
        picker.guard(path, backup)
        self.assertIn("- [ ] OWNER: Review", path.read_text())
        self.assertEqual(picker.load(self.root)[0]["completion"], 50)

    def test_app_and_picker_share_the_same_standard_progress(self):
        self.task("# T01\nStatus: Done\n- [x] AUTO: First\n- [ ] AUTO: Repair\n- [ ] HUMAN: Review\n")
        displayed = appapi.list_tasks(self.root)[0]
        chosen = picker.load(self.root)[0]
        for field in ("completion", "state", "gates", "gatesDone"):
            self.assertEqual(displayed[field], chosen[field])

    def test_handoff_preserves_feedback_without_reusing_another_tasks_evidence(self):
        self.task("# T01\n- [x] AUTO: First\n- [ ] AUTO: Repair\n- [ ] HUMAN: Review\n")
        directory = self.root / ".relay"
        directory.mkdir()
        (directory / "state.json").write_text(json.dumps({"task": "T02", "evidence": {"head": "other-build"},
            "calls": [{"task": "T01", "role": "builder", "provider": "codex", "reportedModel": "model-one"},
                      {"task": "T02", "role": "builder", "provider": "other-provider"}],
            "reviews": {"T01": [{"number": 1, "status": "changes requested", "feedback": "Slow the camera down"}]}}))
        picker.pick(self.root)
        handoff = json.loads((directory / "handoffs/T01.json").read_text())
        self.assertIsNone(handoff["testedBuild"])
        self.assertEqual(handoff["attempts"][0]["reportedModel"], "model-one")
        self.assertEqual(len(handoff["attempts"]), 1)
        self.assertEqual(handoff["review"]["feedback"], "Slow the camera down")
        self.assertIn("Slow the camera down", (self.root / "CURRENT_TASK.md").read_text())

    def test_missing_progress_does_not_break_the_custom_review_page(self):
        self.task("# T01 - Review\nImplementation notes without acceptance records.\n")
        (self.root / "relay.sh").touch()
        (self.root / "PLAYTEST_QUEUE.md").write_text("T01 — Review — Inspect the workflow\n", encoding="utf-8")
        page = digest.page(self.root)
        self.assertIn("Progress not reported", page)
        self.assertNotIn("None%", page)

    def test_legacy_custom_review_without_a_clip_remains_automatic_work(self):
        self.task("# T01\nStatus: In progress | Completion: 50%\n")
        (self.root / "relay.sh").touch()
        (self.root / "PLAYTEST_QUEUE.md").write_text("T01 — Camera — Inspect the camera\n", encoding="utf-8")
        self.assertTrue(appapi.list_tasks(self.root)[0]["capturePending"])
        queue = appapi.next_tasks(self.root)
        self.assertEqual(queue["waitingCount"], 0)
        self.assertEqual(queue["next"][0]["id"], "T01")

    def test_automatic_retry_note_is_not_a_human_review_card(self):
        self.task("# T01\n- [ ] AUTO: Repair\n- [ ] HUMAN: Review\n")
        (self.root / "relay-files.sh").touch()
        (self.root / "relay.project.json").write_text("{}")
        (self.root / "PLAYTEST_QUEUE.md").write_text("T01 — Repair — AUTO RETRY: fix the failing tests\n", encoding="utf-8")
        self.assertEqual(digest.items(self.root), [])


if __name__ == "__main__":
    unittest.main()
