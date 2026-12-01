"""nearLimit: the relay moves to another AI before one runs out, using only what Claude and Codex themselves report about their usage."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "template"
BASH = shutil.which("bash")


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), TEMPLATE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


usage = load("relay-usage")
FUTURE = int(time.time()) + 3 * 86400

CLAUDE_EVENT = json.dumps({"type": "rate_limit_event", "rate_limit_info": {
    "status": "allowed_warning", "resetsAt": FUTURE, "rateLimitType": "seven_day", "utilization": 0.83,
    "unifiedWindows": {"five_hour": {"utilization": 0.12, "resetsAt": FUTURE - 86400, "status": "allowed"},
                       "seven_day": {"utilization": 0.83, "resetsAt": FUTURE, "status": "allowed_warning"}}}})
CODEX_EVENT = json.dumps({"timestamp": "2026-12-01T23:05:22Z", "type": "event_msg", "payload": {"type": "token_count", "info": {}, "rate_limits": {
    "limit_id": "codex", "primary": {"used_percent": 3.0, "window_minutes": 300, "resets_at": FUTURE - 86400},
    "secondary": {"used_percent": 89.0, "window_minutes": 10080, "resets_at": FUTURE}}}})


class Parsing(unittest.TestCase):
    def test_claudes_windows_come_from_its_last_rate_limit_event(self):
        wins = usage.windows_from_claude(["not json", json.dumps({"type": "assistant"}), CLAUDE_EVENT])
        self.assertEqual({w["name"]: w["used"] for w in wins}, {"five_hour": 0.12, "seven_day": 0.83})

    def test_an_older_claude_with_one_window_still_reports(self):
        ev = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"rateLimitType": "five_hour", "utilization": 0.4, "resetsAt": FUTURE}})
        self.assertEqual(usage.windows_from_claude([ev]), [{"name": "five_hour", "used": 0.4, "resetsAt": FUTURE}])

    def test_codex_percentages_become_fractions_and_windows_are_named_by_length(self):
        wins = usage.windows_from_codex(["junk", CODEX_EVENT])
        self.assertEqual({w["name"]: round(w["used"], 2) for w in wins}, {"five_hour": 0.03, "seven_day": 0.89})

    def test_a_log_that_reports_nothing_gives_nothing(self):
        self.assertIsNone(usage.windows_from_claude(["x", json.dumps({"type": "result"})]))
        self.assertIsNone(usage.windows_from_codex([json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": None}})]))


class Near(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def keep(self, provider, wins): usage.save(provider, wins, self.root)

    def test_a_window_at_or_over_the_threshold_that_has_not_reset_is_near(self):
        self.keep("claude", [{"name": "seven_day", "used": 0.93, "resetsAt": FUTURE}])
        hit, why = usage.near("claude", 0.9, self.root)
        self.assertTrue(hit)
        self.assertIn("93%", why)
        self.assertIn("seven day", why)

    def test_under_the_threshold_is_not_near(self):
        self.keep("claude", [{"name": "seven_day", "used": 0.83, "resetsAt": FUTURE}])
        self.assertFalse(usage.near("claude", 0.9, self.root)[0])

    def test_a_window_that_has_reset_since_the_reading_is_ignored(self):
        self.keep("codex", [{"name": "five_hour", "used": 0.99, "resetsAt": int(time.time()) - 5}])
        self.assertFalse(usage.near("codex", 0.9, self.root)[0])

    def test_a_later_event_with_one_window_does_not_erase_the_weekly_reading(self):
        self.keep("claude", [{"name": "five_hour", "used": 0.1, "resetsAt": FUTURE - 86400}, {"name": "seven_day", "used": 0.93, "resetsAt": FUTURE}])
        self.keep("claude", [{"name": "five_hour", "used": 0.2, "resetsAt": FUTURE - 86400}])
        wins = {w["name"]: w["used"] for w in usage.load("claude", self.root)["windows"]}
        self.assertEqual(wins, {"five_hour": 0.2, "seven_day": 0.93})
        self.assertTrue(usage.near("claude", 0.9, self.root)[0])

    def test_a_window_left_out_is_dropped_once_it_has_reset(self):
        self.keep("claude", [{"name": "five_hour", "used": 0.99, "resetsAt": int(time.time()) - 10}, {"name": "seven_day", "used": 0.5, "resetsAt": FUTURE}])
        self.keep("claude", [{"name": "seven_day", "used": 0.5, "resetsAt": FUTURE}])
        self.assertEqual([w["name"] for w in usage.load("claude", self.root)["windows"]], ["seven_day"])

    def test_nothing_known_or_the_setting_off_is_never_near(self):
        self.assertFalse(usage.near("claude", 0.9, self.root)[0])
        self.assertFalse(usage.near("copilot", 0.9, self.root)[0])
        self.keep("claude", [{"name": "seven_day", "used": 1.0, "resetsAt": FUTURE}])
        self.assertFalse(usage.near("claude", 0, self.root)[0])

    def test_command_line_round_trip(self):
        env = {**os.environ, "RELAY_NEAR_LIMIT": "0.8"}
        r = subprocess.run([sys.executable, str(TEMPLATE / "relay-usage.py"), "record", "claude"], cwd=self.root, input=CLAUDE_EVENT + "\n", text=True, capture_output=True)
        self.assertEqual(r.returncode, 0)
        near = subprocess.run([sys.executable, str(TEMPLATE / "relay-usage.py"), "near", "claude"], cwd=self.root, env=env, text=True, capture_output=True)
        self.assertEqual(near.returncode, 0)
        self.assertIn("83%", near.stdout)
        not_near = subprocess.run([sys.executable, str(TEMPLATE / "relay-usage.py"), "near", "claude", "0.9"], cwd=self.root, text=True, capture_output=True)
        self.assertEqual(not_near.returncode, 1)

    def test_codex_is_read_from_its_newest_session_log(self):
        home = self.root / "codexhome" / "sessions" / "2026" / "12" / "02"; home.mkdir(parents=True)
        old = home / "rollout-old.jsonl"; old.write_text(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {"primary": {"used_percent": 1.0, "window_minutes": 300, "resets_at": FUTURE}}}}) + "\n")
        os.utime(old, (time.time() - 5000, time.time() - 5000))
        new = home / "rollout-new.jsonl"; new.write_text("junk\n" + CODEX_EVENT + "\n")
        p = usage.newest_codex_log(since=time.time() - 600, home=self.root / "codexhome")
        self.assertEqual(p.name, "rollout-new.jsonl")
        self.assertIsNone(usage.newest_codex_log(since=time.time() + 10, home=self.root / "codexhome"))


@unittest.skipUnless(BASH, "needs bash")
class Shell(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copyfile(TEMPLATE / "relay-usage.py", self.root / "relay-usage.py")
        lib = (TEMPLATE / "relay-lib.sh").read_text(encoding="utf-8")
        m = re.search(r"(usage_record\(\) \{.*?\nprovider_near\(\) \{.*?\n\}\n)", lib, re.S)
        self.assertTrue(m, "usage functions not found")
        self.functions = m.group(1)

    def bash(self, script):
        r = subprocess.run([BASH, "-c", "S_NEAR_LIMIT=0.9\n" + self.functions + "\n" + script], cwd=self.root, capture_output=True, text=True, timeout=60)
        return r.stdout.strip()

    def test_provider_near_follows_what_was_recorded(self):
        usage.save("codex", [{"name": "seven_day", "used": 0.95, "resetsAt": FUTURE}], self.root)
        usage.save("claude", [{"name": "seven_day", "used": 0.5, "resetsAt": FUTURE}], self.root)
        out = self.bash('provider_near codex && echo "codex NEAR: $NEAR_WHY"; provider_near claude || echo "claude fine"; provider_near copilot || echo "copilot unknown"')
        self.assertIn("codex NEAR: codex seven day usage is 95%", out)
        self.assertIn("claude fine", out)
        self.assertIn("copilot unknown", out)

    def test_the_setting_changes_the_threshold_and_zero_turns_it_off(self):
        usage.save("claude", [{"name": "seven_day", "used": 0.83, "resetsAt": FUTURE}], self.root)
        self.assertEqual(self.bash('S_NEAR_LIMIT=0.8; provider_near claude && echo near'), "near")
        self.assertEqual(self.bash('S_NEAR_LIMIT=0; provider_near claude && echo near || echo off'), "off")

    def test_usage_is_recorded_after_a_claude_call(self):
        log = self.root / "live.log"; log.write_text(CLAUDE_EVENT + "\n")
        self.bash('usage_record claude 0 live.log')
        self.assertEqual(json.loads((self.root / "relay-usage-claude.json").read_text())["windows"][1]["used"], 0.83)


class Wiring(unittest.TestCase):
    def test_roles_put_a_near_limit_ai_last_and_builders_try_the_fallbacks_first(self):
        lib = (TEMPLATE / "relay-lib.sh").read_text(encoding="utf-8")
        self.assertIn('if provider_near "$tool"; then late="$late $tool"', lib)
        self.assertIn("for tool in $order $late; do", lib)
        self.assertIn('fallback_build "$1" "is near its usage limit"', lib)
        self.assertIn('usage_record "$label" "$t0" "$live"', lib)
        self.assertIn('usage_record "$tool" "$t0" "$live"', lib)

    def test_the_file_is_installed_with_the_relay_and_its_snapshots_are_never_committed(self):
        sys.path.insert(0, str(ROOT / "dashboard"))
        import appapi
        self.assertIn("relay-usage.py", appapi.RELAY_FILES)
        self.assertIn("relay-usage-*.json", appapi.GITIGNORE)

    def test_a_threshold_that_is_not_a_preset_is_kept_by_the_settings_page(self):
        page = (ROOT / "dashboard/index.html").read_text(encoding="utf-8")
        self.assertIn("list=P.includes(cur)?P:[...P,cur]", page)
        self.assertIn('nearLimit:parseFloat($("#nearlimit").value||"0.9")', page)

    def test_a_fallback_that_touched_the_tree_stays_recorded_as_a_builder(self):
        lib = (TEMPLATE / "relay-lib.sh").read_text(encoding="utf-8")
        start = lib.index('if provider_near "$S_BUILDER_PROVIDER"; then')
        block = lib[start:lib.index('if [ "$S_BUILDER_PROVIDER" = codex ]; then codex_run', start)]
        self.assertNotIn(": > relay-builder.identity", block)


class Settings(unittest.TestCase):
    def run_settings(self, cfg):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "relay.settings.json"; p.write_text(json.dumps(cfg))
            shell = subprocess.run([sys.executable, str(TEMPLATE / "relay-settings.py"), "shell", str(p)], capture_output=True, text=True)
            check = subprocess.run([sys.executable, str(TEMPLATE / "relay-settings.py"), "check", str(p)], capture_output=True, text=True)
        return shell.stdout, json.loads(check.stdout or "{}")

    def test_the_default_is_ninety_percent_and_it_reaches_the_shell(self):
        out, check = self.run_settings({})
        self.assertIn("S_NEAR_LIMIT='0.9'", out)
        self.assertEqual(check.get("errors"), [])

    def test_a_chosen_value_is_used_and_nonsense_is_refused(self):
        out, _ = self.run_settings({"nearLimit": 0.8})
        self.assertIn("S_NEAR_LIMIT='0.8'", out)
        self.assertEqual(self.run_settings({"nearLimit": 0})[1].get("errors"), [])
        for bad in (0.3, 1.5, "high", True):
            self.assertTrue(self.run_settings({"nearLimit": bad})[1].get("errors"), bad)


if __name__ == "__main__":
    unittest.main()
