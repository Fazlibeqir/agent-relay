import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import phases  # noqa: E402
import server  # noqa: E402


def row(pid, ppid, name, cmd=""):
    return {"pid": pid, "ppid": ppid, "name": name, "cmd": cmd}


# relay launcher 10 -> bash 11 (the relay) -> timeout 12 -> bash 13 -> powershell 14 -> godot 15; an unrelated process 99
ROWS = {r["pid"]: r for r in (row(10, 1, "powershell.exe"), row(11, 10, "bash.exe"), row(12, 11, "timeout.exe"), row(13, 12, "bash.exe"),
                              row(14, 13, "powershell.exe"), row(15, 14, "godot.exe"), row(99, 1, "timeout.exe"))}


class SkipBaseline(unittest.TestCase):
    def run_skip(self, rows, tree, roots):
        killed = []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(appapi, "relay_tree", return_value=(tree, roots)), \
                mock.patch.object(appapi.osops, "process_table", return_value=rows), mock.patch.object(appapi.osops, "kill_pid", side_effect=killed.append):
            result = appapi.skip_baseline(tmp)
            note = (Path(tmp) / ".relay" / "skip-baseline").exists()
        return result, killed, note

    def test_it_ends_only_the_test_run_and_leaves_a_note(self):
        result, killed, note = self.run_skip(ROWS, [10, 11, 12, 13, 14, 15], [10])
        self.assertTrue(result["ok"])
        self.assertEqual(sorted(killed), [12, 13, 14, 15])          # the timeout and all below it; never the relay (10, 11) or another project's process (99)
        self.assertEqual(killed, sorted(killed, reverse=True))      # children before parents
        self.assertTrue(note)

    def test_without_a_running_test_it_changes_nothing(self):
        rows = {k: v for k, v in ROWS.items() if k in (10, 11)}
        result, killed, note = self.run_skip(rows, [10, 11], [10])
        self.assertFalse(result["ok"])
        self.assertEqual(killed, [])
        self.assertFalse(note)

    def test_without_a_relay_it_changes_nothing(self):
        result, killed, note = self.run_skip(ROWS, [], [])
        self.assertFalse(result["ok"])
        self.assertEqual((killed, note), ([], False))


TEST_CMD = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ops/run-checks.ps1 -Godot 'C:/g/godot.exe'"
# The shape seen on Windows: the bash that started the test run has exited, so timeout (22) and bash -c (23) are not linked to the relay by parent id.
ORPHANS = {r["pid"]: r for r in (row(10, 1, "powershell.exe"), row(11, 10, "bash.exe"),
                                  row(22, 777, "timeout.exe", "timeout.exe --kill-after=60 5400 bash -c \"" + TEST_CMD + "\""),
                                  row(23, 888, "bash.exe", "bash.exe -c \"" + TEST_CMD + "\""),
                                  row(24, 23, "powershell.exe", "C:/Windows/powershell.exe " + TEST_CMD.split(" ", 1)[1]),
                                  row(25, 24, "Godot_console.exe"), row(26, 25, "Godot.exe"), row(99, 1, "notepad.exe", "notepad.exe notes.txt"))}


class SkipBaselineOrphaned(unittest.TestCase):
    def run_skip(self, rows, log_text=TEST_CMD):
        killed = []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(appapi, "relay_tree", return_value=([10, 11], [10])),                 mock.patch.object(appapi.osops, "process_table", return_value=rows), mock.patch.object(appapi.osops, "kill_pid", side_effect=killed.append):
            (Path(tmp) / "relay.log").write_text("[2026-12-01 00:47:47] test command: " + log_text + "\n[2026-12-01 00:47:47] running baseline\n", encoding="utf-8")
            result = appapi.skip_baseline(tmp)
            note = (Path(tmp) / ".relay" / "skip-baseline").exists()
        return result, killed, note

    def test_it_finds_a_test_run_that_is_no_longer_linked_to_the_relay_by_its_command_line(self):
        result, killed, note = self.run_skip(ORPHANS)
        self.assertTrue(result["ok"])
        self.assertEqual(sorted(killed), [22, 23, 24, 25, 26])      # the test run and everything below it; not the relay (10, 11) and not an unrelated program
        self.assertTrue(note)

    def test_two_test_runs_are_not_guessed_between(self):
        rows = dict(ORPHANS); rows[30] = row(30, 555, "timeout.exe", "timeout.exe --kill-after=60 5400 bash -c \"" + TEST_CMD + "\"")
        result, killed, note = self.run_skip(rows)
        self.assertFalse(result["ok"])
        self.assertEqual((killed, note), ([], False))

    def test_without_a_known_test_command_it_changes_nothing(self):
        result, killed, note = self.run_skip(ORPHANS, log_text="")
        self.assertFalse(result["ok"])
        self.assertEqual((killed, note), ([], False))


class Wiring(unittest.TestCase):
    def test_the_log_line_is_a_marker_that_teaches_no_duration(self):
        self.assertEqual(server.kind_of("baseline skipped: you chose to skip it. The first round's tests run the full suite instead"), "BASELINE_SKIP")
        self.assertIsNone(server.kind_of("baseline skipped: a full suite already passed this week and nothing unexpected happened since"))
        events = [{"t": 1000, "msg": "running baseline test suite — full run due: x"}, {"t": 1200, "msg": "baseline skipped: you chose to skip it."}]
        self.assertNotIn("BASELINE", phases.observations(events, server.kind_of))

    def test_the_page_and_the_kit_script_have_it(self):
        page = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("/api/relay/skip-baseline", page)
        self.assertIn("id=\"skipbase\"", page)
        self.assertIn("/api/relay/skip-baseline", (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8"))
        script = (ROOT / "template" / "relay-files.sh").read_text(encoding="utf-8")
        self.assertGreaterEqual(script.count(".relay/skip-baseline"), 3)


if __name__ == "__main__":
    unittest.main()
