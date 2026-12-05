"""Context measurement: a full context is told apart from quota, timeouts and ordinary errors (and what the provider says from what Relay infers), echoed task text
is not mistaken for a message, and the report counts repeated work and says whether compression is justified."""
import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import contextreport  # noqa: E402

spec = importlib.util.spec_from_file_location("relay_runtime_ctx", ROOT / "template/relay-runtime.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class ContextLimitDetection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)

    def log(self, text, size=None):
        path = self.dir / "live.log"
        data = text.encode("utf-8")
        path.write_bytes(data + b"x" * max(0, (size or 0) - len(data)))
        return path

    def test_the_providers_own_message_at_the_end_is_recognised(self):
        for message in ("Error: context_length_exceeded", "Prompt is too long", "This conversation is too long to continue", "exceeds the maximum context length of 200000"):
            self.assertEqual(runtime.context_limit(self.log("working...\n" + message + "\n"), "error"), "provider", message)

    def test_a_successful_call_is_never_a_context_limit(self):
        self.assertIsNone(runtime.context_limit(self.log("prompt is too long"), "success"))

    def test_task_text_echoed_early_in_the_log_is_not_a_message(self):
        text = "Token limits are not eliminated by this workflow. The context window is full of notes.\n" + "line\n" * 2000
        self.assertIsNone(runtime.context_limit(self.log(text), "error"))

    def test_quota_and_ordinary_errors_stay_separate(self):
        self.assertIsNone(runtime.context_limit(self.log("You hit your usage limit. Try again in 3 hours."), "quota"))
        self.assertIsNone(runtime.context_limit(self.log("Traceback ... KeyError"), "error"))

    def test_a_huge_failed_output_without_a_message_is_only_inferred(self):
        big = self.log("it just stopped", size=runtime.INFER_LOG_BYTES + 10)
        self.assertEqual(runtime.context_limit(big, "timeout"), "inferred")
        self.assertEqual(runtime.context_limit(big, "error"), "inferred")
        self.assertIsNone(runtime.context_limit(big, "quota"))
        self.assertIsNone(runtime.context_limit(self.log("it just stopped", size=1000), "error"))

    def test_a_missing_log_gives_no_verdict(self):
        self.assertIsNone(runtime.context_limit(self.dir / "none.log", "error"))


class Report(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / ".relay").mkdir()

    def write(self, calls, reviews=None):
        (self.root / ".relay/state.json").write_text(json.dumps({"calls": calls, "reviews": reviews or {}}), encoding="utf-8")

    def call(self, task, outcome="success", role="builder", **kw):
        base = {"task": task, "role": role, "provider": "codex", "outcome": outcome, "beforeHead": "a", "afterHead": "b", "changedFiles": ["x.gd"]}
        base.update(kw)
        return base

    def test_no_state_file(self):
        self.assertFalse(contextreport.report(self.root / "nowhere")["ok"])

    def test_context_is_counted_apart_from_quota_timeout_and_error(self):
        self.write([self.call("T1", "error", contextLimit="provider"), self.call("T1", "error", contextLimit="inferred"), self.call("T1", "quota"),
                    self.call("T1", "timeout"), self.call("T1", "error"), self.call("T1")])
        ended = contextreport.report(self.root)["ended"]
        self.assertEqual(ended, {"context (provider)": 1, "context (inferred)": 1, "quota": 1, "timeout": 1, "error": 1, "success": 1})

    def test_repeated_work_is_counted(self):
        calls = [self.call("T1", outputHash="h1"), self.call("T1", outputHash="h1"), self.call("T1", outputHash="h2"),
                 self.call("T1", changedFiles=[], beforeHead="b", afterHead="b", outputHash="h3")]
        self.write(calls)
        self.assertEqual(contextreport.report(self.root)["repeated"], {"sameOutput": 1, "builderChangedNothing": 1})

    def test_only_long_tasks_are_listed_with_their_reviews(self):
        short = [self.call("T1") for _ in range(contextreport.LONG_CALLS - 1)]
        long = [self.call("T2") for _ in range(contextreport.LONG_CALLS)]
        self.write(short + long, {"T2": [{"status": "changes requested"}, {"status": "approved"}, {"status": "superseded"}]})
        tasks = contextreport.report(self.root)["longTasks"]
        self.assertEqual([t["task"] for t in tasks], ["T2"])
        self.assertEqual((tasks[0]["approved"], tasks[0]["changesRequested"]), (1, 1))

    def test_the_verdict_follows_the_numbers(self):
        self.write([self.call("T1")])
        self.assertIn("says nothing yet", contextreport.report(self.root)["verdict"])        # nothing was ever recorded
        self.write([self.call("T1", contextLimit=None)] + [self.call("T1", "error", contextLimit="inferred")])
        self.assertIn("not enough yet", contextreport.report(self.root)["verdict"])
        self.write([self.call("T1", "error", contextLimit="provider") for _ in range(contextreport.TRIAL_MIN_PROVIDER)])
        self.assertIn("worth setting up", contextreport.report(self.root)["verdict"])

    def test_recorded_calls_with_no_context_limit_say_a_trial_is_not_justified(self):
        self.write([dict(self.call("T1"), contextLimit=None), self.call("T1", "error")])
        self.assertIn("not justified", contextreport.report(self.root)["verdict"])

    def test_markdown_renders(self):
        self.write([self.call("T1")])
        self.assertIn("## Verdict", contextreport.markdown(contextreport.report(self.root)))


if __name__ == "__main__":
    unittest.main()
