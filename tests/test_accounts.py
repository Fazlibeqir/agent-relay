"""More than one account for Claude Code or Codex: the app's list (accounts.py) and the relay's choice (template/relay-accounts.py)."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import accounts  # noqa: E402
import osops  # noqa: E402
import server  # noqa: E402

PICKER = ROOT / "template" / "relay-accounts.py"
BASH = shutil.which("bash")


class Relay(unittest.TestCase):
    """The relay's side: which account the next call uses. Runs the real script in a throwaway project folder."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.project = pathlib.Path(self.tmp.name) / "project"; self.project.mkdir()
        self.file = pathlib.Path(self.tmp.name) / "accounts.json"
        self.dirs = {}
        for name in ("work", "second", "gone"):
            d = pathlib.Path(self.tmp.name) / ("acct-" + name)
            if name != "gone": d.mkdir()
            self.dirs[name] = str(d)

    def write(self, **data): self.file.write_text(json.dumps(data), encoding="utf-8")

    def run_py(self, *args):
        env = {**os.environ, "RELAY_ACCOUNTS_FILE": str(self.file)}
        env.pop("RELAY_NEAR_LIMIT", None)
        r = subprocess.run([sys.executable, str(PICKER), *args], cwd=self.project, capture_output=True, text=True, encoding="utf-8", env=env, timeout=30)
        return r.returncode, r.stdout.strip("\r\n")

    def pick(self, tool="claude"):
        rc, out = self.run_py("pick", tool)
        return rc, out.split("\t") if out else []

    def limit(self, key, seconds):
        (self.project / ("relay-provider-%s.limit" % key)).write_text(str(int(time.time() + seconds)))

    def usage(self, key, used):
        (self.project / ("relay-usage-%s.json" % key)).write_text(json.dumps({"at": int(time.time()), "windows": [{"name": "five_hour", "used": used, "resetsAt": time.time() + 3600}]}))

    def extra(self, ident="work", **over):
        return dict({"id": ident, "label": ident.title(), "dir": self.dirs[ident], "enabled": True}, **over)

    def test_without_a_list_the_relay_behaves_as_it_always_did(self):
        self.assertEqual(self.pick(), (0, ["-", "Main", ""]))
        self.assertEqual(self.run_py("count", "claude"), (0, "1"))

    def test_a_damaged_file_means_main_only(self):
        self.file.write_text("{ not json")
        self.assertEqual(self.pick(), (0, ["-", "Main", ""]))
        self.file.write_text("[1, 2]")
        self.assertEqual(self.pick()[1][0], "-")

    def test_main_is_first_and_an_extra_is_used_when_main_waits_for_its_limit(self):
        self.write(claude=[self.extra("work")])
        self.assertEqual(self.pick()[1][0], "-")
        self.limit("claude", 600)                                   # main keeps the old file name
        rc, row = self.pick()
        self.assertEqual((rc, row[0], row[1]), (0, "work", "Work"))
        self.assertEqual(row[2], "CLAUDE_CONFIG_DIR=" + self.dirs["work"])

    def test_codex_accounts_use_codex_home(self):
        self.write(codex=[self.extra("work")]); self.limit("codex", 600)
        self.assertEqual(self.pick("codex")[1][2], "CODEX_HOME=" + self.dirs["work"])

    def test_accounts_are_tried_in_the_order_they_were_added(self):
        self.write(claude=[self.extra("work"), self.extra("second")]); self.limit("claude", 600); self.limit("claude@work", 600)
        self.assertEqual(self.pick()[1][0], "second")

    def test_when_every_account_waits_none_is_picked_and_the_tool_is_not_ready(self):
        self.write(claude=[self.extra("work")]); self.limit("claude", 600); self.limit("claude@work", 600)
        self.assertEqual(self.pick()[0], 1)
        self.assertEqual(self.run_py("ready", "claude")[0], 1)

    def test_a_limit_that_has_passed_no_longer_counts(self):
        self.write(claude=[self.extra("work")]); self.limit("claude", -5); self.limit("claude@work", -5)
        self.assertEqual(self.run_py("ready", "claude")[0], 0)
        self.assertEqual(self.pick()[1][0], "-")

    def test_one_account_with_room_keeps_the_tool_ready_while_another_waits(self):
        self.write(claude=[self.extra("work")]); self.limit("claude", 600)
        self.assertEqual(self.run_py("ready", "claude")[0], 0)

    def test_an_account_near_its_limit_is_passed_over_for_one_with_room(self):
        self.write(claude=[self.extra("work")]); self.usage("claude", 0.95)
        self.assertEqual(self.pick()[1][0], "work")
        self.assertEqual(self.run_py("near", "claude")[0], 1)       # the tool as a whole is not near: one account has room

    def test_when_every_account_is_near_the_first_is_still_used_and_the_tool_reports_near(self):
        self.write(claude=[self.extra("work")]); self.usage("claude", 0.95); self.usage("claude@work", 0.97)
        self.assertEqual(self.pick()[1][0], "-")
        rc, out = self.run_py("near", "claude")
        self.assertEqual(rc, 0); self.assertIn("other accounts are near", out)

    def test_near_with_only_the_main_account_says_what_the_old_check_said(self):
        self.usage("claude", 0.95)
        rc, out = self.run_py("near", "claude")
        self.assertEqual(rc, 0); self.assertIn("five hour usage is 95%", out); self.assertNotIn("other accounts", out)

    def test_main_can_be_left_out_and_an_extra_account_can_be_switched_off(self):
        self.write(useMain={"claude": False}, claude=[self.extra("work"), self.extra("second", enabled=False)])
        self.assertEqual(self.pick()[1][0], "work")
        self.assertEqual(self.run_py("count", "claude"), (0, "1"))

    def test_an_account_whose_folder_is_gone_or_whose_id_is_odd_is_skipped(self):
        self.write(useMain={"claude": False}, claude=[self.extra("gone"), {"id": "../x", "label": "Bad", "dir": self.dirs["work"]}, self.extra("second")])
        self.assertEqual(self.pick()[1][0], "second")

    def test_nothing_usable_listed_falls_back_to_main(self):
        self.write(useMain={"claude": False}, claude=[self.extra("gone")])
        self.assertEqual(self.pick()[1][0], "-")

    def test_other_tools_have_no_accounts(self):
        self.write(claude=[self.extra("work")]); self.limit("claude", 600)
        self.assertEqual(self.pick("copilot")[1][0], "-")

    def test_a_label_cannot_break_the_tab_separated_answer(self):
        self.write(claude=[self.extra("work", label="Work\tteam\nnight")]); self.limit("claude", 600)
        rc, row = self.pick()
        self.assertEqual(len(row), 3); self.assertEqual(row[1], "Work team night")


FAKE_CLAUDE = """#!/usr/bin/env bash
cat >/dev/null
printf '%s\\n' "$CLAUDE_CONFIG_DIR" >> "$FAKE_CALLS"
if [ -z "$CLAUDE_CONFIG_DIR" ] && [ -n "$FAKE_MAIN_LIMITED" ]; then
  echo '{"type":"result","is_error":true,"result":"You have hit your usage limit. Your limit resets at 11pm."}'
elif [ -n "$FAKE_ALL_LIMITED" ]; then
  echo '{"type":"result","is_error":true,"result":"You have hit your usage limit. Your limit resets at 11pm."}'
else
  [ -n "$FAKE_EVENT" ] && echo "$FAKE_EVENT"
  echo '{"type":"result","is_error":false,"result":"built by the call that ran"}'
fi
"""


FAKE_CODEX = """#!/usr/bin/env bash
cat >/dev/null
printf '%s\n' "$CODEX_HOME" >> "$FAKE_CALLS"
if [ -z "$CODEX_HOME" ] && [ -n "$FAKE_MAIN_LIMITED" ]; then echo "You've hit your usage limit. Try again in 3 hours."; exit 1; fi
echo "codex built it"
"""


@unittest.skipUnless(BASH, "needs bash")
class Shell(unittest.TestCase):
    """The real relay-lib.sh (tool_run and friends) driven against a fake `claude`, to see which account each call really uses."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = pathlib.Path(self.tmp.name)
        self.project, self.bin, self.work = base / "proj", base / "bin", base / "acct-work"
        for d in (self.project, self.bin, self.work): d.mkdir()
        for name in ("relay-accounts.py", "relay-usage.py", "relay-claude-result.py", "relay-limits.py"):
            shutil.copyfile(ROOT / "template" / name, self.project / name)
        fake = self.bin / "claude"; fake.write_text(FAKE_CLAUDE, encoding="utf-8", newline="\n")
        codex = self.bin / "codex"; codex.write_text(FAKE_CODEX, encoding="utf-8", newline="\n")
        for stub in (fake, codex): stub.chmod(0o755)         # Linux will not run a stub that is not executable
        self.calls = base / "calls.txt"; self.accounts = base / "accounts.json"
        self.write_accounts()

    def write_accounts(self, items=None):
        items = [{"id": "work", "label": "Work", "dir": str(self.work), "enabled": True}] if items is None else items
        self.accounts.write_text(json.dumps({"claude": items}), encoding="utf-8")

    def drive(self, script, **env):
        for fake in ("claude", "codex"): self.assertTrue((self.bin / fake).is_file(), "the fake " + fake + " must exist, or the real tool would run")
        lib = pathlib.Path(os.environ.get("RELAY_LIB_UNDER_TEST") or ROOT / "template" / "relay-lib.sh").as_posix()   # RELAY_LIB_UNDER_TEST: check a project's own copy
        head = ('LOG=relay.log; : > $LOG; log() { echo "LOG: $*"; }; LIMIT_RE="usage limit|limit resets"; SLEEP_ON_LIMIT=1800; AGENT_TIMEOUT=60; TASK_FILE=t.md; '
                'CODEX_BIN=""; CODEX_ARGS=(); CODEX_PICK=(); CODEX_MODELS_CACHE=x; CLAUDE_MODEL=m; S_ADVISOR=a; FALLBACKS=""; S_FALLBACKS=""; COPILOT_BIN=""\nsource "%s"\nROLE_NOW=dispatcher\n' % lib)
        e = {**os.environ, "RELAY_ACCOUNTS_FILE": str(self.accounts), "FAKE_CALLS": str(self.calls), "PATH": str(self.bin) + os.pathsep + os.environ["PATH"]}
        for k in ("FAKE_MAIN_LIMITED", "FAKE_ALL_LIMITED", "FAKE_EVENT", "RELAY_NEAR_LIMIT"): e.pop(k, None)
        e.update(env)
        r = subprocess.run([BASH, "-c", head + script], cwd=self.project, capture_output=True, text=True, encoding="utf-8", env=e, timeout=120)
        return r.stdout.strip()

    def called(self): return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    def test_a_limit_on_the_main_account_is_answered_by_the_next_account_not_by_another_ai(self):
        out = self.drive('tool_run claude "do it" auto high; echo "rc=$?"; echo "OUT=$LAST_OUT"', FAKE_MAIN_LIMITED="1")
        self.assertIn("rc=0", out); self.assertIn("OUT=built by the call that ran", out)
        self.assertEqual(self.called(), ["", str(self.work)])               # main first, then the work account's own folder
        self.assertIn("trying the next account", out)
        self.assertTrue((self.project / "relay-provider-claude.limit").is_file())          # main keeps the old file name
        self.assertFalse((self.project / "relay-provider-claude@work.limit").exists())

    def test_the_next_call_goes_straight_to_the_account_that_has_room(self):
        self.drive('tool_run claude "one" auto high; tool_run claude "two" auto high', FAKE_MAIN_LIMITED="1")
        self.assertEqual(self.called(), ["", str(self.work), str(self.work)])

    def test_when_every_account_is_at_its_limit_the_call_reports_a_limit_and_the_tool_is_not_ready(self):
        out = self.drive('tool_run claude "do it" auto high; echo "rc=$?"; provider_ready claude && echo READY || echo NOT-READY', FAKE_ALL_LIMITED="1")
        self.assertIn("rc=2", out); self.assertIn("NOT-READY", out)
        self.assertTrue((self.project / "relay-provider-claude.limit").is_file()); self.assertTrue((self.project / "relay-provider-claude@work.limit").is_file())
        self.assertEqual(len(self.called()), 2)                              # each account was tried once, no loop

    def test_without_a_list_nothing_changes(self):
        self.accounts.unlink()
        out = self.drive('tool_run claude "do it" auto high; echo "rc=$?"', FAKE_MAIN_LIMITED="1")
        self.assertIn("rc=2", out); self.assertEqual(self.called(), [""])

    def test_a_call_with_room_on_main_never_touches_the_other_account(self):
        out = self.drive('tool_run claude "do it" auto high; echo "rc=$?"')
        self.assertIn("rc=0", out); self.assertEqual(self.called(), [""])

    def test_usage_is_kept_per_account(self):
        event = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": time.time() + 7200, "rateLimitType": "five_hour", "utilization": 0.4,
                            "unifiedWindows": {"five_hour": {"utilization": 0.4, "resetsAt": time.time() + 7200, "status": "allowed"}}}})
        self.drive('tool_run claude "one" auto high', FAKE_MAIN_LIMITED="1", FAKE_EVENT=event)
        self.assertTrue((self.project / "relay-usage-claude@work.json").is_file())          # the work account's reading
        self.assertFalse((self.project / "relay-usage-claude.json").exists())

    def test_near_is_reported_only_when_every_account_is_near(self):
        (self.project / "relay-usage-claude.json").write_text(json.dumps({"at": 1, "windows": [{"name": "five_hour", "used": 0.95, "resetsAt": time.time() + 3600}]}))
        self.assertIn("NO", self.drive('provider_near claude && echo YES || echo NO'))
        (self.project / "relay-usage-claude@work.json").write_text(json.dumps({"at": 1, "windows": [{"name": "five_hour", "used": 0.96, "resetsAt": time.time() + 3600}]}))
        self.assertIn("YES", self.drive('provider_near claude && echo YES || echo NO'))

    def test_a_call_picks_the_account_with_room_when_main_is_near_its_limit(self):
        (self.project / "relay-usage-claude.json").write_text(json.dumps({"at": 1, "windows": [{"name": "five_hour", "used": 0.95, "resetsAt": time.time() + 3600}]}))
        self.drive('S_NEAR_LIMIT=0.9; tool_run claude "one" auto high')
        self.assertEqual(self.called(), [str(self.work)])

    def test_the_direct_codex_path_also_moves_to_the_next_codex_account(self):
        home = self.work.parent / "codex-second"; home.mkdir()
        self.accounts.write_text(json.dumps({"codex": [{"id": "second", "label": "Second", "dir": str(home), "enabled": True}]}), encoding="utf-8")
        out = self.drive('CODEX_BIN=codex; ROLE_NOW=builder; codex_run "build it"; echo "rc=$?"', FAKE_MAIN_LIMITED="1")
        self.assertIn("rc=0", out)
        self.assertEqual(self.called(), ["", str(home)])
        self.assertIn("trying the next account", out)
        self.assertTrue((self.project / "relay-provider-codex.limit").is_file())

    def test_other_tools_are_untouched(self):
        out = self.drive('acct_pick copilot; echo "id=[$ACCT_ID] env=[${ACCT_ENV[*]}]"; provider_ready copilot && echo READY')
        self.assertIn("id=[] env=[]", out); self.assertIn("READY", out)


class App(unittest.TestCase):
    """The app's side: the list, the folders, the sign-in terminal."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = pathlib.Path(self.tmp.name)
        for p in (patch.object(accounts, "FILE", base / "accounts.json"), patch.object(accounts, "ROOT", base / "accounts"),
                  patch.object(accounts, "_check", lambda tool, folder: True)):
            p.start(); self.addCleanup(p.stop)
        accounts.CACHE.clear(); self.addCleanup(accounts.CACHE.clear)

    def test_the_main_account_is_always_listed_first_and_cannot_be_removed(self):
        rows = accounts.listing()["claude"]
        self.assertEqual((rows[0]["id"], rows[0]["main"], rows[0]["enabled"]), ("-", True, True))
        with self.assertRaises(ValueError): accounts.remove("claude", "-")

    def test_adding_makes_its_own_folder_and_the_relay_script_can_read_the_list(self):
        row = accounts.add("claude", "Work")
        self.assertEqual(row["id"], "work")
        folder = accounts.ROOT / "claude-work"
        self.assertTrue(folder.is_dir())
        saved = json.loads(accounts.FILE.read_text(encoding="utf-8"))
        self.assertEqual(saved["claude"][0], {"id": "work", "label": "Work", "dir": str(folder), "enabled": True})
        out = subprocess.run([sys.executable, str(PICKER), "count", "claude"], capture_output=True, text=True, env={**os.environ, "RELAY_ACCOUNTS_FILE": str(accounts.FILE)}).stdout.strip()
        self.assertEqual(out, "2")

    def test_names_must_be_short_and_new(self):
        for bad in ("", "   ", "x" * 41, "Main", "main account"):
            with self.assertRaises(ValueError, msg=repr(bad)): accounts.add("claude", bad)
        accounts.add("claude", "Work")
        with self.assertRaises(ValueError): accounts.add("claude", "work")
        accounts.add("codex", "Work")                                 # the same name for the other tool is fine
        with self.assertRaises(ValueError): accounts.add("copilot", "Work")

    def test_two_labels_that_give_the_same_id_still_get_their_own_folders(self):
        a = accounts.add("claude", "Team A!"); b = accounts.add("claude", "Team A?")
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(len({p.name for p in accounts.ROOT.iterdir()}), 2)

    def test_there_is_a_limit_on_extra_accounts(self):
        for i in range(accounts.MAX_EXTRA): accounts.add("claude", "Acct %d" % i)
        with self.assertRaises(ValueError): accounts.add("claude", "One more")

    def test_removing_deletes_the_login_folder_this_app_made(self):
        accounts.add("codex", "Work")
        folder = accounts.ROOT / "codex-work"; (folder / "auth.json").write_text("{}")
        accounts.remove("codex", "work")
        self.assertFalse(folder.exists()); self.assertEqual(accounts.load()["codex"], [])

    def test_removing_never_deletes_a_folder_outside_the_apps_accounts_folder(self):
        outside = pathlib.Path(self.tmp.name) / "my-real-config"; outside.mkdir(); (outside / "keep.txt").write_text("keep")
        accounts._save({**accounts._empty(), "claude": [{"id": "odd", "label": "Odd", "dir": str(outside), "enabled": True}]})
        accounts.remove("claude", "odd")
        self.assertTrue((outside / "keep.txt").is_file())
        self.assertEqual(accounts.load()["claude"], [])

    def test_switching_an_account_off_and_main_off(self):
        accounts.add("claude", "Work")
        accounts.set_enabled("claude", "work", False); accounts.set_enabled("claude", "-", False)
        rows = accounts.listing()["claude"]
        self.assertEqual([r["enabled"] for r in rows], [False, False])
        with self.assertRaises(ValueError): accounts.set_enabled("claude", "nope", True)

    def test_a_damaged_list_is_read_as_empty_and_odd_entries_are_dropped(self):
        accounts.FILE.write_text("{ nope")
        self.assertEqual(accounts.load(), accounts._empty())
        accounts.FILE.write_text(json.dumps({"claude": [{"id": 5}, "x", {"id": "a", "label": "A", "dir": "d"}], "useMain": {"claude": False}}))
        data = accounts.load()
        self.assertEqual([i["id"] for i in data["claude"]], ["a"]); self.assertFalse(data["useMain"]["claude"])

    def test_signing_in_opens_the_tools_own_login_pointed_at_that_accounts_folder(self):
        accounts.add("claude", "Work")
        calls = []
        with patch.object(accounts, "_tool_path", lambda t: "C:/bin/claude.exe"), patch.object(accounts.osops, "IS_WIN", True), \
             patch.object(accounts.osops, "open_terminal_keep_shell", lambda title, line: (calls.append((title, line)) or (True, ""))):
            ok, message = accounts.sign_in("claude", "work")
        self.assertTrue(ok); self.assertIn("Work", message)
        title, line = calls[0]
        self.assertIn("CLAUDE_CONFIG_DIR=" + str(accounts.ROOT / "claude-work"), line)
        self.assertTrue(line.endswith('"C:/bin/claude.exe" "auth" "login"'), line)

    def test_signing_in_to_codex_uses_codex_home_and_a_missing_tool_is_explained(self):
        accounts.add("codex", "Second")
        calls = []
        with patch.object(accounts, "_tool_path", lambda t: "/usr/bin/codex"), patch.object(accounts.osops, "IS_WIN", False), \
             patch.object(accounts.osops, "open_terminal_keep_shell", lambda title, line: (calls.append(line) or (True, ""))):
            accounts.sign_in("codex", "second")
        self.assertTrue(calls[0].startswith("CODEX_HOME="))
        with patch.object(accounts, "_tool_path", lambda t: None):
            ok, message = accounts.sign_in("codex", "second")
        self.assertFalse(ok); self.assertIn("not installed", message)
        self.assertFalse(accounts.sign_in("codex", "nope")[0])

    def test_status_is_checked_against_the_accounts_own_folder_and_only_yes_or_no_is_kept(self):
        accounts.add("claude", "Work")
        seen = []
        with patch.object(accounts, "_check", lambda tool, folder: (seen.append((tool, folder)) or (folder != ""))):
            rows = accounts.listing()["claude"]
        self.assertEqual([r["signedIn"] for r in rows], [False, True])
        self.assertEqual(seen[1][1], str(accounts.ROOT / "claude-work"))
        self.assertEqual(set(rows[1]), {"id", "label", "main", "enabled", "signedIn"})            # no email, no name, no token


class Routes(unittest.TestCase):
    """The app's routes, against a throwaway list. A sign-in terminal is never opened here."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = pathlib.Path(self.tmp.name)
        for p in (patch.object(accounts, "FILE", base / "accounts.json"), patch.object(accounts, "ROOT", base / "accounts"),
                  patch.object(accounts, "_check", lambda tool, folder: True), patch.object(server.Handler, "relay", None)):
            p.start(); self.addCleanup(p.stop)
        accounts.CACHE.clear(); self.addCleanup(accounts.CACHE.clear)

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

    def test_list_add_switch_off_and_remove_through_the_routes(self):
        base = self.serve(server.Handler)
        code, out = self.call(base, "/api/accounts?check=0")
        self.assertEqual(code, 200); self.assertIsNone(out["accounts"]["claude"][0]["signedIn"])      # no status command ran
        code, out = self.call(base, "/api/accounts"); self.assertTrue(out["accounts"]["claude"][0]["signedIn"])
        code, out = self.call(base, "/api/accounts/add", {"tool": "claude", "label": "Work"}); self.assertEqual((code, out["account"]["id"]), (200, "work"))
        code, out = self.call(base, "/api/accounts/enable", {"tool": "claude", "id": "work", "enabled": False}); self.assertEqual(code, 200)
        self.assertFalse(self.call(base, "/api/accounts?check=0")[1]["accounts"]["claude"][1]["enabled"])
        folder = accounts.ROOT / "claude-work"; self.assertTrue(folder.is_dir())
        code, out = self.call(base, "/api/accounts/remove", {"tool": "claude", "id": "work"}); self.assertEqual(code, 200)
        self.assertFalse(folder.exists()); self.assertEqual(len(self.call(base, "/api/accounts?check=0")[1]["accounts"]["claude"]), 1)

    def test_bad_requests_are_a_clear_refusal_and_the_main_account_stays(self):
        base = self.serve(server.Handler)
        for path, body in (("/api/accounts/add", {"tool": "gemini", "label": "x"}), ("/api/accounts/add", {"tool": "codex", "label": ""}),
                           ("/api/accounts/remove", {"tool": "claude", "id": "-"}), ("/api/accounts/signin", {"tool": "claude", "id": "nope"}),
                           ("/api/accounts/enable", {"tool": "claude", "id": "nope", "enabled": True})):
            code, out = self.call(base, path, body); self.assertEqual(code, 400, path); self.assertFalse(out["ok"], path)
        self.assertEqual(self.call(base, "/api/accounts/nothing", {})[0], 404)

    def test_signing_in_opens_the_terminal_with_the_accounts_folder(self):
        base = self.serve(server.Handler)
        self.call(base, "/api/accounts/add", {"tool": "codex", "label": "Second"})
        calls = []
        with patch.object(accounts.osops, "open_terminal_keep_shell", lambda title, line: (calls.append(line) or (True, ""))), patch.object(accounts, "_tool_path", lambda t: "codex"):
            code, out = self.call(base, "/api/accounts/signin", {"tool": "codex", "id": "second"})
        self.assertEqual((code, out["ok"]), (200, True)); self.assertIn("codex-second", calls[0])

    def test_a_phone_cannot_see_or_change_accounts(self):
        base = self.serve(server.PhoneHandler)
        code, _ = self.call(base, "/api/accounts"); self.assertIn(code, (401, 403))
        for path in ("/api/accounts/add", "/api/accounts/signin", "/api/accounts/enable", "/api/accounts/remove"):
            code, _ = self.call(base, path, {"tool": "claude", "label": "x", "id": "-"}); self.assertIn(code, (401, 403), path)
        self.assertFalse(accounts.FILE.exists())


class Page(unittest.TestCase):
    PAGE = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

    def test_the_accounts_section_and_its_confirmations_are_there(self):
        for piece in ('id="acctbox"', "More than one account", "data-acct-add", "data-acct-signin", "data-acct-remove", "data-acct-use", "/api/accounts/signin", 'heading:"Remove the "'):
            self.assertIn(piece, self.PAGE, piece)

    def test_the_build_and_the_project_copy_include_the_new_files(self):
        for script in ("build-app.ps1", "build-app.sh"):
            self.assertIn("--hidden-import accounts", (ROOT / script).read_text(encoding="utf-8"), script)
        import appapi
        self.assertIn("relay-accounts.py", appapi.RELAY_FILES)


if __name__ == "__main__":
    unittest.main()
