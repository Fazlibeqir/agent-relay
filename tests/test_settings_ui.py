"""The settings page: grouped sections, and the run options it added (automatic fixes, reviews per task, rounds without progress, wait time, advisor, parallel builders)."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import server  # noqa: E402

PAGE = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
BASH = shutil.which("bash")


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.relay = Path(self.tmp.name)
        (self.relay / "AGENTS.md").write_text("# x\n"); (self.relay / "relay.project.json").write_text(json.dumps({"testCommand": "true"}))
        (self.relay / "relay-files.sh").write_text("#!/usr/bin/env bash\n")
        shutil.copyfile(ROOT / "template" / "relay-settings.py", self.relay / "relay-settings.py")
        self.file = self.relay / "relay.settings.json"

    def shell(self):
        return subprocess.run([sys.executable, str(self.relay / "relay-settings.py"), "shell", str(self.file)], capture_output=True, text=True).stdout

    def check(self):
        return json.loads(subprocess.run([sys.executable, str(self.relay / "relay-settings.py"), "check", str(self.file)], capture_output=True, text=True).stdout or "{}")

    def page_save(self, body):
        return server.save_settings(self.relay, server.keep_unmanaged_settings(self.relay, body))


class RunOptions(Project):
    def test_the_defaults_reproduce_what_the_relay_did_before(self):
        out = self.shell()
        for line in ("S_MAX_REPAIRS='2'", "S_MAX_TASK_ROUNDS='6'", "S_MAX_STALLS='3'", "S_WAIT_ON_LIMIT='1800'"):
            self.assertIn(line, out)

    def test_chosen_values_reach_the_shell_and_the_wait_is_in_seconds(self):
        self.file.write_text(json.dumps({"maxRepairs": 0, "maxTaskRounds": 10, "maxStalls": 5, "waitOnLimitMinutes": 60}))
        out = self.shell()
        for line in ("S_MAX_REPAIRS='0'", "S_MAX_TASK_ROUNDS='10'", "S_MAX_STALLS='5'", "S_WAIT_ON_LIMIT='3600'"):
            self.assertIn(line, out)

    def test_out_of_range_or_wrong_type_values_are_refused(self):
        for key, bad in (("maxRepairs", 9), ("maxRepairs", -1), ("maxTaskRounds", 0), ("maxStalls", 11), ("waitOnLimitMinutes", 1), ("waitOnLimitMinutes", 9999), ("maxRepairs", "two"), ("maxStalls", True), ("maxRepairs", 1.5)):
            self.file.write_text(json.dumps({key: bad}))
            self.assertTrue(any(key in e for e in self.check().get("errors", [])), (key, bad))

    def test_the_page_saves_them_with_the_advisor_and_the_parallel_builders(self):
        ok, problems = self.page_save({"maxRepairs": 3, "maxTaskRounds": 8, "maxStalls": 4, "waitOnLimitMinutes": 15,
                                       "models": {"advisor": "claude-opus-5-5", "copilot": "auto"}, "parallel": {"workers": ["codex", "opencode"]}})
        self.assertTrue(ok, problems)
        saved = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual((saved["maxRepairs"], saved["maxTaskRounds"], saved["maxStalls"], saved["waitOnLimitMinutes"]), (3, 8, 4, 15))
        self.assertEqual(saved["models"]["advisor"], "claude-opus-5-5")
        self.assertEqual(saved["parallel"], {"workers": ["codex", "opencode"]})

    def test_a_save_that_names_a_bad_value_is_not_written(self):
        ok, problems = self.page_save({"maxRepairs": 99})
        self.assertFalse(ok)
        self.assertTrue(any("maxRepairs" in e for e in problems["errors"]))
        self.assertFalse(self.file.exists())

    def test_parallel_workers_are_kept_when_the_body_leaves_them_out(self):
        self.file.write_text(json.dumps({"mode": "parallel", "parallel": {"workers": ["codex", "copilot"]}}))
        ok, problems = self.page_save({"maxRepairs": 1})
        self.assertTrue(ok, problems)
        self.assertEqual(json.loads(self.file.read_text())["parallel"], {"workers": ["codex", "copilot"]})


@unittest.skipUnless(BASH, "needs bash")
class LoadIntoTheRelay(Project):
    def cfg_load(self, env=None, settings=None, opt_in=True):
        lib = (ROOT / "template" / "relay-lib.sh").read_text(encoding="utf-8")
        body = re.search(r"cfg_load\(\) \{.*?\n\}\n", lib, re.S).group(0)
        if settings is not None: self.file.write_text(json.dumps(settings))
        script = f'''
log() {{ :; }}
LAST_CFG_MSG=""; S_BUILDER_MODEL=auto; S_SOLO=0
for _v in MAX_REPAIRS MAX_TASK_ROUNDS MAX_STALLS SLEEP_ON_LIMIT; do if [ -n "${{!_v+x}}" ]; then eval "ENV_SET_$_v=1"; fi; done
MAX_REPAIRS="${{MAX_REPAIRS:-2}}"; MAX_TASK_ROUNDS="${{MAX_TASK_ROUNDS:-6}}"; MAX_STALLS="${{MAX_STALLS:-3}}"; SLEEP_ON_LIMIT="${{SLEEP_ON_LIMIT:-1800}}"
{body}
{"RELAY_RUN_OPTIONS_FROM_SETTINGS=1" if opt_in else ""}
cfg_load
echo "$MAX_REPAIRS $MAX_TASK_ROUNDS $MAX_STALLS $SLEEP_ON_LIMIT"
'''
        clean = {k: v for k, v in os.environ.items() if k not in ("MAX_REPAIRS", "MAX_TASK_ROUNDS", "MAX_STALLS", "SLEEP_ON_LIMIT", "RELAY_RUN_OPTIONS_FROM_SETTINGS")
                 and not k.startswith("ENV_SET_")}                           # a developer's own exports must not change what these tests see
        r = subprocess.run([BASH, "-c", script], cwd=self.relay, capture_output=True, text=True, env={**clean, **(env or {})}, timeout=60)
        return r.stdout.strip()

    def test_a_script_that_does_not_opt_in_keeps_the_values_it_set_itself(self):
        self.assertEqual(self.cfg_load(env={"MAX_REPAIRS": "0"}, settings={"maxRepairs": 4, "maxStalls": 9}, opt_in=False), "0 6 3 1800")

    def test_relay_files_opts_in_after_noting_which_variables_came_from_the_environment(self):
        sh = (ROOT / "template" / "relay-files.sh").read_text(encoding="utf-8")
        self.assertLess(sh.index("ENV_SET_$_v=1"), sh.index("RELAY_RUN_OPTIONS_FROM_SETTINGS=1"))
        self.assertLess(sh.index("RELAY_RUN_OPTIONS_FROM_SETTINGS=1"), sh.index('SLEEP_ON_LIMIT="${SLEEP_ON_LIMIT:-1800}"'))

    def test_the_settings_file_decides_and_a_change_applies_without_a_restart(self):
        self.assertEqual(self.cfg_load(settings={"maxRepairs": 4, "maxTaskRounds": 9, "maxStalls": 2, "waitOnLimitMinutes": 10}), "4 9 2 600")

    def test_no_settings_means_the_old_defaults(self):
        self.assertEqual(self.cfg_load(settings={}), "2 6 3 1800")

    def test_an_environment_variable_still_wins_over_the_file(self):
        self.assertEqual(self.cfg_load(env={"MAX_REPAIRS": "0", "SLEEP_ON_LIMIT": "120"}, settings={"maxRepairs": 4, "waitOnLimitMinutes": 10}), "0 6 3 120")


class Page(unittest.TestCase):
    def test_six_sections_in_plain_words(self):
        for sec in ("who", "mode", "backups", "fail", "perm", "adv"):
            self.assertIn('sec("%s","' % sec, PAGE, sec)
        for title in ("Who does the work", "How the work runs", "Backups and limits", "When something goes wrong", "Permissions", "Advanced"):
            self.assertIn('"%s"' % title, PAGE, title)

    def test_the_settings_are_tabs_not_one_long_page(self):
        for piece in ('id="settabs" class="subtabs" role="tablist"', "function buildSetTabs()", 'role="tabpanel"', 'setAttribute("role","tab")',
                      'ev.key==="ArrowRight"', 'ev.key==="ArrowLeft"', 'ev.key==="Home"', 'ev.key==="End"', 'b.setAttribute("aria-controls",t.id)'):
            self.assertIn(piece, PAGE, piece)
        for tab in ("Backups & limits", "When things go wrong", "AI tools & sign-ins", "Phones", '"Roles"'):
            self.assertIn(tab, PAGE, tab)
        self.assertNotIn('<details class="setsec"', PAGE)

    def test_the_tab_you_left_stays_selected_and_a_late_card_does_not_reset_it(self):
        self.assertIn('sessionStorage.setItem("settab",id)', PAGE)
        self.assertIn('sessionStorage.getItem("settab")', PAGE)
        self.assertIn("if(!own.length)return;", PAGE)                       # built before the settings arrived: wait, and do not remember a tab
        self.assertIn('access.dataset.available==="1"', PAGE)               # Project access is a tab only when it applies
        self.assertIn("if(window.buildSetTabs)buildSetTabs();", PAGE)

    def test_a_refresh_keeps_keyboard_focus_on_the_tab_and_every_panel_has_tab_panel_semantics(self):
        self.assertIn("const hadFocus=bar.contains(document.activeElement)?document.activeElement.dataset.t:null", PAGE)
        self.assertIn('if(hadFocus){const back=bar.querySelector(\'[data-t="\'+hadFocus+\'"]\');if(back)back.focus()}', PAGE)
        self.assertIn('tabs.forEach(t=>{t.el.setAttribute("role","tabpanel");t.el.setAttribute("aria-labelledby","tab-"+t.id)})', PAGE)

    def test_roles_keep_their_own_save_buttons_and_hide_the_settings_save_bar(self):
        self.assertIn("sb.hidden=!!t.noBar", PAGE)
        self.assertIn("noBar:true", PAGE)

    def test_the_tabs_wrap_on_a_normal_screen_and_scroll_on_a_phone(self):
        self.assertRegex(PAGE, r"\.subtabs\{display:flex;flex-wrap:wrap")
        self.assertIn("@media(max-width:640px){.subtabs{flex-wrap:nowrap;overflow-x:auto", PAGE)

    def test_the_save_bar_stays_on_screen_and_keeps_its_ids(self):
        self.assertIn(".setbar{position:sticky;top:0", PAGE)
        for ident in ("setsave", "setreload", "setdirty", "setnote", "setform", "setmsg"):
            self.assertIn('id="%s"' % ident, PAGE, ident)

    def test_every_new_option_has_a_control_and_is_sent_on_save(self):
        for ident in ("maxrepairs", "maxrounds", "maxstalls", "waitlimit", "fm_advisor", "pw_${p}"):
            self.assertIn(ident, PAGE, ident)
        for sent in ("body.maxRepairs", "body.maxTaskRounds", "body.maxStalls", "body.waitOnLimitMinutes", "advisor:$(\"#fm_advisor\").value", "body.parallel={workers:"):
            self.assertIn(sent, PAGE, sent)

    def test_work_mode_saves_as_soon_as_it_is_picked_and_does_not_mark_the_form_dirty(self):
        self.assertIn('post("/api/settings/mode",{mode:radio.value})', PAGE)
        self.assertIn("ev.stopPropagation()", PAGE)

    def test_the_settings_that_were_already_there_are_still_there(self):
        for ident in ("solo", "fbmax", "nearlimit", "fm_copilot", "fm_opencode", "ap_secrets", "judgerow", "p_judge", "data-role-backup", "data-limit-roles", "data-capabilities", "data-limit"):
            self.assertIn(ident, PAGE, ident)


if __name__ == "__main__":
    unittest.main()
