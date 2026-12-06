"""The Storage tab: what it offers to delete is limited to old, throwaway or unchanged things, and nothing outside what the last look listed."""
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "dashboard"))
import storageinfo as st  # noqa: E402

DAY = 86400
GIT = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def age(path, days):
    when = time.time() - days * DAY
    for current, dirs, files in os.walk(path):
        for name in dirs + files:
            os.utime(os.path.join(current, name), (when, when))
    os.utime(path, (when, when))


def git(path, *args):
    return subprocess.run(["git", "-C", str(path)] + list(args), env=GIT, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True)


class Project(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = pathlib.Path(self.temp.name).resolve() / "proj"
        (self.dir / "work").mkdir(parents=True)
        self.min = mock.patch.object(st, "MIN_MB", 0)
        self.min.start()
        self.addCleanup(self.min.stop)
        self.tmp = pathlib.Path(self.temp.name) / "systemtemp"
        self.tmp.mkdir()
        patch = mock.patch.object(st.tempfile, "gettempdir", return_value=str(self.tmp))
        patch.start()
        self.addCleanup(patch.stop)

    def make(self, rel, days, size=1000):
        folder = self.dir / rel
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "data.bin").write_bytes(b"x" * size)
        age(folder, days)
        return folder

    def look(self):
        result = st.scan(self.dir)
        with st.LOCK:
            st.STATE[str(self.dir)] = {"scanning": False, "result": result, "error": ""}
        return result

    def names(self, result, kind):
        return sorted(x["name"] for x in result[kind]["items"])


class Scan(Project):
    def test_safe_means_throwaway_names_over_a_day_old_and_old_means_other_folders_over_a_month(self):
        self.make("work/t50-check-1", 3)
        self.make("work/t50-check-fresh", 0.1)
        self.make("work/evidence-old", 40)
        self.make("work/evidence-new", 5)
        self.make("work/scratch-old-too", 90)               # a throwaway name is safe at any age, never "evidence"
        r = self.look()
        self.assertEqual(self.names(r, "safe"), ["scratch-old-too", "t50-check-1"])
        self.assertEqual(self.names(r, "old"), ["evidence-old"])

    def test_a_folder_the_notes_still_name_is_marked(self):
        self.make("work/evidence-a", 40)
        self.make("work/evidence-b", 40)
        (self.dir / "docs").mkdir()
        (self.dir / "docs" / "HANDOFF.md").write_text("The proof is in work/Evidence-A.", encoding="utf-8")
        marks = {x["name"]: x["mentioned"] for x in self.look()["old"]["items"]}
        self.assertEqual(marks, {"evidence-a": True, "evidence-b": False})

    def test_no_work_folder_and_no_git_are_not_errors(self):
        empty = pathlib.Path(self.temp.name) / "bare"
        empty.mkdir()
        r = st.scan(empty)
        self.assertEqual((r["safe"]["items"], r["old"]["items"], r["copies"]["items"]), ([], [], []))

    def test_temp_items_over_a_week_old_are_offered_but_never_the_apps_own_or_the_tools_folder(self):
        for name in ("old-cache", "_MEI12345", "claude", "AgentRelay-x", "fresh"):
            (self.tmp / name).mkdir()
            (self.tmp / name / "f").write_text("x")
            age(self.tmp / name, 0.2 if name == "fresh" else 20)
        self.assertEqual(self.names(self.look(), "temp"), ["old-cache"])


class Clean(Project):
    def test_only_what_was_listed_can_go_and_only_when_the_relay_is_idle(self):
        keep = self.make("work/evidence-old", 40)
        gone = self.make("work/t1-check-a", 3)
        self.look()
        self.assertFalse(st.clean(self.dir, "safe", ["t1-check-a"], busy=True)["ok"])
        self.assertTrue(gone.exists())
        self.assertFalse(st.clean(self.dir, "safe", ["../proj"], busy=False)["ok"])
        self.assertFalse(st.clean(self.dir, "safe", ["evidence-old"], busy=False)["ok"])      # a real folder, but not in the safe list
        self.assertTrue(keep.exists())
        out = st.clean(self.dir, "safe", ["t1-check-a"], busy=False)
        self.assertTrue(out["ok"])
        self.assertFalse(gone.exists())
        self.assertTrue(keep.exists())

    def test_a_folder_that_was_written_to_after_the_look_is_kept(self):
        folder = self.make("work/t1-check-a", 3)
        self.look()
        (folder / "new.log").write_text("a run is writing here")
        out = st.clean(self.dir, "safe", ["t1-check-a"], busy=False)
        self.assertTrue(folder.exists())
        self.assertEqual(out["removed"], [])
        self.assertIn("changed recently", out["failed"][0])

    def test_a_link_is_never_followed(self):
        outside = pathlib.Path(self.temp.name) / "outside"
        outside.mkdir()
        (outside / "precious").write_text("x")
        age(outside, 90)
        try:
            os.symlink(outside, self.dir / "work" / "t1-check-link", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("links are not allowed here")
        r = self.look()
        self.assertNotIn("t1-check-link", self.names(r, "safe"))
        self.assertTrue((outside / "precious").exists())

    def test_temp_can_be_cleared_even_while_the_relay_works(self):
        (self.tmp / "old-cache").mkdir()
        (self.tmp / "old-cache" / "f").write_text("x")
        age(self.tmp / "old-cache", 20)
        self.look()
        self.assertTrue(st.clean(self.dir, "temp", ["old-cache"], busy=True)["ok"])
        self.assertFalse((self.tmp / "old-cache").exists())

    def test_what_was_done_is_noted_for_the_live_view_and_the_list_is_dropped(self):
        self.make("work/t1-check-a", 3, size=2 * 1024 * 1024)
        self.look()
        st.clean(self.dir, "safe", ["t1-check-a"], busy=False)
        note = st.activity(self.dir)
        self.assertEqual((note["on"], note["outcome"]), (False, "done"))
        self.assertIn("freed", note["detail"])
        self.assertIsNone(st.STATE[str(self.dir)]["result"])


class CopiesBase(Project):
    def setUp(self):
        super().setUp()
        self.main = pathlib.Path(self.temp.name).resolve() / "main"
        self.main.mkdir()
        git(self.main, "init", "-q", "-b", "trunk")
        (self.main / "a.txt").write_text("one")
        git(self.main, "add", "-A")
        git(self.main, "commit", "-q", "-m", "first")
        self.dir = self.main
        (self.main / "work").mkdir()
        self.clean_copy = pathlib.Path(self.temp.name).resolve() / "copy-clean"
        self.dirty_copy = pathlib.Path(self.temp.name).resolve() / "copy-dirty"
        git(self.main, "worktree", "add", "-q", "-b", "side1", str(self.clean_copy))
        git(self.main, "worktree", "add", "-q", "-b", "side2", str(self.dirty_copy))
        (self.dirty_copy / "a.txt").write_text("changed and not saved")

    def look(self, aged=True):
        if aged:                                          # a copy made a moment ago counts as in use, so the tests that remove one age it first
            for folder in (self.clean_copy, self.dirty_copy):
                age(folder, 5)
        return super().look()


class Copies(CopiesBase):
    def test_a_copy_with_changes_is_shown_but_kept_and_a_clean_one_can_go_without_losing_its_branch(self):
        r = self.look()
        by = {x["name"]: x for x in r["copies"]["items"]}
        self.assertEqual((by["copy-clean"]["removable"], by["copy-dirty"]["removable"]), (True, False))
        self.assertIn("only here", by["copy-dirty"]["why"])
        out = st.clean(self.main, "copies", [str(self.dirty_copy), str(self.clean_copy)], busy=False)
        self.assertTrue(out["ok"])
        self.assertTrue(self.dirty_copy.exists())
        self.assertFalse(self.clean_copy.exists())
        self.assertIn("side1", git(self.main, "branch", "--list", "side1").stdout)

    def test_a_copy_used_today_is_not_offered(self):
        by = {x["name"]: x for x in self.look(aged=False)["copies"]["items"]}
        self.assertFalse(by["copy-clean"]["removable"])         # just made, so it counts as in use
        self.assertEqual(by["copy-clean"]["why"], "used today")

    def test_a_copy_that_got_changes_after_the_look_is_kept(self):
        self.look()
        (self.clean_copy / "a.txt").write_text("edited since the look")
        out = st.clean(self.main, "copies", [str(self.clean_copy)], busy=False)
        self.assertTrue(self.clean_copy.exists())
        self.assertEqual(out["removed"], [])

    def test_the_main_checkout_and_the_open_project_are_never_offered(self):
        r = self.look()
        paths = [os.path.normcase(x["path"]) for x in r["copies"]["items"]]
        self.assertNotIn(os.path.normcase(str(self.main)), paths)
        r = st.scan(self.clean_copy)             # opened from a copy: that copy is not offered either, the main one is not removable
        self.assertNotIn(os.path.normcase(str(self.clean_copy)), [os.path.normcase(x["path"]) for x in r["copies"]["items"]])


class ChangeCheck(CopiesBase):
    """A copy with changes is compared with the project: what the project already has can go, work that exists nowhere else is named and kept unless ticked."""

    def row(self, name="copy-dirty"):
        return {x["name"]: x for x in self.look()["copies"]["items"]}[name]

    def test_changes_that_are_only_in_the_copy_are_named_and_kept(self):
        row = self.row()
        self.assertEqual((row["verdict"], row["removable"], row["anyway"], row["onlyHere"]), ("unique", False, True, 1))
        self.assertEqual(row["changes"], [{"file": "a.txt", "kind": "modified", "state": "only here"}])
        self.assertIn("only here", row["why"])

    def test_a_copy_whose_changes_are_all_in_the_project_can_go(self):
        (self.main / "a.txt").write_text("changed and not saved")            # the project got the same change by another route
        git(self.main, "commit", "-q", "-am", "same change")
        row = self.row()
        self.assertEqual((row["verdict"], row["removable"], row["onlyHere"]), ("covered", True, 0))
        self.assertEqual(row["changes"][0]["state"], "saved")
        out = st.clean(self.main, "copies", [str(self.dirty_copy)], busy=False)
        self.assertEqual((out["ok"], out["removed"]), (True, ["copy-dirty"]))
        self.assertFalse(self.dirty_copy.exists())
        backups = list((self.main / "work" / "removed-copies").glob("*/changes.patch"))
        self.assertEqual(len(backups), 1)                                    # even then the change is saved as a patch first

    def test_a_version_of_the_project_that_has_the_added_lines_counts_as_saved(self):
        (self.dirty_copy / "a.txt").write_text("one\nadded line\n")
        (self.main / "a.txt").write_text("one\nadded line\nand a later line\n")
        git(self.main, "commit", "-q", "-am", "later")
        self.assertEqual(self.row()["verdict"], "covered")

    def test_a_file_the_copy_only_removed_loses_nothing(self):
        (self.dirty_copy / "a.txt").unlink()
        row = self.row()
        self.assertEqual((row["verdict"], row["changes"][0]["kind"]), ("covered", "deleted"))

    def test_a_new_file_that_the_project_does_not_have_is_work_only_here(self):
        (self.dirty_copy / "a.txt").write_text("one")                         # back to the saved version
        (self.dirty_copy / "notes.md").write_text("only in the copy")
        row = self.row()
        self.assertEqual((row["verdict"], [c["file"] for c in row["changes"] if c["state"] == "only here"]), ("unique", ["notes.md"]))

    def test_generated_folders_do_not_count_as_changes(self):
        (self.dirty_copy / "a.txt").write_text("one")
        (self.dirty_copy / ".godot").mkdir()
        (self.dirty_copy / ".godot" / "cache.bin").write_text("x")
        self.assertEqual(self.row()["verdict"], "clean")

    def test_ticked_anyway_saves_the_work_as_a_patch_and_new_files_then_removes_the_copy(self):
        (self.dirty_copy / "notes.md").write_text("only in the copy")
        self.look()
        refused = st.clean(self.main, "copies", [str(self.dirty_copy)], busy=False)
        self.assertEqual(refused["removed"], [])
        self.assertTrue(self.dirty_copy.exists())
        self.look()                                                          # a removal makes the list out of date, so look again
        out = st.clean(self.main, "copies", [str(self.dirty_copy)], busy=False, anyway=[str(self.dirty_copy)])
        self.assertEqual(out["removed"], ["copy-dirty"])
        self.assertFalse(self.dirty_copy.exists())
        folder = next((self.main / "work" / "removed-copies").iterdir())
        self.assertIn("changed and not saved", (folder / "changes.patch").read_text())
        self.assertEqual((folder / "new-files" / "notes.md").read_text(), "only in the copy")
        self.assertIn("side2", git(self.main, "branch", "--list", "side2").stdout)       # its commits stay on their branch

    def test_anyway_never_applies_to_a_copy_that_is_not_listed_as_having_unique_work(self):
        self.look()
        out = st.clean(self.main, "copies", [str(self.clean_copy), str(self.dirty_copy)], busy=False, anyway=[str(self.clean_copy)])
        self.assertEqual(out["removed"], ["copy-clean"])                       # clean: removed normally, no backup folder
        self.assertFalse((self.main / "work" / "removed-copies").exists())


if __name__ == "__main__":
    unittest.main()
