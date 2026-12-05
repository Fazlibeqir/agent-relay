"""Overview says why Relay stopped or is waiting: one cause, plain words, one action (#38)."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import server  # noqa: E402
import whystopped  # noqa: E402

NOW = 1_800_000_000.0


def lines(*msgs, start=600):
    """Log lines, oldest first, one minute apart, ending a minute before NOW."""
    out = []
    for i, msg in enumerate(msgs):
        t = NOW - start + i * 60
        out.append({"t": t, "ts": time.strftime("%H:%M", time.localtime(t)), "msg": msg})
    return out


def ctx(*msgs, alive=False, phase=None, runtime=None, queue=None, providers=None, task=""):
    return {"now": NOW, "alive": alive, "phase": phase, "run": lines(*msgs), "runtime": runtime or {}, "queue": queue or {}, "providers": providers or [], "task": task}


def why(*msgs, **kw):
    return whystopped.diagnose(ctx(*msgs, **kw))


class Quota(unittest.TestCase):
    def test_a_quota_wait_shows_the_retry_time_and_the_providers_reset_as_two_values(self):
        providers = [{"id": "claude", "usage": {"windows": [{"label": "5-hour", "resetsAt": NOW + 7200}]}},
                     {"id": "codex", "usage": {"windows": [{"label": "weekly", "resetsAt": NOW + 999}]}}]
        w = why("relay started on branch agent-run", "round 3 — choosing next task from tasks/", "round 3 — T05 — Pass the ball — Codex building",
                "claude hit a usage limit — sleeping 1800s (retry about 14:30)", alive=True, phase={"kind": "LIMIT", "retryAt": NOW + 1700}, providers=providers,
                runtime={"task": "T05", "taskTitle": "T05 — Pass the ball"})
        self.assertEqual(w["kind"], "quota")
        self.assertIn("Claude", w["title"])
        self.assertEqual(w["retryAt"], NOW + 1700)
        self.assertEqual(w["quotaResetAt"], NOW + 7200)          # Claude's own window, not Codex's sooner one
        self.assertEqual(w["quotaLabel"], "5-hour")
        self.assertIsNone(w["action"])                           # nothing the person can do: it retries by itself
        self.assertEqual(w["task"], {"id": "T05", "title": "Pass the ball"})
        self.assertNotIn("test", w["message"].lower())

    def test_no_reported_reset_leaves_it_empty_instead_of_guessing(self):
        w = why("relay started on branch x", "codex hit a usage limit — sleeping 600s", alive=True, phase={"kind": "LIMIT", "retryAt": NOW + 500})
        self.assertIsNone(w["quotaResetAt"])
        self.assertEqual(w["retryAt"], NOW + 500)

    def test_what_was_tried_is_listed(self):
        w = why("relay started on branch x", "round 2 — choosing next task from tasks/", "builder skips copilot: routing policy", "fallback opencode skipped: not installed",
                "claude hit a usage limit — sleeping 900s", alive=True, phase={"kind": "LIMIT", "retryAt": NOW + 800})
        self.assertEqual(len(w["tried"]), 2)
        self.assertTrue(any("copilot" in t for t in w["tried"]))


class WhileWorking(unittest.TestCase):
    def test_a_running_build_has_nothing_to_explain(self):
        self.assertIsNone(why("relay started on branch x", "round 1 — T01 — Codex building", alive=True, phase={"kind": "BUILD"}))

    def test_a_pending_request_is_a_decision_with_one_action(self):
        w = why("relay started on branch x", "waiting for your decision on 2 request(s) — open the app and press Accept or Deny (up to 900s)", alive=True, phase={"kind": "BUILD"})
        self.assertEqual((w["kind"], w["action"]["id"]), ("decision", "requests"))
        self.assertIn("2 requests", w["message"])


class Connector(unittest.TestCase):
    def test_a_missing_connector_is_not_a_quota_or_test_message(self):
        w = why("relay started on branch x", "round 4 — choosing next task from tasks/", "reviewer skips claude: missing capabilities: notion",
                "reviewer failed: no available independent provider",
                runtime={"task": "T09", "events": [{"kind": "blocked", "at": NOW - 30, "message": "reviewer: no eligible independent provider; check routing and call limits"}]})
        self.assertEqual(w["kind"], "connector")
        self.assertIn("notion", w["message"])
        self.assertEqual(w["action"], {"id": "tab:setup", "label": "Check the connection"})
        self.assertNotIn("usage", w["message"].lower())
        self.assertNotIn("tests", w["title"].lower())

    def test_a_failed_resource_check_names_the_resource(self):
        w = why("relay started on branch x", "round 2 — choosing next task from tasks/",
                "builder skips codex: cannot reach the notion resource the project needs (its access check failed). Check the tool again under AIs & settings.",
                "round 2 — no available independent provider")
        self.assertEqual(w["kind"], "connector")
        self.assertIn("notion", w["message"])

    def test_an_exhausted_call_budget_offers_a_retry(self):
        w = why("relay started on branch x", "builder skips codex: task call budget reached", "round 2 — no available independent provider")
        self.assertEqual((w["kind"], w["action"]["id"]), ("budget", "retry"))


class Handoff(unittest.TestCase):
    def test_a_checkpoint_that_cannot_be_continued_is_a_handoff_problem(self):
        w = why("relay started on branch x", "checkpoint needs attention: open Relay's activity panel", runtime={"task": "T03"})
        self.assertEqual(w["kind"], "handoff")
        self.assertEqual(w["action"]["id"], "retry")
        self.assertIn("checkpoint", w["message"])

    def test_a_blocked_event_about_the_task_file_is_a_handoff_problem(self):
        w = why("relay started on branch x", "round 1 — choosing next task from tasks/",
                runtime={"events": [{"kind": "blocked", "at": NOW - 20, "message": "Current task is missing"}]})
        self.assertEqual(w["kind"], "handoff")


class Tests(unittest.TestCase):
    def test_a_red_baseline(self):
        w = why("relay started on branch x", "running baseline test suite", "baseline tests FAIL on agent-run — fix them first. Reviews are meaningless on a red baseline.")
        self.assertEqual((w["kind"], w["action"]["id"]), ("tests", "tab:tests"))
        self.assertIn("before any new work", w["title"])

    def test_a_task_whose_fixes_did_not_work(self):
        w = why("relay started on branch x", "round 5 — T07 — Codex building", "round 5 — the tests failed; the builder is fixing them (attempt 1 of 2)",
                "round 5 — the tests failed; the builder is fixing them (attempt 2 of 2)",
                runtime={"task": "T07", "events": [{"kind": "blocked", "at": NOW - 5, "message": "Tests failed for T07 and could not be fixed automatically: still red. The test log"}]})
        self.assertEqual(w["kind"], "tests")
        self.assertIn("T07", w["message"])
        self.assertEqual(len(w["tried"]), 2)
        self.assertEqual(w["action"]["id"], "tab:tests")


class Finished(unittest.TestCase):
    STOP = "no task the agents can advance — everything is done or waiting for you (see PLAYTEST_QUEUE.md). Stopping."

    def test_everything_done_is_a_finished_run_not_a_failure(self):
        w = why("relay started on branch x", "review done for T12", self.STOP, queue={"waitingCount": 0, "todoCount": 0, "doneCount": 12})
        self.assertEqual(w["kind"], "finished")
        self.assertIn("12", w["message"])
        self.assertEqual(w["action"]["id"], "tab:plan")
        self.assertEqual(w["lastStage"]["label"], "Review finished for T12")

    def test_tasks_waiting_for_the_owner_are_a_review_wait(self):
        w = why("relay started on branch x", self.STOP, queue={"waitingCount": 3, "todoCount": 2})
        self.assertEqual((w["kind"], w["action"]["id"]), ("review", "tab:tasks"))
        self.assertIn("3 tasks", w["message"])

    def test_open_tasks_that_cannot_start_are_not_called_finished(self):
        w = why("relay started on branch x", self.STOP, queue={"waitingCount": 0, "todoCount": 4})
        self.assertEqual(w["kind"], "waiting")

    def test_an_idle_wait_while_running_shows_the_next_check(self):
        w = why("relay started on branch x", "no task the agents can advance right now. Checking again in 1800s", alive=True,
                phase={"kind": "IDLE", "retryAt": NOW + 1500}, queue={"waitingCount": 1})
        self.assertEqual((w["kind"], w["retryAt"]), ("review", NOW + 1500))


class OtherStops(unittest.TestCase):
    def test_stalled(self):
        w = why("relay started on branch x", "no new commits from the builder this round (3 of 3)", "stalled: 3 rounds in a row without a new commit — stopping")
        self.assertEqual(w["kind"], "stalled")
        self.assertIn("3 rounds", w["title"])

    def test_round_limit_is_on_purpose(self):
        w = why("relay started on branch x", "reached MAX_ROUNDS=10 — stopping")
        self.assertEqual((w["kind"], w["action"]["id"]), ("limit", "start"))

    def test_an_unknown_stop_shows_the_last_line(self):
        w = why("relay started on branch x", "something unexpected happened")
        self.assertEqual(w["kind"], "stopped")
        self.assertIn("something unexpected", w["message"])
        self.assertEqual(w["evidence"]["msg"], "something unexpected happened")

    def test_a_review_that_failed_is_put_back(self):
        w = why("relay started on branch x", "reviewer failed: keeping the current task for a retry", runtime={"events": [{"kind": "blocked", "at": NOW - 10, "message": "Review failed; task restored for retry"}]})
        self.assertEqual(w["title"], "The review did not finish")

    def test_nothing_to_say_without_a_project_run(self):
        self.assertIsNone(whystopped.diagnose({"now": NOW, "alive": False, "run": [], "runtime": {}}))


class InTheState(unittest.TestCase):
    def test_build_state_carries_the_explanation_from_the_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            relay = Path(tmp)
            stamp = lambda ago: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - ago))      # noqa: E731
            (relay / "relay.log").write_text("\n".join("[%s] %s" % (stamp(a), m) for a, m in (
                (300, "relay started on branch agent-run"), (200, "round 1 — T01 — Setup — Codex building"),
                (60, "no task the agents can advance — everything is done or waiting for you (see PLAYTEST_QUEUE.md). Stopping."))) + "\n", encoding="utf-8")
            state = server.build_state(relay, [])
        self.assertFalse(state["alive"])
        self.assertIsNotNone(state["why"])
        self.assertIn(state["why"]["kind"], ("finished", "waiting", "review"))
        json.dumps(state["why"])                       # it travels to the page as JSON


class PageWiring(unittest.TestCase):
    HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

    def test_the_overview_renders_the_explanation_with_its_one_action_and_a_details_link(self):
        for needle in ("s.why", "data-why-action", "technical-details"):
            self.assertIn(needle, self.HTML)


if __name__ == "__main__":
    unittest.main()
