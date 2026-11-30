import json
import os
import re
import sys
import threading
import time
import types
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import about  # noqa: E402
import appmenu  # noqa: E402
import server  # noqa: E402


class Version(unittest.TestCase):
    def setUp(self):
        about.version.cache_clear()
        self.addCleanup(about.version.cache_clear)

    def test_the_environment_wins_then_a_version_file_with_the_v_removed(self):
        with mock.patch.dict(os.environ, {"AGENT_RELAY_VERSION": "9.9.9"}):
            self.assertEqual(about.version(), "9.9.9")
        about.version.cache_clear()
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_RELAY_VERSION", None)
            Path(tmp, "VERSION").write_text("v0.3.12\n", encoding="utf-8")
            with mock.patch.object(about, "_roots", return_value=[Path(tmp)]):
                self.assertEqual(about.version(), "0.3.12")

    def test_without_any_source_it_still_answers(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_RELAY_VERSION", None)
            with mock.patch.object(about, "_roots", return_value=[]), mock.patch.object(about.subprocess, "run", side_effect=OSError("no git")):
                self.assertEqual(about.version(), "dev")

    def test_info_has_what_the_about_box_shows(self):
        info = about.info()
        self.assertEqual(info["name"], "Agent Relay")
        for key in ("version", "python", "platform", "repo", "releases"):
            self.assertTrue(info[key], key)

    def test_the_engine_serves_it(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(httpd.server_close)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        with mock.patch.dict(os.environ, {"AGENT_RELAY_VERSION": "1.2.3"}):
            about.version.cache_clear()
            body = json.load(urllib.request.urlopen("http://127.0.0.1:%d/api/about" % httpd.server_address[1], timeout=10))
        self.assertEqual(body["version"], "1.2.3")


class Menu(unittest.TestCase):
    def test_the_menu_has_file_view_and_help_and_every_entry_has_an_action(self):
        self.assertEqual([title for title, _ in appmenu.SPEC], ["File", "View", "Help"])
        keys = [e[1] for _, entries in appmenu.SPEC for e in entries if e]
        self.assertIn("about", keys)
        self.assertIn("quit", keys)
        window = mock.Mock()
        self.assertTrue(set(keys) <= set(appmenu.handlers(window, "x")))

    def test_every_tab_entry_names_a_tab_that_exists_in_the_page(self):
        page = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
        for key in (e[1] for _, entries in appmenu.SPEC for e in entries if e and e[1].startswith("tab:")):
            self.assertIn('data-tab="%s"' % key[4:], page)
            self.assertIn("data-tab=\"%s\"" % key[4:], appmenu.page_script(key))
        self.assertIsNone(appmenu.page_script("tab:evil\"]');alert(1);//"))
        self.assertIsNone(appmenu.page_script("quit"))

    def test_the_page_has_what_the_menu_calls(self):
        page = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("function showAbout", page)
        for needle in ('id="btnabout"', 'id="btnnew"', "/api/about"):
            self.assertIn(needle, page)

    def test_build_makes_a_pywebview_menu_and_an_action_runs_off_the_ui_thread(self):
        class Menu_:
            def __init__(self, title, items): self.title, self.items = title, items

        class Action:
            def __init__(self, title, function): self.title, self.function = title, function

        class Separator:
            pass

        fake = types.ModuleType("webview.menu")
        fake.Menu, fake.MenuAction, fake.MenuSeparator = Menu_, Action, Separator
        window = mock.Mock()
        with mock.patch.dict(sys.modules, {"webview": types.ModuleType("webview"), "webview.menu": fake}):
            menu = appmenu.build(window, "x")
        self.assertEqual([m.title for m in menu], ["File", "View", "Help"])
        about_entry = next(i for m in menu for i in m.items if getattr(i, "title", "") == "About Agent Relay")
        about_entry.function()
        for _ in range(100):
            if window.evaluate_js.called:
                break
            time.sleep(0.05)
        window.evaluate_js.assert_called_with("showAbout()")
        broken = mock.Mock()
        broken.evaluate_js.side_effect = RuntimeError("window gone")
        with mock.patch.dict(sys.modules, {"webview": types.ModuleType("webview"), "webview.menu": fake}):
            menu = appmenu.build(broken, "x")
        next(i for m in menu for i in m.items if getattr(i, "title", "") == "Reload").function()       # must not raise

    def test_without_menu_support_the_window_just_has_no_menu(self):
        with mock.patch.dict(sys.modules, {"webview": None, "webview.menu": None}):
            self.assertEqual(appmenu.build(mock.Mock(), "x"), [])


class Packaging(unittest.TestCase):
    def test_both_builds_and_the_release_workflow_carry_the_version_and_the_new_modules(self):
        for name in ("build-app.ps1", "build-app.sh"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("VERSION", text, name)
            self.assertIn("--hidden-import about", text, name)
            self.assertIn("--hidden-import appmenu", text, name)
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"Write the version from the tag", workflow)), 2)
        self.assertIn("VERSION", (ROOT / ".gitignore").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
