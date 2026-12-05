"""A new version is tried for a minute before the old one is deleted; a bad first start puts the old one back. Nothing here starts a real app."""
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import about  # noqa: E402
import appapi  # noqa: E402
import appupdate  # noqa: E402
import updatetrial as trial  # noqa: E402

EXE = "AgentRelay.exe" if os.name == "nt" else "AgentRelay"


def make_app(folder):
    folder = pathlib.Path(folder)
    (folder / "_internal").mkdir(parents=True, exist_ok=True)
    (folder / EXE).write_text("app")
    return folder


class Trial(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name).resolve()
        self.version = ["0.8.0"]
        self.updates = self.root / "cfg" / "updates"
        self.updates.mkdir(parents=True)
        self.old = make_app(self.root / "Downloads" / "AgentRelay-v0.8.0" / "x" / "AgentRelay")
        self.new = make_app(self.updates / "v0.9.0" / "AgentRelay")
        (self.updates / "v0.9.0" / ".verified").write_text("{}")
        for p in (patch.object(appapi, "APPDATA", self.root / "cfg"), patch.object(appupdate, "UPDATES", self.updates),
                  patch.object(about, "version", lambda: self.version[0]), patch.object(sys, "_MEIPASS", "x", create=True),
                  patch.object(sys, "executable", str(self.old / EXE)), patch.dict(appupdate.STATE)):             # the update state is restored after each test
            p.start()
            self.addCleanup(p.stop)
        trial.ERRORS.clear()

    def begin(self, project="C:/proj"):
        trial.begin("0.9.0", project)                    # written by the old version, as relaunch does
        self.version[0] = "0.9.0"                         # from here on the running copy is the new one
        sys.executable = str(self.new / EXE)

    def status(self):
        return trial.load()["status"]


class CleanFirstStart(Trial):
    def test_after_a_clean_minute_the_old_version_is_deleted_and_the_new_one_kept(self):
        self.begin()
        self.assertEqual(self.status(), "trying")
        self.assertTrue(self.old.exists())                # kept while the new one is only being tried
        trial.succeed()
        self.assertEqual(self.status(), "ok")
        self.assertFalse(self.old.exists())
        self.assertFalse(self.old.parent.exists())        # the "x" folder it was unpacked into is left empty, so it goes
        self.assertTrue((self.new / EXE).exists())
        self.assertIn("removed", trial.summary()["message"])

    def test_the_watcher_marks_a_quiet_minute_as_good(self):
        self.begin()
        with patch.object(trial, "BEAT", 0.01), patch.object(trial, "HEALTHY_SECONDS", 0.05):
            trial.start(hooks=False)
            for _ in range(200):
                if self.status() == "ok":
                    break
                time.sleep(0.02)
        self.assertEqual(self.status(), "ok")
        self.assertFalse(self.old.exists())

    def test_an_old_folder_that_is_in_use_is_retried_at_the_next_start(self):
        self.begin()
        with patch.object(trial.shutil, "rmtree", lambda *a, **k: None):         # as if the files were locked
            trial.succeed()
        self.assertTrue(self.old.exists())
        self.assertFalse(trial.load()["removed"])
        trial.start(hooks=False)
        self.assertFalse(self.old.exists())
        self.assertTrue(trial.load()["removed"])

    def test_a_downloaded_old_update_goes_with_its_own_folder(self):
        old_update = make_app(self.updates / "v0.8.5" / "AgentRelay")
        (self.updates / "v0.8.5" / ".verified").write_text("{}")
        sys.executable = str(old_update / EXE)
        self.begin()
        trial.succeed()
        self.assertFalse((self.updates / "v0.8.5").exists())
        self.assertTrue(self.new.exists())


class BadFirstStart(Trial):
    def test_an_error_in_the_first_minute_sets_the_new_version_aside_and_starts_the_old_one_again(self):
        self.begin("C:/proj")
        quit_app = MagicMock()
        with patch.object(trial.subprocess, "Popen") as popen:
            trial.note_error("KeyError: boom")
            self.assertTrue(trial.fail(trial.ERRORS[0], quit_app))
        popen.assert_called_once()
        self.assertEqual(popen.call_args[0][0], [str(self.old / EXE), "--relay", "C:/proj"])
        quit_app.assert_called_once()
        self.assertEqual(self.status(), "failed")
        self.assertTrue(self.old.exists())                # the backup is untouched
        self.assertFalse((self.updates / "v0.9.0").exists())
        self.assertIn("0.9.0", trial.bad())

    def test_the_old_version_never_offers_the_one_that_failed_but_a_newer_one_is_still_offered(self):
        self.begin()
        with patch.object(trial.subprocess, "Popen"):
            trial.fail("window did not open")
        self.version[0] = "0.8.0"                         # the old version is running again
        trial.start(hooks=False)
        self.assertFalse(appupdate._offered("0.9.0"))
        self.assertTrue(appupdate._offered("0.9.1"))
        appupdate.STATE.update(latest="0.9.0")
        self.assertFalse(appupdate.status()["newer"])
        self.assertEqual(appupdate.status()["trial"]["state"], "failed")
        self.assertIn("set aside", appupdate.status()["trial"]["message"])

    def test_a_startup_crash_is_a_bad_first_start_only_while_a_trial_is_on(self):
        with patch.object(trial.subprocess, "Popen") as popen:
            self.assertFalse(trial.startup_failed("no trial, so nothing to do"))
        popen.assert_not_called()
        self.begin()
        with patch.object(trial.subprocess, "Popen"):
            self.assertTrue(trial.startup_failed("it closed with an error (code 1)"))
        self.assertEqual(self.status(), "failed")

    def test_without_the_old_program_the_new_one_is_still_set_aside_and_nothing_is_started(self):
        self.begin()
        (self.old / EXE).unlink()
        with patch.object(trial.subprocess, "Popen") as popen:
            trial.fail("x")
        popen.assert_not_called()
        self.assertEqual(self.status(), "failed")

    def test_a_new_version_that_never_came_up_is_set_aside_when_the_old_one_is_next_opened(self):
        trial.begin("0.9.0", "")
        data = trial.load()
        data["startedAt"] = time.time() - trial.NEVER_STARTED_SECONDS - 5
        trial.save(data)
        trial.start(hooks=False)                           # still the old version running
        self.assertEqual(self.status(), "failed")
        self.assertIn("0.9.0", trial.bad())
        self.assertFalse((self.updates / "v0.9.0").exists())

    def test_a_trial_that_just_began_is_left_alone(self):
        trial.begin("0.9.0", "")
        trial.start(hooks=False)
        self.assertEqual(self.status(), "trying")
        self.assertTrue(self.new.exists())


class Safety(Trial):
    def test_only_a_real_app_folder_that_is_not_the_running_one_is_deleted(self):
        plain = self.root / "Documents"
        plain.mkdir()
        (plain / "notes.txt").write_text("mine")
        self.assertFalse(trial.remove_folder(plain))
        self.assertTrue((plain / "notes.txt").exists())
        sys.executable = str(self.new / EXE)
        self.assertFalse(trial.remove_folder(self.new))                       # the running copy
        self.assertFalse(trial.remove_folder(self.new.parent))                # a folder above the running copy
        self.assertFalse(trial.remove_folder(self.root.anchor))               # a drive root
        self.assertTrue(self.new.exists())
        self.assertTrue(trial.remove_folder(self.root / "already-gone"))

    def test_damaged_notes_are_ignored(self):
        (self.updates / "trial.json").write_text("{broken")
        (self.updates / "bad-versions.json").write_text("nope")
        self.assertIsNone(trial.load())
        self.assertEqual(trial.bad(), set())
        trial.start(hooks=False)
        self.assertEqual(trial.summary()["state"], "none")


class Relaunch(Trial):
    def test_restart_to_update_leaves_the_trial_note_before_the_new_version_starts(self):
        appupdate.STATE.update(latest="0.9.0")
        (self.updates / "v0.9.0" / ".verified").write_text(json.dumps({"version": "0.9.0", "exe": "AgentRelay/" + EXE}))
        with patch.object(appupdate.subprocess, "Popen") as popen:
            ok, message = appupdate.relaunch("C:/proj")
        self.assertTrue(ok)
        popen.assert_called_once()
        note = trial.load()
        self.assertEqual((note["version"], note["status"], note["previous"]["version"], note["project"]), ("0.9.0", "trying", "0.8.0", "C:/proj"))
        self.assertIn("started cleanly", message)

    def test_a_new_version_that_cannot_even_be_launched_leaves_no_trial_behind(self):
        (self.updates / "v0.9.0" / ".verified").write_text(json.dumps({"version": "0.9.0", "exe": "AgentRelay/" + EXE}))
        with patch.object(appupdate.subprocess, "Popen", side_effect=OSError("blocked")):
            ok, _ = appupdate.relaunch("")
        self.assertFalse(ok)
        self.assertIsNone(trial.load())


if __name__ == "__main__":
    unittest.main()
