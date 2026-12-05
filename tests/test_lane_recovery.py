"""Parallel lanes that a crash, a restart or a usage stop left behind: what the relay keeps, reuses, or asks the person about.
The real relay-files.sh and relay-parallel.sh in a real git repository, with mocked AI command-line tools (the harness of test_parallel_run)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

import test_parallel_run as base

ROOT = base.ROOT
sys.path.insert(0, str(ROOT / "template"))
BUILDER = base.BUILDER.replace('''if [ "${!mode_var:-ok}" = limit ]''', '''[ -f "src_$id.py" ] && cp "src_$id.py" "$MOCK_ROOT/saw-$id.txt"
if [ "${!mode_var:-ok}" = limit ]''')
assert "saw-" in BUILDER


class LaneRecovery(unittest.TestCase):
    for _name in ("git", "commit_relay_scripts", "set_test_command", "settings", "run_relay", "subjects", "roles", "times", "lane_leftovers", "task_text"):
        locals()[_name] = getattr(base.ParallelRun, _name)
    del _name

    def setUp(self):
        base.ParallelRun.setUp(self)
        for tool in ("codex", "copilot", "opencode"):
            (self.mock / tool).write_text(BUILDER, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "ready", "--allow-empty")

    def runtime(self, *args):
        done = subprocess.run([sys.executable, "relay-runtime.py", *args], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout.strip()

    def lane(self, ident, provider="codex", built=True):
        """What a run that was killed leaves: the lane's worktree and branch, its record, and (when the build had finished) the builder's files."""
        branch = "agent-run-lane-" + ident
        folder = Path(str(self.root) + "-lanes") / ident
        folder.parent.mkdir(exist_ok=True)
        self.git("worktree", "add", "-q", "-b", branch, str(folder), "HEAD")
        self.runtime("lane-start", ident, provider, branch, str(folder), self.git("rev-parse", "HEAD"))
        (folder / ("src_%s.py" % ident)).write_text("built by %s\n" % provider)
        if built:
            (folder / "relay-commit.txt").write_text("%s: built by %s\nFILES:\nsrc_%s.py\n" % (ident, provider, ident))
            (folder / "relay-builder.identity").write_text("%s|gpt-test\n" % provider)
            self.runtime("lane-built", ident)
        return folder

    def builder_ran(self, ident):
        path = self.mock / "times.txt"
        return path.exists() and (" %s start" % ident) in path.read_text()

    def record(self, ident):
        return json.loads((self.root / ".relay" / "lanes" / (ident + ".json")).read_text())

    def test_a_finished_build_that_was_not_touched_is_merged_and_reviewed_without_a_builder(self):
        folder = self.lane("T01")
        result = self.run_relay()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("T01: its finished codex build survived the interruption unchanged", result.stdout + (self.root / "relay.log").read_text())
        self.assertFalse(self.builder_ran("T01"))
        self.assertIn("relay: merge T01 (codex build)", self.subjects())
        self.assertEqual((self.root / "src_T01.py").read_text().strip(), "built by codex")
        self.assertEqual(self.roles().count("reviewer"), 1)
        self.assertIn("[x] AUTO", self.task_text("T01"))
        self.assertEqual(self.lane_leftovers(), ([], []))
        self.assertFalse(folder.exists())
        self.assertFalse((self.root / ".relay" / "lanes" / "T01.json").exists())

    def test_files_changed_after_the_build_was_recorded_wait_for_the_person_and_no_builder_writes_to_the_lane(self):
        folder = self.lane("T01")
        (folder / "src_T01.py").write_text("edited by hand after the crash\n")
        (folder / "extra.txt").write_text("new\n")
        result = self.run_relay()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        log = (self.root / "relay.log").read_text()
        self.assertIn("T01: files in its lane changed after the build was recorded", log)
        self.assertFalse(self.builder_ran("T01"))
        self.assertNotIn("relay: merge T01 (codex build)", self.subjects())
        self.assertEqual((folder / "src_T01.py").read_text(), "edited by hand after the crash\n")      # the edits are untouched
        decision = self.record("T01")["decision"]
        self.assertTrue(decision["needed"])
        self.assertEqual(decision["changed"], ["extra.txt", "src_T01.py"])
        self.assertTrue(any("files changed after its build was recorded" in e["message"] for e in json.loads((self.root / ".relay/state.json").read_text())["events"]))
        lanes = json.loads(self.runtime("lanes"))
        self.assertEqual(lanes[0]["lane"], "T01")
        self.assertTrue(lanes[0]["decision"]["needed"])
        self.assertIn("[ ] AUTO", self.task_text("T01"))

    def test_keeping_the_changes_merges_them_and_discarding_removes_the_lane(self):
        folder = self.lane("T01")
        (folder / "src_T01.py").write_text("edited by hand after the crash\n")
        self.run_relay()
        request = json.loads((self.root / "relay-requests" / "lane-T01.json").read_text())
        self.assertEqual((request["type"], request["status"], request["task"], request["files"]), ("lane-changes", "pending", "T01", ["src_T01.py"]))
        self.assertTrue(base.appapi.decide_request(self.root, "lane-T01", "approve")["ok"])          # Accept in the app
        result = self.run_relay()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("relay: merge T01 (codex build)", self.subjects())
        self.assertEqual((self.root / "src_T01.py").read_text(), "edited by hand after the crash\n")
        self.assertFalse(self.builder_ran("T01"))
        second = self.lane("T02", "copilot")
        (second / "src_T02.py").write_text("something else\n")
        self.run_relay()
        self.assertTrue(self.record("T02")["decision"]["needed"])
        self.assertTrue(base.appapi.decide_request(self.root, "lane-T02", "deny")["ok"])             # Deny in the app
        self.run_relay()
        self.assertFalse(second.exists())
        self.assertFalse((self.root / ".relay" / "lanes" / "T02.json").exists())
        discarded = self.root / "src_T02.py"
        self.assertTrue(not discarded.exists() or discarded.read_text() != "something else\n")      # what was discarded never reached the project

    def test_an_interrupted_build_keeps_its_edits_for_the_next_builder(self):
        folder = self.lane("T01", built=False)
        result = self.run_relay()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("T01: its codex build was interrupted; the unfinished edits are kept for the next builder", (self.root / "relay.log").read_text())
        self.assertTrue((self.mock / "saw-T01.txt").exists(), "the next builder did not start from the interrupted edits")
        self.assertEqual((self.mock / "saw-T01.txt").read_text().strip(), "built by codex")
        self.assertTrue(self.builder_ran("T01"))
        self.assertFalse(folder.exists())

    def test_a_lane_that_is_already_merged_or_gone_is_simply_cleaned_up(self):
        folder = self.lane("T01")
        self.git("add", "-A", cwd=folder)
        self.git("-c", "user.name=T", "-c", "user.email=t@l", "commit", "-qm", "built", cwd=folder)
        self.git("merge", "--no-ff", "-q", "-m", "merge lane", "agent-run-lane-T01")
        gone = self.lane("T02", "copilot", built=False)
        subprocess.run(["git", "-C", str(self.root), "worktree", "remove", "--force", str(gone)], check=True, capture_output=True)
        self.git("branch", "-D", "agent-run-lane-T02")
        self.run_relay()
        self.assertEqual(self.lane_leftovers(), ([], []))
        self.assertEqual(sorted(p.name for p in (self.root / ".relay" / "lanes").glob("*.json")), [])

    def test_a_task_with_a_finished_or_waiting_lane_is_not_picked_again(self):
        sys.path.insert(0, str(ROOT / "template"))
        import importlib.util
        spec = importlib.util.spec_from_file_location("relay_pick_fixture", ROOT / "template" / "relay-pick.py")
        pick = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pick)
        self.lane("T01")
        self.assertEqual(pick.waiting_lanes(self.root), {"T01"})
        self.assertIn("T01", pick.parked(self.root))
        self.runtime("lane-forget", "T01")
        self.assertEqual(pick.waiting_lanes(self.root), set())


if __name__ == "__main__":
    unittest.main()
