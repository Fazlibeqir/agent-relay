"""When the tests fail after a build, the builder is shown the failing lines and fixes them before the relay stops."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SH = (ROOT / "template/relay-files.sh").read_text(encoding="utf-8")
BASH = shutil.which("bash")
FUNC = re.search(r"(MAX_REPAIRS=.*?\nrepair_failed_round\(\) \{.*?\n\}\n)", SH, re.S)


@unittest.skipUnless(BASH and FUNC, "needs bash")
class Repair(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        for cmd in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base"]):
            subprocess.run(["git", *cmd], cwd=self.p, check=True, capture_output=True)
        (self.p / "test.log").write_text("ok line\nFAIL test_login: expected 2 got 3\nTraceback (most recent call last)\n")

    def run_repair(self, pass_on, builder_says="", make_commit=True, max_repairs=2, held=False):
        script = f'''
log() {{ echo "LOG: $*" >&2; }}
relay_runtime() {{ return 0; }}
role_text() {{ printf '%s' "$2"; }}
BUILD_ROLE_DEFAULT="You are the implementer."; HOUSE_RULES="HOUSE"; TASK_FILE=T.md; COMMIT_FILE=relay-commit.txt; TEST_CMD=./t; TEST_LOG=test.log
task=T1; round=1; before=aaa; after=bbb
touch held.txt; git add held.txt; git -c user.name=t -c user.email=t@t commit -qm "tracked file"
builder_run() {{ echo "$1" > prompt.txt; LAST_OUT='{builder_says}'; {"echo fix >> f.txt" if make_commit else ":"}; {"echo edit >> held.txt" if held else ":"}; return 0; }}
apply_builder_commit() {{ if [ -f f.txt ]; then git add f.txt && git -c user.name=t -c user.email=t@t commit -qm "T1: fix"; fi; true; }}
calls=0
verify_round() {{ calls=$((calls+1)); [ "$calls" -ge {pass_on} ]; }}
{FUNC.group(1)}
MAX_REPAIRS={max_repairs}
repair_failed_round; rc=$?
echo "rc=$rc calls=$calls after_is_head=$([ "$after" = "$(git rev-parse HEAD)" ] && echo yes || echo no) quiet=$VERIFY_QUIET said=$builder_said why=$REPAIR_WHY"
'''
        r = subprocess.run([BASH, "-c", script], cwd=self.p, capture_output=True, text=True, timeout=60)
        return r.stdout.strip(), r.stderr, (self.p / "prompt.txt").read_text() if (self.p / "prompt.txt").exists() else ""

    def test_a_fix_that_makes_the_tests_pass_lets_the_review_go_on(self):
        out, err, prompt = self.run_repair(pass_on=1)
        self.assertTrue(out.startswith("rc=0 calls=1 after_is_head=yes"), out)                  # the review sees the fix commit too
        self.assertIn("the tests pass after the fix (attempt 1)", err)

    def test_the_end_of_the_log_comes_first_even_when_earlier_passing_tests_print_fail(self):
        (self.p / "test.log").write_text("T104 storage gate: FAIL\n" * 30 + "ok line\n[checks] unused guard\nparse error: ops/x.py: BOM\nguard failed with exit code 1\n")
        _, _, prompt = self.run_repair(pass_on=1)
        self.assertLess(prompt.index("Where the run stopped"), prompt.index("Other lines that look like failures"))
        head = prompt[prompt.index("Where the run stopped"):prompt.index("Other lines that look like failures")]
        self.assertIn("parse error: ops/x.py: BOM", head)
        self.assertIn("guard failed with exit code 1", head)

    def test_noisy_matches_cannot_displace_the_first_failure(self):
        (self.p / "test.log").write_text(
            "ERROR: test collection stopped\n"
            + "".join(f"PASS: fixture printed FAIL {i}\n" for i in range(1, 31))
            + "normal cleanup output\n" * 15
        )
        _, _, prompt = self.run_repair(pass_on=1)
        self.assertIn("1:ERROR: test collection stopped", prompt)
        self.assertIn("31:PASS: fixture printed FAIL 30", prompt)
        self.assertNotIn("16:PASS: fixture printed FAIL 15", prompt)

    def test_the_builder_is_shown_the_failing_lines_and_the_rules(self):
        _, _, prompt = self.run_repair(pass_on=1)
        for text in ("THE TESTS FAILED", "FAIL test_login: expected 2 got 3", "Traceback", "do not delete, skip, loosen or special-case a test",
                     "ENVIRONMENT:", "COMMITTING", "HOUSE"):
            self.assertIn(text, prompt)

    def test_a_second_attempt_is_made_when_the_first_does_not_fix_it(self):
        out, err, _ = self.run_repair(pass_on=2)
        self.assertTrue(out.startswith("rc=0 calls=2 after_is_head=yes"), out)
        self.assertIn("attempt 2 of 2", err)

    def test_it_gives_up_after_the_limit_so_the_relay_can_stop(self):
        out, _, _ = self.run_repair(pass_on=99)
        self.assertTrue(out.startswith("rc=1 calls=2 after_is_head=yes"), out)

    def test_the_reviewer_gets_the_fix_explanation_not_the_stale_build_message(self):
        out, _, _ = self.run_repair(pass_on=1, builder_says="Fixed the layout")
        self.assertIn("said=Fixed the layout", out)

    def test_a_fix_that_is_not_committed_never_counts_as_green(self):
        out, err, _ = self.run_repair(pass_on=1, held=True)
        self.assertTrue(out.startswith("rc=1 calls=0"), out)
        self.assertIn("not committed yet", err)
        self.assertIn("why=the fix is not committed yet", out)

    def test_the_reason_reports_the_attempts_actually_made_and_blocked_events_stay_quiet_until_the_end(self):
        out, _, _ = self.run_repair(pass_on=99)
        self.assertIn("why=the tests still fail after 2 automatic fix attempt(s)", out)
        self.assertIn("quiet=1", out)
        out, _, _ = self.run_repair(pass_on=1, builder_says="ENVIRONMENT: no graphics device", make_commit=False)
        self.assertIn("why=the builder reported an environment problem, not a code problem: ENVIRONMENT: no graphics device", out)

    def test_zero_attempts_means_off(self):
        out, _, _ = self.run_repair(pass_on=1, max_repairs=0)
        self.assertTrue(out.startswith("rc=1 calls=0 after_is_head=no"), out)

    def test_an_environment_problem_is_not_retried(self):
        out, err, _ = self.run_repair(pass_on=1, builder_says="ENVIRONMENT: no graphics device", make_commit=False)
        self.assertEqual(out.split()[:2], ["rc=1", "calls=0"])
        self.assertIn("changed nothing", err)


class Wiring(unittest.TestCase):
    def test_the_loop_repairs_before_it_stops_and_only_then_reports_blocked(self):
        self.assertIn("repair_failed_round || { relay_runtime event blocked", SH)
        self.assertIn('[ "${VERIFY_QUIET:-0}" = 1 ] || relay_runtime event blocked "Tests did not pass', SH)


if __name__ == "__main__":
    unittest.main()
