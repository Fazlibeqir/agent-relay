import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "dashboard")]
import agent_relay_app
import appapi
import server


class ProjectWindowLaunch(unittest.TestCase):
    def test_source_window_uses_its_own_engine_and_never_auto_starts(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(agent_relay_app.subprocess, "Popen") as spawn:
            result = agent_relay_app.open_project_window(folder)
        self.assertTrue(result["ok"])
        command = spawn.call_args.args[0]
        self.assertEqual(command, [sys.executable, str(ROOT / "agent_relay_app.py"), "--relay", str(Path(folder).resolve()), "--port", "0"])
        self.assertNotIn("--open", command)
        self.assertNotIn("--start", command)
        self.assertNotIn("shell", spawn.call_args.kwargs)

    def test_packaged_window_reuses_the_executable_without_a_python_script(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(agent_relay_app.sys, "_MEIPASS", "bundle", create=True), patch.object(agent_relay_app.subprocess, "Popen") as spawn:
            agent_relay_app.open_project_window(folder)
        self.assertEqual(spawn.call_args.args[0], [sys.executable, "--relay", str(Path(folder).resolve()), "--port", "0"])

    def test_title_identifies_the_project_and_missing_folders_do_not_launch(self):
        self.assertEqual(agent_relay_app.project_window_title(Path("game")), "Agent Relay — game")
        with tempfile.TemporaryDirectory() as folder, patch.object(agent_relay_app.subprocess, "Popen") as spawn:
            with self.assertRaises(FileNotFoundError):
                agent_relay_app.open_project_window(Path(folder) / "missing")
            spawn.assert_not_called()


class ProjectWindowAPI(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.first, self.second = self.root / "app", self.root / "game"
        self.first.mkdir()
        self.second.mkdir()
        self.open = Mock(return_value={"ok": True})
        self.start = Mock()
        for replacement in (patch.object(server.Handler, "relay", self.first),
                            patch.object(server.Handler, "on_open_project", self.open),
                            patch.object(server.Handler, "on_project_changed", None),
                            patch.object(appapi, "APPDATA", self.root / "appdata"),
                            patch.object(appapi, "start_relay", self.start)):
            replacement.start()
            self.addCleanup(replacement.stop)
        http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (http.shutdown(), http.server_close(), thread.join()))
        self.url = f"http://127.0.0.1:{http.server_port}"

    def post(self, body, endpoint="/api/project/open-window"):
        request = urllib.request.Request(self.url + endpoint, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            response = urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        return response.status, json.load(response)

    def test_opening_does_not_switch_the_first_project_or_start_either_worker(self):
        status, result = self.post({"path": str(self.second)})
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        self.open.assert_called_once_with(self.second.resolve())
        self.assertEqual(server.Handler.relay, self.first)
        self.start.assert_not_called()
        self.assertFalse((appapi.APPDATA / "app.json").exists())

    def test_picker_cancel_leaves_the_current_window_unchanged(self):
        with patch.object(appapi, "pick_folder", return_value={"ok": True, "path": ""}):
            self.assertTrue(self.post({})[1]["cancelled"])
        self.open.assert_not_called()
        self.assertEqual(server.Handler.relay, self.first)

    def test_bad_folder_and_non_desktop_host_do_not_launch(self):
        self.assertEqual(self.post({"path": str(self.root / "missing")})[0], 400)
        with patch.object(server.Handler, "on_open_project", None):
            self.assertEqual(self.post({"path": str(self.second)})[0], 400)
        self.open.assert_not_called()

    def test_switching_or_forgetting_updates_this_windows_title_without_starting(self):
        changed = Mock()
        with patch.object(server.Handler, "on_project_changed", changed):
            self.assertTrue(self.post({"path": str(self.second)}, "/api/project")[1]["ok"])
            changed.assert_called_with(self.second.resolve())
            self.assertTrue(self.post({}, "/api/project/forget")[1]["ok"])
            changed.assert_called_with(None)
        self.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
