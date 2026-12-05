"""The Switch project list: projects are remembered newest first without repeats, capped, a vanished folder is shown but cannot be opened, the open project is always
listed, and removing an entry never touches the folder."""
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402


class RecentProjects(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        p = patch.object(appapi, "APPDATA", self.root / "appdata")
        p.start()
        self.addCleanup(p.stop)
        (self.root / "appdata").mkdir()

    def folder(self, name, relay=False):
        d = self.root / name
        d.mkdir(exist_ok=True)
        if relay:
            (d / "relay.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        return d

    def test_newest_first_and_no_repeats(self):
        a, b = self.folder("a"), self.folder("b")
        appapi.remember_project(a)
        appapi.remember_project(b)
        appapi.remember_project(a)
        self.assertEqual([r["name"] for r in appapi.recent_projects()], ["a", "b"])

    def test_the_list_is_capped(self):
        for i in range(appapi.RECENT_LIMIT + 5):
            appapi.remember_project(self.folder("p%d" % i))
        rows = appapi.recent_projects()
        self.assertEqual(len(rows), appapi.RECENT_LIMIT)
        self.assertEqual(rows[0]["name"], "p%d" % (appapi.RECENT_LIMIT + 4))

    def test_a_missing_folder_is_listed_but_marked(self):
        gone = self.folder("gone")
        appapi.remember_project(gone)
        gone.rmdir()
        row = appapi.recent_projects()[0]
        self.assertFalse(row["exists"])
        self.assertFalse(row["relay"])

    def test_the_open_project_is_always_listed_and_marked(self):
        a, b = self.folder("a"), self.folder("b")
        appapi.remember_project(a)
        rows = appapi.recent_projects(b)
        self.assertEqual(rows[0]["name"], "b")
        self.assertTrue(rows[0]["current"])
        self.assertFalse(rows[1]["current"])
        self.assertEqual(len(appapi.recent_projects(a)), 1)

    def test_relay_projects_are_flagged(self):
        appapi.remember_project(self.folder("with", relay=True))
        self.assertTrue(appapi.recent_projects()[0]["relay"])

    def test_removing_forgets_the_entry_and_keeps_the_folder(self):
        a, b = self.folder("a"), self.folder("b")
        appapi.remember_project(a)
        appapi.remember_project(b)
        appapi.forget_recent(a)
        self.assertEqual([r["name"] for r in appapi.recent_projects()], ["b"])
        self.assertTrue(a.is_dir())

    def test_other_settings_survive(self):
        cfg = appapi.load_config()
        cfg["project"] = "x"
        appapi.save_config(cfg)
        appapi.remember_project(self.folder("a"))
        self.assertEqual(appapi.load_config()["project"], "x")

    def test_a_damaged_list_is_ignored(self):
        cfg = appapi.load_config()
        cfg["recentProjects"] = ["junk", {"name": "no path"}, None]
        appapi.save_config(cfg)
        self.assertEqual(appapi.recent_projects(), [])
        appapi.remember_project(self.folder("a"))
        self.assertEqual(len(appapi.recent_projects()), 1)


if __name__ == "__main__":
    unittest.main()
