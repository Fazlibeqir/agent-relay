"""Role files: the owner can read and change what each AI role is told; AIs cannot; the rules stay in code."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import server  # noqa: E402

spec = importlib.util.spec_from_file_location("relay_roles_t", ROOT / "template/relay-roles.py")
roles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(roles)
BASH = shutil.which("bash")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "proj"; self.project.mkdir()
        self.appdata = Path(self.tmp.name) / "appdata"; self.appdata.mkdir()
        env = {"APPDATA": str(self.appdata), "XDG_CONFIG_HOME": str(self.appdata)}
        p = mock.patch.dict(os.environ, env); p.start(); self.addCleanup(p.stop)

    def put(self, level, role, data):
        base = (self.project / ".relay" / "roles") if level == "project" else (self.appdata / "AgentRelay" / "roles")
        base.mkdir(parents=True, exist_ok=True)
        (base / (role + ".md")).write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


class Resolving(Base):
    def test_project_beats_app_beats_built_in(self):
        self.assertEqual(roles.resolve("builder", "built in", self.project)["source"], "built-in")
        self.put("app", "builder", "from the app")
        self.assertEqual(roles.resolve("builder", "built in", self.project)["text"], "from the app")
        self.put("project", "builder", "from the project\r\n")
        r = roles.resolve("builder", "built in", self.project)
        self.assertEqual((r["source"], r["text"]), ("project", "from the project"))

    def test_unusable_files_are_ignored_with_a_reason_and_the_next_level_applies(self):
        self.put("app", "reviewer", "app text")
        for bad, why in ((b"   \n", "empty"), (b"x" * (roles.MAX_BYTES + 1), "larger"), (b"a\x00b", "not a text file"), (b"\xff\xfe\xfa", "UTF-8")):
            self.put("project", "reviewer", bad)
            r = roles.resolve("reviewer", "built in", self.project)
            self.assertEqual((r["source"], r["text"]), ("app", "app text"))
            self.assertTrue(any(why in p for p in r["problems"]), (why, r["problems"]))

    def test_the_command_line_prints_the_text_and_says_where_it_came_from(self):
        self.put("project", "builder", "Be brief.")
        r = subprocess.run([sys.executable, str(ROOT / "template/relay-roles.py"), "get", "builder"], cwd=self.project, capture_output=True, text=True,
                           env={**os.environ, "RELAY_ROLE_DEFAULT": "built in"})
        self.assertEqual((r.stdout, r.returncode), ("Be brief.", 0))
        self.assertIn("builder uses its project role file", r.stderr)
        r = subprocess.run([sys.executable, str(ROOT / "template/relay-roles.py"), "get", "cleaner"], cwd=self.project, capture_output=True, text=True, env={**os.environ, "RELAY_ROLE_DEFAULT": "x"})
        self.assertEqual(r.stdout, "x")


class Protection(Base):
    def test_a_change_an_ai_makes_is_put_back(self):
        self.put("project", "reviewer", "approved text")
        roles.snapshot(self.project)
        self.put("project", "reviewer", "weakened text")                       # an AI edits it
        self.put("project", "builder", "a new role file an AI wrote")           # or adds one
        self.assertEqual(roles.guard(self.project), ["builder.md", "reviewer.md"])
        self.assertEqual((self.project / ".relay/roles/reviewer.md").read_text(), "approved text")
        self.assertFalse((self.project / ".relay/roles/builder.md").exists())

    def test_a_deleted_role_file_comes_back(self):
        self.put("project", "reviewer", "approved text")
        roles.snapshot(self.project)
        (self.project / ".relay/roles/reviewer.md").unlink()
        self.assertEqual(roles.guard(self.project), ["reviewer.md"])
        self.assertTrue((self.project / ".relay/roles/reviewer.md").exists())

    def test_nothing_changed_means_nothing_to_report_and_the_cli_exits_zero_or_three(self):
        self.put("project", "reviewer", "approved text")
        run = lambda cmd: subprocess.run([sys.executable, str(ROOT / "template/relay-roles.py"), cmd], cwd=self.project, capture_output=True, text=True)
        self.assertEqual(run("snapshot").returncode, 0)
        self.assertEqual(run("guard").returncode, 0)
        self.put("project", "reviewer", "weakened")
        r = run("guard")
        self.assertEqual(r.returncode, 3)
        self.assertIn("put back", r.stderr)

    def test_without_a_snapshot_the_guard_does_nothing(self):
        self.put("project", "reviewer", "text")
        self.assertEqual(roles.guard(self.project), [])


@unittest.skipUnless(BASH, "needs bash")
class Shell(Base):
    def functions(self):
        lib = (ROOT / "template/relay-lib.sh").read_text(encoding="utf-8")
        m = re.search(r"(role_text\(\) \{.*?\n\}\nroles_snapshot\(\).*?\n\}\n)", lib, re.S)
        self.assertTrue(m, "role functions not found")
        return m.group(1)

    def bash(self, script):
        shutil.copyfile(ROOT / "template/relay-roles.py", self.project / "relay-roles.py")
        env = {**os.environ, "APPDATA": str(self.appdata), "XDG_CONFIG_HOME": str(self.appdata), "HOME": str(self.appdata)}
        r = subprocess.run([BASH, "-c", "log() { echo \"LOG: $*\" >&2; }\nrelay_runtime() { :; }\n" + self.functions() + "\n" + script], cwd=self.project, capture_output=True, text=True, env=env, timeout=60)
        return r.stdout, r.stderr

    def test_without_a_role_file_the_prompt_is_byte_identical(self):
        out, _ = self.bash('D="You are the implementer."; P="$D\nrest of the prompt"; printf %s "${P/"$D"/"$(role_text builder "$D")"}"')
        self.assertEqual(out, "You are the implementer.\nrest of the prompt")

    def test_a_project_role_file_replaces_only_the_role_sentence(self):
        self.put("project", "builder", "Write small commits.\nExplain each one.")
        out, err = self.bash('D="You are the implementer."; P="$D\nCOMMITTING: write the file"; printf %s "${P/"$D"/"$(role_text builder "$D")"}"')
        self.assertEqual(out, "Write small commits.\nExplain each one.\nCOMMITTING: write the file")      # the rules after it are untouched
        self.assertIn("LOG: roles: builder uses its project role file", err)

    def test_an_unusable_file_falls_back_to_the_built_in_text(self):
        self.put("project", "reviewer", b"")
        out, err = self.bash('role_text reviewer "You are the reviewer."')
        self.assertEqual(out, "You are the reviewer.")
        self.assertIn("ignored", err)

    def test_an_ai_that_edits_a_role_file_is_undone_and_reported(self):
        self.put("project", "reviewer", "approved")
        out, err = self.bash('roles_snapshot\necho weakened > .relay/roles/reviewer.md\nroles_guard\ncat .relay/roles/reviewer.md')
        self.assertEqual(out.strip(), "approved")
        self.assertIn("put back", err)


class Server(Base):
    def test_the_state_lists_every_role_with_its_source_and_both_levels(self):
        self.put("app", "reviewer", "app wide")
        with mock.patch.object(appapi, "relay_running", return_value=False):
            st = server.roles_state(self.project)
        self.assertEqual([r["role"] for r in st["roles"]], ["dispatcher", "builder", "reviewer", "cleaner"])
        rv = next(r for r in st["roles"] if r["role"] == "reviewer")
        self.assertEqual((rv["source"], rv["text"], rv["levels"]["app"]["text"], rv["levels"]["project"]["text"]), ("app", "app wide", "app wide", None))
        bd = next(r for r in st["roles"] if r["role"] == "builder")
        self.assertEqual((bd["source"], bd["text"]), ("built-in", server.ROLE_DEFAULTS["builder"]))

    def test_saving_writes_the_file_and_makes_it_the_protected_baseline(self):
        with mock.patch.object(appapi, "relay_running", return_value=False):
            ok, err = server.roles_write(self.project, "reviewer", "project", "Check the screenshots too.\r\nBe terse.")
        self.assertTrue(ok, err)
        self.assertEqual((self.project / ".relay/roles/reviewer.md").read_text(), "Check the screenshots too.\nBe terse.\n")
        self.assertTrue((self.project / ".relay/roles.snapshot/reviewer.md").exists())        # a later AI edit is compared with this

    def test_saving_is_refused_while_the_relay_runs_and_for_bad_text(self):
        with mock.patch.object(appapi, "relay_running", return_value=True):
            ok, err = server.roles_write(self.project, "reviewer", "project", "x")
        self.assertFalse(ok); self.assertIn("Stop the relay", err)
        with mock.patch.object(appapi, "relay_running", return_value=False):
            self.assertFalse(server.roles_write(self.project, "reviewer", "project", "   ")[0])
            self.assertFalse(server.roles_write(self.project, "reviewer", "project", "x" * (roles.MAX_BYTES + 1))[0])
            self.assertFalse(server.roles_write(self.project, "nonsense", "project", "x")[0])
            self.assertFalse(server.roles_write(self.project, "reviewer", "elsewhere", "x")[0])
            self.assertFalse(server.roles_write(None, "reviewer", "project", "x")[0])
        self.assertFalse((self.project / ".relay/roles/reviewer.md").exists())

    def test_the_app_wide_level_works_without_a_project_and_reset_removes_the_file(self):
        with mock.patch.object(appapi, "relay_running", return_value=False):
            self.assertTrue(server.roles_write(None, "builder", "app", "Everywhere text")[0])
            self.assertEqual(roles.resolve("builder", "x", self.project)["text"], "Everywhere text")
            self.assertTrue(server.roles_write(None, "builder", "app", None)[0])
        self.assertEqual(roles.resolve("builder", "x", self.project)["source"], "built-in")


class Wiring(unittest.TestCase):
    def test_the_file_runner_and_parallel_builders_use_role_text_and_every_ai_call_is_guarded(self):
        files = (ROOT / "template/relay-files.sh").read_text(encoding="utf-8")
        self.assertIn('role_text builder "$BUILD_ROLE_DEFAULT"', files)
        self.assertIn('role_text reviewer "$REVIEW_ROLE_DEFAULT"', files)
        self.assertIn('role_text builder "$BUILD_ROLE_DEFAULT"', (ROOT / "template/relay-parallel.sh").read_text(encoding="utf-8"))
        lib = (ROOT / "template/relay-lib.sh").read_text(encoding="utf-8")
        run = lib[lib.index("run() {"):lib.index("tool_run() {")]
        self.assertLess(run.index("roles_snapshot"), run.index("timeout --kill-after"))
        self.assertLess(run.index("timeout --kill-after"), run.index("roles_guard"))

    def test_the_built_in_texts_shown_in_the_app_are_the_ones_in_the_runner(self):
        files = (ROOT / "template/relay-files.sh").read_text(encoding="utf-8")
        self.assertIn('BUILD_ROLE_DEFAULT="%s"' % server.ROLE_DEFAULTS["builder"], files)
        self.assertIn('REVIEW_ROLE_DEFAULT="%s"' % server.ROLE_DEFAULTS["reviewer"], files)

    def test_the_rules_and_the_commit_denylist_stay_in_code(self):
        files = (ROOT / "template/relay-files.sh").read_text(encoding="utf-8")
        self.assertIn("HOUSE_RULES=", files)
        self.assertIn(".relay*", files)                       # the relay refuses to commit anything under .relay, role files included
        self.assertIn("Never tick a gate whose text starts with HUMAN", files)

    def test_the_helper_ships_with_updates_and_the_page_has_the_roles_section(self):
        self.assertIn('"relay-roles.py"', (ROOT / "dashboard/appapi.py").read_text(encoding="utf-8"))
        page = (ROOT / "dashboard/index.html").read_text(encoding="utf-8")
        for piece in ('id="roleform"', "/api/roles/save", "/api/roles/reset", "cannot remove them"):
            self.assertIn(piece, page)
        srv = (ROOT / "dashboard/server.py").read_text(encoding="utf-8")
        for piece in ('"/api/roles/save"', '"/api/roles/reset"', 'p == "/api/roles"'):
            self.assertIn(piece, srv)


if __name__ == "__main__":
    unittest.main()
