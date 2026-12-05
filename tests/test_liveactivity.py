"""The Overview's live view also shows the relay's own step, an AI plan being written and a test run from the Tests tab."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "dashboard"))
import liveactivity as live  # noqa: E402

NOW = 10_000.0
ROOT = "/appdata/plans/game"


def run(state="running", **extra):
    return dict({"dir": ROOT + "/abc", "state": state, "kind": "plan", "step": "round 1: the reviewers read the draft", "started": NOW - 90}, **extra)


class Activity(unittest.TestCase):
    def items(self, state=None, runs=(), tests=None):
        return live.activity("/p", state or {"alive": False}, NOW, list(runs), ROOT, tests or {"state": "none"})

    def test_nothing_going_on_shows_nothing(self):
        self.assertEqual(self.items(), [])

    def test_the_relays_own_step_shows_while_it_runs_and_not_when_it_is_stopped(self):
        state = {"alive": True, "phase": {"kind": "SUITE", "label": "Full test suite", "since": NOW - 200, "checks": {"done": 12, "total": 40, "label": "T88 guard"}}}
        item = self.items(state)[0]
        self.assertEqual((item["kind"], item["what"], item["on"]), ("relay", "Full test suite", True))
        self.assertIn("12 of 40", item["detail"])
        self.assertEqual(self.items({"alive": True, "phase": {"kind": "STOPPED", "label": "Relay stopped"}}), [])
        self.assertEqual(self.items({"alive": False, "phase": {"kind": "SUITE", "label": "x"}}), [])

    def test_a_relay_that_waits_for_a_limit_is_shown_as_waiting_not_working(self):
        item = self.items({"alive": True, "phase": {"kind": "LIMIT", "label": "Waiting to retry available AI tools", "since": NOW - 5}})[0]
        self.assertFalse(item["on"])
        self.assertEqual(item["outcome"], "waiting")

    def test_a_running_plan_shows_its_step_and_only_this_projects_plans_count(self):
        mine, other = run(), run(dir="/appdata/plans/another/abc")
        items = self.items(runs=[mine, other])
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]["kind"], items[0]["on"], items[0]["what"]), ("plan", True, "Planning with the AIs"))
        self.assertIn("reviewers read", items[0]["detail"])
        self.assertEqual(self.items(runs=[run(kind="ux")])[0]["what"], "Reviewing the app's design")

    def test_a_finished_plan_stays_for_a_few_minutes_with_its_outcome_then_goes(self):
        recent = self.items(runs=[run("failed", ended=NOW - 60, error="no AI answered")])[0]
        self.assertEqual((recent["on"], recent["outcome"], recent["detail"]), (False, "failed", "no AI answered"))
        self.assertEqual(self.items(runs=[run("done", ended=NOW - live.RECENT - 1)]), [])

    def test_a_test_run_shows_its_last_printed_line_but_not_the_command(self):
        status = {"state": "running", "label": "All tests", "startedAt": NOW - 30, "output": "$ python -m pytest\n..\nchecking beta part\n"}
        item = self.items(tests=status)[0]
        self.assertEqual((item["kind"], item["on"], item["detail"]), ("tests", True, "checking beta part"))
        done = {"state": "failed", "label": "All tests", "startedAt": NOW - 90, "endedAt": NOW - 10, "output": "1 failed"}
        self.assertEqual(self.items(tests=done)[0]["outcome"], "failed")
        self.assertEqual(self.items(tests=dict(done, endedAt=NOW - live.RECENT - 5)), [])

    def test_storage_work_shows_while_it_runs_and_for_a_few_minutes_after(self):
        def items(info):
            return live.activity("/p", {"alive": False}, NOW, [], ROOT, {"state": "none"}, info)
        working = items({"what": "Looking for old files", "on": True, "since": NOW - 4})
        self.assertEqual((working[0]["kind"], working[0]["on"], working[0]["what"]), ("storage", True, "Looking for old files"))
        done = items({"what": "Clearing leftovers", "on": False, "outcome": "done", "detail": "3.2 GB freed", "since": NOW - 30, "endedAt": NOW - 20})
        self.assertEqual((done[0]["outcome"], done[0]["detail"]), ("done", "3.2 GB freed"))
        self.assertEqual(items({"what": "x", "on": False, "outcome": "done", "endedAt": NOW - live.RECENT - 1}), [])

    def test_all_three_can_show_at_once_in_a_fixed_order(self):
        state = {"alive": True, "phase": {"kind": "BUILD", "label": "Building", "since": NOW - 60}}
        kinds = [x["kind"] for x in self.items(state, [run()], {"state": "running", "label": "All tests", "startedAt": NOW - 5, "output": ""})]
        self.assertEqual(kinds, ["relay", "plan", "tests"])


if __name__ == "__main__":
    unittest.main()
