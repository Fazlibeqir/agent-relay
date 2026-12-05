"""Running a project's tests from the Tests tab: the commands belong to one project, runs are one at a time, refused while the relay works, and stoppable."""
import pathlib
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "dashboard"))
import testruns  # noqa: E402


def python_command(code):
    return '"%s" -c "%s"' % (sys.executable, code)


class Runs(unittest.TestCase):
    def setUp(self):
        self.temps = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for project in self.temps:
            testruns.stop(project.name)
        for project in self.temps:
            testruns.settle(project.name)
            project.cleanup()

    def project(self, files=None):
        temp = tempfile.TemporaryDirectory()
        self.temps.append(temp)
        for rel, text in (files or {}).items():
            path = pathlib.Path(temp.name) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return temp

    def wait(self, relay, seconds=20):
        end = time.time() + seconds
        while time.time() < end:
            state = testruns.status(relay)
            if state["state"] != "running":
                return state
            time.sleep(0.1)
        self.fail("the run did not end")

    def test_the_commands_are_guessed_per_project_and_saved_per_project(self):
        python = self.project({"tests/test_a.py": "", "requirements.txt": "pytest"})
        node = self.project({"package.json": '{"scripts": {"test": "jest"}}'})
        self.assertEqual(testruns.config(python.name)["all"], "python -m pytest -q")
        self.assertEqual(testruns.config(python.name)["one"], "python -m pytest -q {test}")
        self.assertEqual(testruns.config(node.name)["all"], "npm test")
        self.assertTrue(testruns.config(node.name)["suggested"])
        self.assertTrue(testruns.save_config(python.name, "make check", "make one T={test}")["ok"])
        self.assertEqual(testruns.config(python.name)["all"], "make check")
        self.assertEqual(testruns.config(node.name)["all"], "npm test", "another project keeps its own")
        self.assertFalse(testruns.config(python.name)["suggested"])

    def test_a_godot_project_gets_its_commands_from_the_godot_program_next_to_it(self):
        parent = tempfile.TemporaryDirectory()
        self.temps.append(parent)
        root = pathlib.Path(parent.name)
        (root / "Godot").mkdir()
        (root / "Godot" / "Godot_v4_console.exe").write_text("", encoding="utf-8")
        for rel in ("game/project.godot", "ops/run-checks.ps1"):
            (root / "proj" / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / "proj" / rel).write_text("", encoding="utf-8")
        found = testruns.suggest(root / "proj")
        self.assertIn("run-checks.ps1", found["all"])
        self.assertIn("Godot_v4_console.exe", found["all"])
        self.assertIn('-Only "{test}"', found["one"])
        (root / "proj2" / "game").mkdir(parents=True)
        (root / "proj2" / "game" / "project.godot").write_text("", encoding="utf-8")
        self.assertEqual(testruns.suggest(root / "proj2")["all"], "", "without a check script there is no command for everything")
        self.assertIn("--script res://tests/{test}", testruns.suggest(root / "proj2")["one"])

    def test_the_command_for_one_test_must_say_where_the_name_goes(self):
        project = self.project()
        self.assertFalse(testruns.save_config(project.name, "x", "run everything")["ok"])
        self.assertFalse(testruns.save_config(project.name, "x" * 3000, "")["ok"])

    def test_test_files_are_found_by_name_and_folders_that_are_not_the_projects_own_are_skipped(self):
        project = self.project({"tests/test_a.py": "", "game/tests/a_b_test.gd": "", "node_modules/x/test_no.py": "", "src/app.spec.ts": "", "src/app.ts": ""})
        self.assertEqual(testruns.discover(project.name), ["a_b_test.gd", "src/app.spec.ts", "tests/test_a.py"])

    def test_a_run_keeps_its_output_and_result_and_a_failing_one_is_not_a_pass(self):
        project = self.project()
        testruns.save_config(project.name, python_command("print('all good')"), "")
        self.assertTrue(testruns.start(project.name, "all")["ok"])
        state = self.wait(project.name)
        self.assertEqual((state["state"], state["exitCode"]), ("passed", 0))
        self.assertIn("all good", state["output"])
        testruns.save_config(project.name, python_command("import sys; sys.exit(3)"), "")
        testruns.start(project.name, "all")
        state = self.wait(project.name)
        self.assertEqual((state["state"], state["exitCode"]), ("failed", 3))

    def test_one_test_puts_its_name_in_the_command_and_only_a_plain_name_is_accepted(self):
        project = self.project()
        testruns.save_config(project.name, "", python_command("import sys; print('ran ' + sys.argv[1])") + " {test}")
        for bad in ("", "a b", "x; rm -rf /", "../up", "$(whoami)", "a&b"):
            self.assertFalse(testruns.start(project.name, "one", bad)["ok"], bad)
        self.assertTrue(testruns.start(project.name, "one", "tests/test_a.py")["ok"])
        state = self.wait(project.name)
        self.assertIn("ran tests/test_a.py", state["output"])
        self.assertEqual(state["label"], "One test: tests/test_a.py")

    def test_nothing_starts_while_the_relay_works_or_another_run_is_going_or_no_command_is_set(self):
        project = self.project()
        self.assertFalse(testruns.start(project.name, "all")["ok"], "no command yet")
        testruns.save_config(project.name, python_command("import time; time.sleep(30)"), "")
        refused = testruns.start(project.name, "all", relay_running=True)
        self.assertFalse(refused["ok"])
        self.assertIn("relay is working", refused["error"])
        self.assertTrue(testruns.start(project.name, "all")["ok"])
        self.assertEqual(testruns.status(project.name)["state"], "running")
        self.assertIn("already going", testruns.start(project.name, "all")["error"])

    def test_a_run_can_be_stopped_and_is_reported_as_stopped_not_failed(self):
        project = self.project()
        testruns.save_config(project.name, python_command("import time; time.sleep(60)"), "")
        testruns.start(project.name, "all")
        self.assertTrue(testruns.stop(project.name)["ok"])
        state = self.wait(project.name)
        self.assertEqual(state["state"], "stopped")
        self.assertFalse(testruns.stop(project.name)["ok"], "nothing left to stop")

    def test_a_run_from_before_an_app_restart_is_reported_as_ended_without_a_result(self):
        project = self.project()
        testruns.save_config(project.name, python_command("print(1)"), "")
        testruns.start(project.name, "all")
        self.wait(project.name)
        testruns._write(testruns._paths(project.name)[1], {"label": "All tests", "command": "x", "startedAt": time.time() - 5, "endedAt": None, "exitCode": None, "stopped": False})
        with testruns.LOCK:
            testruns.LIVE.clear()
        self.assertEqual(testruns.status(project.name)["state"], "lost")

    def test_each_project_has_its_own_latest_run(self):
        first, second = self.project(), self.project()
        testruns.save_config(first.name, python_command("print('first')"), "")
        testruns.start(first.name, "all")
        self.wait(first.name)
        self.assertEqual(testruns.status(second.name), {"state": "none"})


if __name__ == "__main__":
    unittest.main()
