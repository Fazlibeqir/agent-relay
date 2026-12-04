"""A silent test run: the watchdog investigates, ends only that run and leaves the reason for the builder. No real process is ever ended here."""
import json
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import server  # noqa: E402
import watchdog  # noqa: E402

REAL_END_TEST_RUN = appapi.end_test_run          # the Acting tests replace it with a fake


class Setting(unittest.TestCase):
    def setUp(self):
        self.cfg = {}
        for p in (patch.object(appapi, "load_config", lambda: dict(self.cfg)), patch.object(appapi, "save_config", lambda c: self.cfg.update(c))):
            p.start(); self.addCleanup(p.stop)

    def test_twenty_minutes_by_default_and_only_sensible_values_are_kept(self):
        self.assertEqual(watchdog.minutes(), 20)
        self.assertEqual(watchdog.set_minutes(0), 0); self.assertEqual(watchdog.minutes(), 0)
        for bad in (-1, 241, "20", None, True, 1.5):
            with self.assertRaises(ValueError): watchdog.set_minutes(bad)
        self.cfg["stuckMinutes"] = "junk"; self.assertEqual(watchdog.minutes(), 20)


class Acting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.relay = pathlib.Path(self.tmp.name)
        (self.relay / "relay-tests.log").write_text("check 1\ncheck 2\nT25 playable dashboard network (two clients)\n", encoding="utf-8")
        self.ended, self.skipped = [], []
        watchdog.ACTED.clear(); self.addCleanup(watchdog.ACTED.clear)
        for p in (patch.object(appapi, "load_config", lambda: {}),
                  patch.object(appapi, "end_test_run", lambda relay, note: (self.ended.append(note) or {"ok": True, "killed": [1]})),
                  patch.object(appapi, "skip_baseline", lambda relay: (self.skipped.append(1) or {"ok": True, "killed": [1]}))):
            p.start(); self.addCleanup(p.stop)

    def state(self, kind="SUITE", quiet=1500, alive=True, since=1000):
        phase = {"kind": kind, "since": since, "quiet": quiet, "checks": {"label": "T25 playable dashboard network (two clients)"}}
        return lambda relay, providers: {"alive": alive, "phase": phase}

    def test_a_suite_silent_for_too_long_is_ended_once_with_the_reason_and_a_report(self):
        result = watchdog.check(self.relay, self.state())
        self.assertTrue(result["ok"]); self.assertEqual(len(self.ended), 1)
        self.assertIn("printed nothing for 25 minutes", self.ended[0]); self.assertIn("T25 playable dashboard network", self.ended[0]); self.assertIn("fix the cause", self.ended[0])
        self.assertIsNone(watchdog.check(self.relay, self.state()))                      # the same run is not acted on twice
        self.assertEqual(len(self.ended), 1)
        report = next((self.relay / ".relay" / "unstick").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("full suite", report); self.assertIn("T25 playable dashboard network", report)
        last = watchdog.last_action(self.relay); self.assertEqual((last["phase"], last["automatic"], last["quietMinutes"]), ("SUITE", True, 25))
        self.assertTrue(watchdog.check(self.relay, self.state(since=5000))["ok"]); self.assertEqual(len(self.ended), 2)   # a new run is a new chance

    def test_a_silent_baseline_is_skipped_the_way_skip_baseline_does_it(self):
        self.assertTrue(watchdog.check(self.relay, self.state(kind="BASELINE"))["ok"])
        self.assertEqual((len(self.skipped), len(self.ended)), (1, 0))

    def test_nothing_happens_when_the_run_is_not_silent_long_enough_or_the_relay_is_stopped_or_it_is_off_or_it_is_not_a_test_phase(self):
        self.assertIsNone(watchdog.check(self.relay, self.state(quiet=600)))             # 10 minutes: under the 20 minute limit
        self.assertIsNone(watchdog.check(self.relay, self.state(alive=False)))
        self.assertIsNone(watchdog.check(self.relay, self.state(kind="BUILD")))
        self.assertIsNone(watchdog.check(self.relay, lambda relay, providers: {"alive": True}))
        with patch.object(appapi, "load_config", lambda: {"stuckMinutes": 0}):
            self.assertIsNone(watchdog.check(self.relay, self.state()))
        self.assertEqual((self.ended, self.skipped), ([], []))

    def test_a_failure_to_end_the_run_is_reported_not_raised(self):
        with patch.object(appapi, "end_test_run", lambda relay, note: {"ok": False, "error": "The test run is not running right now."}):
            result = watchdog.check(self.relay, self.state())
        self.assertFalse(result["ok"]); self.assertIsNone(watchdog.last_action(self.relay))

    def test_end_test_run_writes_the_reason_at_the_end_of_the_log_then_ends_only_the_run_tree(self):
        killed = []
        with patch.object(appapi, "_test_run_tree", lambda r: ([10, 11, 12], None)), patch.object(appapi.osops, "kill_pid", killed.append):
            result = REAL_END_TEST_RUN(self.relay, "RELAY NOTE: hung")
        self.assertEqual(result, {"ok": True, "killed": [10, 11, 12]}); self.assertEqual(killed, [12, 11, 10])         # children first
        self.assertTrue((self.relay / "relay-tests.log").read_text(encoding="utf-8").rstrip().endswith("RELAY NOTE: hung"))
        with patch.object(appapi, "_test_run_tree", lambda r: ([], {"ok": False, "killed": [], "error": "x"})), patch.object(appapi.osops, "kill_pid", killed.append):
            self.assertFalse(REAL_END_TEST_RUN(self.relay, "again")["ok"])
        self.assertNotIn("again", (self.relay / "relay-tests.log").read_text(encoding="utf-8"))                       # nothing written when nothing was ended


class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.cfg = {}
        for p in (patch.object(server.Handler, "relay", pathlib.Path(self.tmp.name)), patch.object(appapi, "load_config", lambda: dict(self.cfg)),
                  patch.object(appapi, "save_config", lambda c: self.cfg.update(c)), patch.object(server, "build_state", lambda relay, providers: {"alive": True, "phase": {"kind": "BUILD"}})):
            p.start(); self.addCleanup(p.stop)

    def serve(self, handler):
        http = server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close); self.addCleanup(http.shutdown)
        return "http://127.0.0.1:%d" % http.server_port

    def call(self, base, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=headers)) as r: return r.status, json.load(r)
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")

    def test_the_setting_is_read_changed_and_refused_when_it_makes_no_sense(self):
        base = self.serve(server.Handler)
        self.assertEqual(self.call(base, "/api/unstick"), (200, {"minutes": 20, "last": None}))
        self.assertEqual(self.call(base, "/api/unstick/settings", {"minutes": 30}), (200, {"ok": True, "minutes": 30}))
        self.assertEqual(self.call(base, "/api/unstick/settings", {"minutes": 9999})[0], 400)

    def test_ending_a_run_by_hand_is_refused_when_no_test_run_is_going(self):
        base = self.serve(server.Handler)
        code, out = self.call(base, "/api/unstick/run", {}); self.assertEqual(code, 400); self.assertFalse(out["ok"])

    def test_a_phone_cannot_use_it(self):
        base = self.serve(server.PhoneHandler)
        self.assertIn(self.call(base, "/api/unstick")[0], (401, 403))
        self.assertIn(self.call(base, "/api/unstick/run", {})[0], (401, 403))
        self.assertIn(self.call(base, "/api/unstick/settings", {"minutes": 0})[0], (401, 403))


class Page(unittest.TestCase):
    PAGE = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

    def test_the_warning_has_a_button_and_the_setting_is_there(self):
        for piece in ("data-unstick", "Investigate and fix", 'id="unstickmin"', "/api/unstick/run", "/api/unstick/settings", 'heading:"End this test run?"'):
            self.assertIn(piece, self.PAGE, piece)

    def test_the_app_starts_the_watchdog_and_the_build_includes_it(self):
        self.assertIn("watchdog.start(", (ROOT / "agent_relay_app.py").read_text(encoding="utf-8"))
        self.assertIn("watchdog.start(", (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8"))
        for script in ("build-app.ps1", "build-app.sh"):
            self.assertIn("--hidden-import watchdog", (ROOT / script).read_text(encoding="utf-8"), script)


if __name__ == "__main__":
    unittest.main()
