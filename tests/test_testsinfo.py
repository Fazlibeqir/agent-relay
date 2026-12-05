"""The Tests tab's data: read from the files a project leaves behind, never an error for a missing or damaged one."""
import json
import pathlib
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "dashboard"))
import testsinfo  # noqa: E402


class Project(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = pathlib.Path(self.temp.name)

    def write(self, rel, text):
        path = self.dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def timing(self, name, seconds, at, skipped=False, key="test"):
        return json.dumps({key: name, "seconds": seconds, "skipped": skipped, "at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at))})

    def test_no_project_and_an_empty_project_are_not_errors(self):
        self.assertEqual(testsinfo.tests_state(None), {"project": False})
        state = testsinfo.tests_state(self.dir)
        self.assertTrue(state["project"])
        self.assertFalse(state["hasData"])
        self.assertIsNone(state["lastPass"])
        self.assertEqual(state["slowest"], [])

    def test_the_latest_run_is_the_last_burst_of_timings_and_the_slow_ones_are_flagged(self):
        now = time.time()
        lines = [self.timing("old_test.gd", 99, now - 86400 * 2),
                 self.timing("a_test.gd", 3, now - 100), self.timing("b_test.gd", 12.5, now - 90), self.timing("c_test.gd", 0, now - 80, skipped=True),
                 self.timing("lint", 1.5, now - 70, key="check")]
        self.write("work/check-timings.jsonl", "\n".join(lines) + "\nnot json\n" + json.dumps({"test": "x"}) + "\n")
        state = testsinfo.tests_state(self.dir, now=now)
        run = state["latestRun"]
        self.assertEqual((run["count"], run["ran"], run["remembered"]), (4, 3, 1))
        self.assertEqual(state["slowest"][0], {"name": "b_test.gd", "seconds": 12.5, "slow": True, "test": True})
        self.assertNotIn("old_test.gd", [x["name"] for x in state["slowest"]])
        self.assertEqual(len(state["days"]), 2)

    def test_the_last_pass_the_flag_the_summary_and_the_cache_are_read(self):
        now = time.time()
        self.write(".relay/baseline.json", json.dumps({"key": "k", "at": now - 7200}))
        self.write(".relay/full-suite-needed", "2026-12-05 10:00:00")
        self.write("work/test-runs.json", json.dumps({"ok": True, "tests": 238, "ran": 7, "skipped": 231, "seconds": 9.5, "jobs": 3}))
        self.write("work/check-cache/godot-tests.json", json.dumps({"k1": {"test": "a"}, "k2": {"test": "b"}}))
        self.write("relay-tests.log", "one\n\nWindows Godot checks: PASS (238 test scripts)\n")
        state = testsinfo.tests_state(self.dir, now=now)
        self.assertAlmostEqual(state["lastPass"]["ago"], 7200, delta=2)
        self.assertTrue(state["fullSuiteNeeded"])
        self.assertIn("2026-12-05", state["fullSuiteReason"])
        self.assertEqual(state["godot"]["skipped"], 231)
        self.assertEqual(state["remembered"], 2)
        self.assertEqual(state["logTail"][-1], "Windows Godot checks: PASS (238 test scripts)")

    def test_damaged_files_are_skipped(self):
        self.write(".relay/baseline.json", "{broken")
        self.write("work/test-runs.json", "[1, 2]")
        self.write("work/check-cache/godot-tests.json", "nope")
        state = testsinfo.tests_state(self.dir)
        self.assertIsNone(state["lastPass"])
        self.assertIsNone(state["godot"])
        self.assertEqual(state["remembered"], 0)


if __name__ == "__main__":
    unittest.main()
