"""Spare builders: side lanes beside a main builder, and the hand-over of a session when an AI stops on its usage limit.
The real relay-files.sh and relay-parallel.sh in a real git repository, with mocked AI command-line tools (the harness of test_parallel_run)."""
import json
import os
import sys
import time
import unittest
from pathlib import Path

import test_parallel_run as base

ROOT = base.ROOT
sys.path.insert(0, str(ROOT / "template"))

SIDE_PLAN = {"lanes": [{"task": "T02", "builder": "copilot"}], "reason": "disjoint"}
NO_PLAN = "I cannot decide"          # the main round then runs one task at a time, which is where side lanes belong

CLAUDE = base.CLAUDE.replace("f=$(grep -o 'tasks/T", """[ -n "$MOCK_KEEP_OPEN" ] && { printf '%s\\n' '{"type":"result","result":"reviewed"}'; exit 0; }
f=$(grep -o 'tasks/T""").replace('''if grep -q "^PARALLEL ROUND" <<<"$prompt"; then''', '''if grep -q "^PARALLEL ROUND (SIDE LANES)" <<<"$prompt"; then
  echo side-dispatcher >> "$MOCK_ROOT/roles.txt"
  printf '%s\\n' "$prompt" > "$MOCK_ROOT/side-prompt.txt"
  python -c 'import json, os; print(json.dumps({"type": "result", "result": os.environ.get("MOCK_SIDE_PLAN", "no plan")}))'
  exit 0
fi
if grep -q "^PARALLEL ROUND" <<<"$prompt"; then''')
assert "side-dispatcher" in CLAUDE

BUILDER = base.BUILDER.replace('''if [ "${!mode_var:-ok}" = limit ]; then printf''', r'''[ -f REVIEW.md ] && cp REVIEW.md "$MOCK_ROOT/lane-review-$tool-$id.txt"
[ -f "src_$id.py" ] && echo yes > "$MOCK_ROOT/saw-partial-$id"
if [ "${!mode_var:-ok}" = limit ]; then echo "half done by $tool" > "src_$id.py"; printf '%s\n' 'OpenAI Codex v1.0' '--------' 'workdir: lane' 'model: gpt-test' 'provider: openai' 'session id: lane-session' '--------'; printf''')
assert "src_$id.py" in BUILDER


class SideLanes(unittest.TestCase):
    for _name in ("git", "commit_relay_scripts", "set_test_command", "settings", "run_relay", "subjects", "roles", "times", "lane_leftovers", "task_text"):
        locals()[_name] = getattr(base.ParallelRun, _name)
    del _name

    def setUp(self):
        base.ParallelRun.setUp(self)
        for tool, text in (("claude", CLAUDE), ("codex", BUILDER), ("copilot", BUILDER), ("opencode", BUILDER)):
            (self.mock / tool).write_text(text, encoding="utf-8", newline="\n")
        self.settings({"sideLanes": {"mode": "always", "max": 2, "waitMinutes": 5}})

    def codex_near_limit(self):
        now = int(time.time())
        (self.root / "relay-usage-codex.json").write_text(json.dumps({"at": now, "windows": [{"name": "five_hour", "used": 0.97, "resetsAt": now + 3600}]}))

    def run_side(self, **env):
        return self.run_relay(MOCK_PLAN=NO_PLAN, MOCK_SIDE_PLAN=json.dumps(SIDE_PLAN), **env)

    # -------------------------------------------------------------- side lanes

    def test_a_spare_builder_takes_another_task_while_the_main_builder_works(self):
        result = self.run_side()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.roles().count("side-dispatcher"), 1)
        spans = self.times()
        self.assertEqual(set(spans), {"T01", "T02"})
        self.assertLess(max(s["start"] for s in spans.values()), min(s["end"] for s in spans.values()), "the two builds did not overlap: " + str(spans))
        self.assertIn("relay: merge T02 (copilot build)", self.subjects())
        self.assertEqual((self.root / "src_T02.py").read_text().strip(), "built by copilot")
        self.assertIn("[x] AUTO", self.task_text("T01"))      # the main task was built, reviewed and ticked as in a serial round
        self.assertIn("[x] AUTO", self.task_text("T02"))      # the side lane was merged, tested and reviewed after it
        self.assertIn("[ ] AUTO", self.task_text("T03"))
        self.assertEqual(self.roles().count("reviewer"), 2)
        self.assertEqual(self.lane_leftovers(), ([], []))
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")

    def test_the_dispatcher_is_told_which_task_is_taken_and_which_builders_are_idle(self):
        self.run_side()
        prompt = (self.mock / "side-prompt.txt").read_text()
        self.assertIn("already working on T01", prompt)
        self.assertIn("copilot", prompt)
        self.assertNotIn("- T01 |", prompt)
        self.assertIn("- T02 |", prompt)

    def test_low_usage_mode_leaves_the_main_builder_alone_while_it_has_usage(self):
        self.settings({"sideLanes": {"mode": "low-usage"}})
        result = self.run_side()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.roles().count("side-dispatcher"), 0)
        self.assertIn("[x] AUTO", self.task_text("T01"))
        self.assertIn("[ ] AUTO", self.task_text("T02"))
        self.assertFalse((self.root / "src_T02.py").exists())

    def test_low_usage_mode_starts_side_lanes_when_the_main_builder_is_near_its_limit(self):
        self.settings({"sideLanes": {"mode": "low-usage"}})
        self.codex_near_limit()
        result = self.run_side()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.roles().count("side-dispatcher"), 1)
        self.assertIn("relay: merge T02 (copilot build)", self.subjects())

    def test_side_lanes_can_be_switched_off(self):
        self.settings({"sideLanes": {"mode": "off"}})
        self.codex_near_limit()
        result = self.run_side()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.roles().count("side-dispatcher"), 0)
        self.assertFalse((self.root / "src_T02.py").exists())

    def test_serial_mode_never_starts_side_lanes(self):
        self.settings({"mode": "serial", "sideLanes": {"mode": "always"}})
        result = self.run_side()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.roles().count("side-dispatcher"), 0)

    def test_a_plan_that_names_the_main_task_or_a_missing_one_starts_nothing(self):
        bad = {"lanes": [{"task": "T01", "builder": "copilot"}, {"task": "T99", "builder": "copilot"}, {"task": "T02", "builder": "claude"}]}
        result = self.run_relay(MOCK_PLAN=NO_PLAN, MOCK_SIDE_PLAN=json.dumps(bad))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.roles().count("reviewer"), 1)
        self.assertFalse((self.root / "src_T02.py").exists())
        self.assertEqual(self.lane_leftovers(), ([], []))

    def test_a_side_lane_whose_tests_fail_is_undone_and_the_main_task_stays(self):
        self.set_test_command("test ! -f src_T02.py")
        result = self.run_side()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.root / "src_T01.py").exists())
        self.assertFalse((self.root / "src_T02.py").exists(), "the failed side lane was not undone")
        self.assertIn("[x] AUTO", self.task_text("T01"))
        self.assertIn("[ ] AUTO", self.task_text("T02"))
        self.assertEqual(self.lane_leftovers(), ([], []))
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")

    def test_side_lanes_wait_while_the_main_task_is_still_open_and_it_keeps_its_feedback(self):
        result = self.run_side(MOCK_KEEP_OPEN="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("side lanes wait: the main task is not closed yet", result.stdout)
        self.assertEqual((self.root / "CURRENT_TASK.md").read_text().splitlines()[0], "tasks/T01.md")      # the main task is still the current one
        self.assertFalse((self.root / "src_T02.py").exists())
        self.assertNotIn("relay: merge T02 (copilot build)", self.subjects())

    def test_a_side_builder_out_of_usage_does_not_stop_the_main_task(self):
        result = self.run_side(MOCK_COPILOT="limit")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("[x] AUTO", self.task_text("T01"))
        self.assertIn("[ ] AUTO", self.task_text("T02"))
        self.assertTrue((self.root / "relay-provider-copilot.limit").exists())
        self.assertEqual(self.lane_leftovers(), ([], []))

    # -------------------------------------------------------------- hand-over on a usage limit

    def test_a_builder_that_runs_out_of_usage_hands_its_session_to_the_fallback_builder(self):
        self.settings({"mode": "serial", "fallbackBuilders": ["copilot"], "sideLanes": {"mode": "off"}})
        result = self.run_relay(MOCK_CODEX="limit")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        prompt = (self.mock / "builder-prompt-copilot.txt").read_text()
        self.assertIn("HANDOFF: codex stopped on its usage limit", prompt)
        self.assertIn("weekly limit", prompt)                 # the end of codex's own session output
        self.assertIn("src_T01.py", prompt)               # the files codex had changed
        self.assertEqual((self.root / "src_T01.py").read_text().strip(), "built by copilot")      # the fallback carried on from the same file
        self.assertIn("the session of codex goes along to copilot", (self.root / "relay.log").read_text())

    def test_a_fallback_that_was_not_handed_anything_gets_the_plain_prompt(self):
        self.settings({"mode": "serial", "fallbackBuilders": ["copilot"], "sideLanes": {"mode": "off"}})
        self.codex_near_limit()              # near the limit is not out of usage: nothing was started, nothing to hand over
        result = self.run_relay()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("HANDOFF", (self.mock / "builder-prompt-copilot.txt").read_text())

    def test_a_lane_that_runs_out_of_usage_leaves_its_session_for_the_next_builder_of_the_task(self):
        first = self.run_relay(MOCK_COPILOT="limit")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        note = self.root / ".relay/handoff/T02.md"
        patch = self.root / ".relay/handoff/T02.patch"
        self.assertTrue(note.exists(), "the lane left no session note")
        self.assertIn("HANDOFF: copilot stopped on its usage limit", note.read_text())
        self.assertIn("src_T02.py", patch.read_text())
        self.assertIn("[ ] AUTO", self.task_text("T02"))
        # another builder takes the task up: it starts from the unfinished edits and reads the session
        (self.root / "relay-provider-copilot.limit").unlink()
        plan = {"lanes": [{"task": "T01", "builder": "copilot"}, {"task": "T02", "builder": "codex"}], "reason": "disjoint"}
        second = self.run_relay(MOCK_PLAN=json.dumps(plan))
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertTrue((self.mock / "saw-partial-T02").exists(), "the next builder did not find the unfinished edits")
        self.assertIn("HANDOFF: copilot stopped on its usage limit", (self.mock / "lane-review-codex-T02.txt").read_text())
        self.assertIn("relay: merge T02 (codex build)", self.subjects())
        self.assertFalse(note.exists())                # a task that got through no longer carries the old session
        self.assertFalse(patch.exists())
        self.assertEqual(self.lane_leftovers(), ([], []))


class SideLaneSettings(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("relay_settings_side", ROOT / "template" / "relay-settings.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "relay.settings.json"

    def effective(self, raw):
        self.file.write_text(json.dumps(raw))
        return self.mod.effective(str(self.file))

    def test_defaults_are_low_usage_with_two_lanes_for_an_hour(self):
        cfg, problems, ok = self.effective({})
        self.assertTrue(ok, problems)
        self.assertEqual(cfg["sideLanes"], {"mode": "low-usage", "max": 2, "waitMinutes": 60})

    def test_the_shell_gets_the_side_lane_settings(self):
        self.file.write_text(json.dumps({"sideLanes": {"mode": "always", "max": 1, "waitMinutes": 30}}))
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.mod.shell(str(self.file))
        text = out.getvalue()
        self.assertIn("S_SIDE_MODE='always'", text)
        self.assertIn("S_SIDE_MAX='1'", text)
        self.assertIn("S_SIDE_WAIT='30'", text)

    def test_a_bad_value_is_an_error_and_changes_nothing(self):
        for bad in ({"mode": "sometimes"}, {"max": 0}, {"max": 9}, {"waitMinutes": 1}, {"max": True}, {"waitMinutes": "60"}):
            cfg, problems, ok = self.effective({"sideLanes": bad})
            self.assertFalse(ok, bad)
            self.assertTrue([e for e in problems["errors"] if "sideLanes" in e], bad)
            self.assertEqual(cfg["sideLanes"]["mode"], "low-usage")
        cfg, problems, ok = self.effective({"sideLanes": "always"})
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
