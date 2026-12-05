import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import appapi


class AccessFixture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        with patch.object(appapi, "APPDATA", root / "appdata"):
            result = appapi.create_project("Team", str(root), workspace_idea="Fixture")
        self.assertTrue(result["ok"], result)
        self.project = Path(result["path"])
        self.launcher = root / "mock-ai"
        self.launcher.write_text("mock executable")
        for substitute in (
            patch.object(appapi, "access_launcher", return_value=str(self.launcher)),
            patch.object(appapi, "relay_tree", return_value=([], [])),
            patch.dict(os.environ, {"RELAY_ACCESS_CLI": str(self.launcher)}),
        ):
            substitute.start()
            self.addCleanup(substitute.stop)
        self.runtime = appapi.runtime_for(self.project)


class ProjectAccessTests(AccessFixture):
    def test_challenge_must_be_read_and_written_and_checks_are_project_local(self):
        def copy_challenge(provider, launcher, folder, prompt, model):
            self.assertEqual(provider, "codex")
            self.assertEqual(folder.parent, self.project / ".relay")
            self.assertTrue((folder / ".git").is_dir())
            self.assertFalse((folder / "README.md").exists())
            answer = (folder / "input.txt").read_bytes()
            self.assertNotIn(answer.decode(), prompt)
            (folder / "result.txt").write_bytes(answer)
            return True

        with patch.object(appapi, "_run_access_check", side_effect=copy_challenge):
            result = appapi.check_project_access(self.project, "codex")
        self.assertTrue(result["passed"], result)
        self.assertEqual(self.runtime.access_status("codex"), "passed")
        self.assertEqual(self.runtime.access_status("claude"), "unchecked")
        self.assertFalse(list((self.project / ".relay").glob("access-*")))
        self.assertFalse((self.project / ".relay.lock").exists())
        self.assertTrue(self.runtime.eligible("builder", "codex", "auto")[0])

    def test_successful_program_exit_without_file_blocks_assignment(self):
        with patch.object(appapi, "_run_access_check", return_value=True):
            self.assertFalse(appapi.check_project_access(self.project, "claude")["passed"])
        eligible, reason = self.runtime.eligible("reviewer", "claude", "claude-fixture")
        self.assertFalse(eligible)
        self.assertIn("access check failed", reason)
        self.assertTrue(self.runtime.eligible("builder", "codex", "auto")[0])

    def test_passed_only_mode_rejects_unknown_and_replaced_launchers(self):
        self.runtime.set_access_policy(True)
        self.assertFalse(self.runtime.eligible("builder", "codex", "auto")[0])
        self.runtime.record_access("codex", self.launcher, True)
        self.assertTrue(self.runtime.eligible("builder", "codex", "auto")[0])
        with patch.dict(os.environ, {"RELAY_ACCESS_CLI": str(self.launcher) + "-other"}):
            self.assertFalse(self.runtime.eligible("builder", "codex", "auto")[0])
        self.launcher.write_text("updated mock executable")
        self.assertEqual(self.runtime.access_status("codex"), "unchecked")
        self.assertFalse(self.runtime.eligible("builder", "codex", "auto")[0])

    def test_running_and_custom_projects_are_skipped_without_invoking_ai(self):
        with patch.object(appapi, "_run_access_check") as run:
            with patch.object(appapi, "relay_tree", return_value=([17], [17])):
                self.assertIn("Stop Relay", appapi.check_project_access(self.project, "codex")["error"])
            (self.project / "relay.sh").write_text("# Custom workflow\n")
            self.assertFalse(appapi.project_access(self.project)["supported"])
            self.assertFalse(appapi.check_project_access(self.project, "codex")["ok"])
            run.assert_not_called()

    def test_backup_cli_checks_use_project_models_and_read_write_tools(self):
        config = self.runtime.config()
        config["models"].update(opencode="example/fixture-model", copilot="fixture-reviewer")
        (self.project / "relay.settings.json").write_text(json.dumps(config), encoding="utf-8")

        for provider, model in (("opencode", "example/fixture-model"), ("copilot", "fixture-reviewer")):
            with self.subTest(provider=provider), patch.dict(os.environ, {provider.upper() + "_MODEL": ""}):
                original = subprocess.Popen

                def launch(command, **kwargs):
                    if command[0] != str(self.launcher):
                        return original(command, **kwargs)
                    cwd, env = kwargs["cwd"], kwargs["env"]
                    self.assertIn(model, command)
                    self.assertNotIn("--allow-all", command)
                    if provider == "opencode":
                        self.assertIn("--pure", command)
                        self.assertEqual(json.loads(env["OPENCODE_PERMISSION"])["*"], "deny")
                    else:
                        self.assertIn("--available-tools=view,create,edit,apply_patch", command)
                        self.assertIn("--disable-builtin-mcps", command)
                    (cwd / "result.txt").write_bytes((cwd / "input.txt").read_bytes())
                    return process.return_value

                with patch.object(appapi.subprocess, "Popen", side_effect=launch) as process:
                    spawn = process.return_value
                    spawn.__enter__.return_value = spawn
                    spawn.returncode = 0
                    self.assertTrue(appapi.check_project_access(self.project, provider)["passed"])
                self.assertEqual(self.runtime.access_status(provider), "passed")


if __name__ == "__main__":
    unittest.main()


class ConnectorAndTestChecks(AccessFixture):
    """Verified access to the project's real resource, the project's test command, and the role-by-tool view."""

    def setUp(self):
        super().setUp()
        project_file = self.project / "relay.project.json"
        data = json.loads(project_file.read_text(encoding="utf-8")) if project_file.exists() else {}
        data["testCommand"] = "python -m unittest"
        data["connectorChecks"] = {"notion": {"resource": "https://notion.example/board", "expect": "Project X board", "roles": ["reviewer"]}}
        project_file.write_text(json.dumps(data), encoding="utf-8")

    def reads_board(self, text):
        def run(provider, launcher, folder, prompt, model, capability, read_tools):
            self.assertEqual(capability, "notion")
            self.assertIn("https://notion.example/board", prompt)
            self.assertIn("Do not create, edit", prompt)
            self.assertFalse((folder / "input.txt").exists())
            (folder / "result.txt").write_text(text, encoding="utf-8")
            return True
        return patch.object(appapi, "_run_connector_check", side_effect=run)

    def row(self, role, provider):
        return next(r for r in appapi.project_access(self.project)["routing"] if r["role"] == role and r["provider"] == provider)

    def test_board_is_read_only_when_the_expected_text_comes_back(self):
        with self.reads_board("Project X board\nT01 is next"):
            self.assertTrue(appapi.check_project_access(self.project, "codex", "notion")["passed"])
        with self.reads_board("I could not open that page"):
            self.assertFalse(appapi.check_project_access(self.project, "claude", "notion")["passed"])
        self.assertEqual(self.runtime.connector_status("codex", "notion"), "passed")
        self.assertEqual(self.runtime.connector_status("claude", "notion"), "failed")
        self.assertEqual(self.runtime.connector_status("copilot", "notion"), "unchecked")
        self.assertFalse(list((self.project / ".relay").glob("access-*")))
        self.assertFalse((self.project / ".relay.lock").exists())

    def test_unknown_connector_is_refused_without_calling_the_ai(self):
        with patch.object(appapi, "_run_connector_check") as run:
            self.assertFalse(appapi.check_project_access(self.project, "codex", "slack")["ok"])
            run.assert_not_called()

    def test_tool_that_cannot_read_the_board_is_skipped_for_the_review_and_still_builds(self):
        with self.reads_board("Project X board"):
            appapi.check_project_access(self.project, "codex", "notion")
        with self.reads_board("nothing"):
            appapi.check_project_access(self.project, "claude", "notion")
        self.assertTrue(self.runtime.eligible("reviewer", "codex", "codex-fixture")[0])
        ok, reason = self.runtime.eligible("reviewer", "claude", "claude-fixture")
        self.assertFalse(ok)
        self.assertIn("cannot reach the notion resource", reason)
        self.assertTrue(self.runtime.eligible("builder", "claude", "claude-fixture")[0])          # the board is only needed by the roles that read it
        ok, reason = self.runtime.eligible("reviewer", "copilot", "copilot-fixture")
        self.assertFalse(ok)
        self.assertIn("missing capabilities: notion", reason)

    def test_routing_shows_passed_failed_and_unchecked_with_the_reason(self):
        with self.reads_board("Project X board"):
            appapi.check_project_access(self.project, "codex", "notion")
        with self.reads_board("nothing"):
            appapi.check_project_access(self.project, "claude", "notion")
        with patch.object(appapi, "_run_access_check", side_effect=lambda p, l, folder, *a: (folder / "result.txt").write_bytes((folder / "input.txt").read_bytes()) or True):
            appapi.check_project_access(self.project, "codex")
        self.assertEqual(self.row("reviewer", "codex")["status"], "passed")
        self.assertEqual(self.row("reviewer", "codex")["reason"], "")
        self.assertEqual(self.row("reviewer", "claude")["status"], "failed")
        self.assertIn("access check failed", self.row("reviewer", "claude")["reason"])
        self.assertEqual(self.row("reviewer", "copilot")["status"], "failed")
        self.assertIn("missing capabilities: notion", self.row("reviewer", "copilot")["reason"])
        self.assertEqual(self.row("builder", "copilot")["status"], "unchecked")
        self.assertEqual(self.row("builder", "copilot")["reason"], "")
        self.assertEqual(appapi.project_access(self.project)["connectors"][0]["id"], "notion")

    def test_passed_only_mode_names_the_connector_check_that_is_missing(self):
        self.runtime.record_access("codex", self.launcher, True)
        self.runtime.set_access_policy(True)
        ok, reason = self.runtime.eligible("reviewer", "codex", "codex-fixture")
        self.assertFalse(ok)
        self.assertIn("missing capabilities: notion", reason)
        with self.reads_board("Project X board"):
            appapi.check_project_access(self.project, "codex", "notion")
        self.assertTrue(self.runtime.eligible("reviewer", "codex", "codex-fixture")[0])

    def test_test_command_is_checked_in_the_project_and_forgotten_when_changed(self):
        self.assertEqual(appapi.project_access(self.project)["tests"]["status"], "unchecked")
        with patch.object(appapi, "_run_test_command", return_value=(False, "FAILED (failures=2)")) as run:
            result = appapi.check_project_tests(self.project)
            self.assertEqual(run.call_args.args[:2], (self.project.resolve(), "python -m unittest"))
        self.assertFalse(result["passed"])
        self.assertEqual(result["access"]["tests"]["status"], "failed")
        self.assertIn("failures=2", result["access"]["tests"]["detail"])
        with patch.object(appapi, "_run_test_command", return_value=(True, "")):
            self.assertEqual(appapi.check_project_tests(self.project)["access"]["tests"]["status"], "passed")
        project_file = self.project / "relay.project.json"
        data = json.loads(project_file.read_text(encoding="utf-8"))
        data["testCommand"] = "python -m unittest -v"
        project_file.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(appapi.project_access(self.project)["tests"]["status"], "unchecked")
        self.assertFalse((self.project / ".relay.lock").exists())

    def test_test_command_check_needs_a_command_and_a_stopped_relay(self):
        with patch.object(appapi, "_run_test_command") as run:
            with patch.object(appapi, "relay_tree", return_value=([17], [17])):
                self.assertIn("Stop Relay", appapi.check_project_tests(self.project)["error"])
            project_file = self.project / "relay.project.json"
            data = json.loads(project_file.read_text(encoding="utf-8"))
            data["testCommand"] = ""
            project_file.write_text(json.dumps(data), encoding="utf-8")
            self.assertIn("no test command", appapi.check_project_tests(self.project)["error"])
            run.assert_not_called()

    def test_test_command_runner_reports_exit_status(self):
        passed, _ = appapi._run_test_command(self.project, "exit 0")
        failed, detail = appapi._run_test_command(self.project, "echo broken >&2; exit 3")
        self.assertTrue(passed)
        self.assertFalse(failed)
        self.assertIn("broken", detail)
