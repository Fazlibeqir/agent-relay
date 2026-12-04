import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import appapi
import council


class PlanHandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "game"
        self.source.mkdir()
        self.board = self.root / "app-board"
        (self.board / "tasks").mkdir(parents=True)
        (self.board / "relay-files.sh").write_text("# fixture\n")
        (self.board / "relay.project.json").write_text("{}")
        for replacement in (patch.object(appapi, "APPDATA", self.root / "appdata"),
                            patch.object(appapi, "relay_running", return_value=False),
                            patch.object(appapi, "_commit", return_value=SimpleNamespace(returncode=0))):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.rid = "20261204-120000-abcd"
        self.folder = council._runs_root(self.source) / self.rid
        (self.folder / "rounds/1").mkdir(parents=True)
        self.draft = self.folder / "rounds/1/draft.md"
        self.draft.write_text("# App improvements\n## Milestones\n### M1: Fix counts\nTest counts.\n### M2: Keep drafts\nTest polling.\n", encoding="utf-8")
        self.run = {"id": self.rid, "dir": str(self.folder), "state": "done", "kind": "plan",
                    "goal": "Improve the app", "final": "rounds/1/draft.md"}
        (self.folder / "run.json").write_text(json.dumps(self.run), encoding="utf-8")
        council.RUNS.pop(self.rid, None)

    def transfer(self):
        preview = council.transfer_plan(self.source, self.rid)
        return council.transfer_plan(self.source, self.rid, str(self.board), preview["revision"])

    def test_preview_does_not_enqueue_or_write_a_destination(self):
        preview = council.transfer_plan(self.source, self.rid)
        self.assertTrue(preview["ok"])
        self.assertFalse(preview["localBoard"])
        self.assertEqual(list((self.board / "tasks").iterdir()), [])
        self.assertEqual(council.public(self.run)["taskTransfers"], [])

    def test_import_survives_restart_and_keeps_human_review_open(self):
        result = self.transfer()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["added"], ["T01", "T02"])
        run = council.load(self.source, self.rid)
        transfer = council.public(run)["taskTransfers"][0]
        self.assertEqual(transfer["path"], str(self.board.resolve()))
        self.assertEqual(transfer["tasks"], ["T01", "T02"])
        self.assertTrue(transfer["currentDraft"])
        self.assertEqual(council.list_runs(self.source)["runs"][0]["taskTransfers"], [transfer])
        for task in transfer["tasks"]:
            self.assertIn("- [ ] HUMAN:", (self.board / "tasks" / f"{task}.md").read_text())

    def test_repeated_import_keeps_one_destination_and_no_duplicate_tasks(self):
        self.transfer()
        again = self.transfer()
        self.assertEqual(again["added"], [])
        self.assertEqual(again["existing"], ["T01", "T02"])
        self.assertEqual(len(again["taskTransfers"]), 1)
        self.assertEqual(len(list((self.board / "tasks").glob("T*.md"))), 2)

    def test_changed_plan_does_not_claim_old_tasks_contain_the_new_draft(self):
        self.transfer()
        self.draft.write_text(self.draft.read_text() + "Changed acceptance criteria.\n")
        again = self.transfer()
        self.assertEqual(again["added"], [])
        self.assertFalse(again["taskTransfers"][0]["currentDraft"])
        self.assertEqual(len(again["taskTransfers"]), 1)

    def test_partial_failure_preserves_the_destination_of_saved_tasks(self):
        real_add = appapi.add_task
        calls = []

        def add(*args):
            calls.append(args)
            return real_add(*args) if len(calls) == 1 else {"ok": False, "error": "fixture failure"}

        with patch.object(appapi, "add_task", side_effect=add):
            result = self.transfer()
        self.assertFalse(result["ok"])
        self.assertEqual(result["taskTransfers"][0]["tasks"], ["T01"])

    def test_unavailable_or_corrupt_link_is_not_reported_as_a_transfer(self):
        (self.folder / "task-transfers.json").write_text('{"bad": true}')
        self.assertEqual(council.public(self.run)["taskTransfers"], [])

    def test_destination_record_failure_reports_saved_tasks_without_losing_them(self):
        with patch.object(council, "record_task_transfer", side_effect=OSError("read only")):
            result = self.transfer()
        self.assertTrue(result["ok"])
        self.assertEqual(result["added"], ["T01", "T02"])
        self.assertIn("link could not be saved", result["warnings"][0])
        self.assertEqual(len(list((self.board / "tasks").glob("T*.md"))), 2)

    def test_legacy_tasks_never_claim_to_match_an_unknown_draft(self):
        council.record_task_transfer(self.run, self.board, "", [], existing=["T07"])
        self.run["final"] = None
        self.assertFalse(council.public(self.run)["taskTransfers"][0]["currentDraft"])


if __name__ == "__main__":
    unittest.main()
