"""Launching the project from the app: what it needs, what it refuses, and the Overview actions. Nothing here starts a real game or Docker."""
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
import launcher  # noqa: E402
import server  # noqa: E402
import services  # noqa: E402

DOCKER = {"id": "docker", "name": "Docker", "installed": True, "running": False, "starting": False, "canLaunch": True, "note": ""}
BOX = {"id": "containers", "name": "Project containers (compose.yaml)", "installed": True, "running": False, "starting": False, "canLaunch": False, "note": "Start Docker first."}


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "game").mkdir(); (self.root / "game" / "project.godot").write_text("; engine project", encoding="utf-8")
        self.engine = self.root / "Godot_v4.7_win64.exe"; self.engine.write_text("x", encoding="utf-8")
        self.console = self.root / "Godot_v4.7_win64_console.exe"; self.console.write_text("x", encoding="utf-8")
        for p in (patch.object(services, "status", lambda project=None: [dict(DOCKER), dict(BOX)]),
                  patch.object(launcher.osops, "which", lambda name: None),
                  patch.dict("os.environ", {"GODOT_BIN": ""}),
                  patch.dict(launcher.PROCESS, {}, clear=True)):
            p.start(); self.addCleanup(p.stop)

    def command(self, path): return "powershell -File ops/run-checks.ps1 -Godot '%s'" % path

    def test_a_project_without_a_game_has_nothing_to_launch(self):
        empty = self.root / "other"; empty.mkdir()
        self.assertFalse(launcher.plan(empty)["available"])
        self.assertFalse(launcher.launch(empty)[0])

    def test_the_engine_is_found_from_the_projects_own_test_command_and_the_window_build_is_preferred(self):
        self.assertEqual(launcher.find_godot(self.command(self.console)), str(self.engine))
        self.console.write_text("x"); self.engine.unlink()
        self.assertEqual(launcher.find_godot(self.command(self.console)), str(self.console))          # no window build next to it: use what is there

    def test_a_file_that_is_not_an_engine_is_not_launched(self):
        other = self.root / "notes.exe"; other.write_text("x", encoding="utf-8")
        self.assertIsNone(launcher.find_godot(self.command(other)))
        self.assertIsNone(launcher.find_godot(self.command(self.root / "missing" / "Godot.exe")))

    def test_missing_engine_is_a_required_need_with_an_install_action_and_docker_is_only_recommended(self):
        plan = launcher.plan(self.root, "")
        needs = {n["id"]: n for n in plan["needs"]}
        self.assertEqual((needs["godot"]["required"], needs["godot"]["ok"], needs["godot"]["fix"]), (True, False, "install"))
        self.assertEqual((needs["docker"]["required"], needs["docker"]["fix"]), (False, "launch"))
        self.assertEqual(needs["containers"]["fix"], "")                                               # cannot start before Docker does
        ok, message = launcher.launch(self.root, "")
        self.assertFalse(ok); self.assertIn("not installed", message)

    def test_launch_starts_only_the_engine_with_the_game_folder_and_not_twice(self):
        started = []
        class Proc:
            def poll(self): return None
        def fake(cmd, **kw): started.append((cmd, kw.get("cwd"))); return Proc()
        with patch.object(launcher.subprocess, "Popen", fake):
            ok, _ = launcher.launch(self.root, self.command(self.engine))
            again, message = launcher.launch(self.root, self.command(self.engine))
        self.assertTrue(ok); self.assertTrue(again); self.assertIn("already running", message)
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0][0], [str(self.engine), "--path", str(self.root / "game")])
        self.assertTrue(launcher.plan(self.root, "", quick=True)["running"])

    def test_the_quick_plan_does_not_check_docker(self):
        with patch.object(services, "status", side_effect=AssertionError("Docker must not be asked")):
            plan = launcher.plan(self.root, "", quick=True)
        self.assertEqual((plan["available"], plan["needs"]), (True, []))


class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "game").mkdir(); (self.root / "game" / "project.godot").write_text("; p", encoding="utf-8")
        for p in (patch.object(server.Handler, "relay", self.root), patch.object(appapi, "_test_command", lambda r: ""),
                  patch.object(services, "status", lambda project=None: [dict(DOCKER)]), patch.object(launcher.osops, "which", lambda n: None),
                  patch.dict("os.environ", {"GODOT_BIN": ""})):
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

    def test_the_plan_names_what_is_missing_and_a_launch_without_the_engine_is_refused(self):
        base = self.serve(server.Handler)
        code, quick = self.call(base, "/api/project/launch?quick=1"); self.assertEqual((code, quick["available"], quick["needs"]), (200, True, []))
        code, plan = self.call(base, "/api/project/launch"); self.assertEqual(code, 200)
        self.assertEqual([n["id"] for n in plan["needs"]], ["godot", "docker"])
        code, out = self.call(base, "/api/project/launch", {}); self.assertEqual(code, 400); self.assertFalse(out["ok"])

    def test_a_phone_cannot_see_or_start_the_project(self):
        base = self.serve(server.PhoneHandler)
        self.assertIn(self.call(base, "/api/project/launch")[0], (401, 403))
        self.assertIn(self.call(base, "/api/project/launch", {})[0], (401, 403))


class Page(unittest.TestCase):
    PAGE = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

    def test_the_launch_button_and_window_are_there(self):
        for piece in ('id="btnlaunch"', 'id="launchdlg"', 'id="launchgo"', "/api/project/launch", "Turn everything on", "data-lfix"):
            self.assertIn(piece, self.PAGE, piece)

    def test_the_three_obscure_actions_are_in_a_more_menu_and_each_says_what_it_does(self):
        menu = self.PAGE[self.PAGE.index('id="morebox"'):self.PAGE.index("</details>", self.PAGE.index('id="morebox"'))]
        for piece in ('id="btnnotify"', 'id="btnworktree"', 'id="btnretry"', "pop-up when a task", "separate copy of the project", "stopped after too many failed tries"):
            self.assertIn(piece, menu, piece)

    def test_the_build_includes_the_module(self):
        for script in ("build-app.ps1", "build-app.sh"):
            self.assertIn("--hidden-import launcher", (ROOT / script).read_text(encoding="utf-8"), script)


if __name__ == "__main__":
    unittest.main()
