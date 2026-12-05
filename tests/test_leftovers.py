"""Forgotten programs: only short-listed, orphaned, long-running programs are offered; this app, the relay and everything it started, browsers and the AI apps never
are; and stopping re-checks each one first."""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import leftovers  # noqa: E402

NOW = 1_000_000_000.0
HOUR = 3600.0


def proc(pid, ppid, name, hours, cmd="", mb=50):
    return {"pid": pid, "ppid": ppid, "name": name, "started": NOW - hours * HOUR, "mb": mb, "cmd": cmd}


class Leftovers(unittest.TestCase):
    def ids(self, rows, own=1000):
        return [i["pid"] for i in leftovers.find(rows, NOW, own)]

    def test_an_orphaned_old_test_server_is_listed(self):
        rows = [proc(10, 999, "python", 40, 'python -B "C:/work/relay-automation-fixture/fixture-board" --port 8884', 44), proc(1000, 5, "python", 1, "agent_relay_app")]
        found = leftovers.find(rows, NOW, 1000)
        self.assertEqual([i["pid"] for i in found], [10])
        self.assertEqual(found[0]["label"], "A test server")

    def test_a_program_whose_parent_is_still_running_is_not_forgotten(self):
        rows = [proc(5, 1, "explorer", 100), proc(10, 5, "python", 40, "python fixture.py --port 8800")]
        self.assertEqual(self.ids(rows), [])

    def test_a_recent_program_is_left_alone(self):
        self.assertEqual(self.ids([proc(10, 999, "python", 1, "python fixture.py --port 8800")]), [])

    def test_browser_helpers_need_longer_than_other_programs(self):
        self.assertEqual(self.ids([proc(10, 999, "agent-browser-win32-x64", 5)]), [])
        self.assertEqual(self.ids([proc(10, 999, "agent-browser-win32-x64", 13)]), [10])

    def test_other_programs_are_never_listed_however_old(self):
        rows = [proc(i, 999, name, 500) for i, name in enumerate(("chrome", "claude", "chatgpt", "codex", "msedgewebview2", "explorer", "svchost", "steam"), start=10)]
        self.assertEqual(self.ids(rows), [])

    def test_a_python_script_with_no_sign_of_being_a_server_is_left_alone(self):
        self.assertEqual(self.ids([proc(10, 999, "python", 40, "python C:/Users/me/notes/tidy.py")]), [])

    def test_the_relay_and_everything_it_started_are_protected(self):
        rows = [proc(20, 999, "bash", 30, "bash relay-parallel.sh"), proc(21, 20, "python", 30, "python fixture.py --port 8800"),
                proc(22, 21, "godot", 30, "godot --headless")]
        self.assertEqual(self.ids(rows), [])

    def test_this_app_and_what_started_it_are_protected(self):
        rows = [proc(30, 999, "python", 30, "python fixture.py --port 8800"), proc(31, 30, "python", 30, "python server.py --port 8765")]
        self.assertEqual(self.ids(rows, own=31), [])

    def test_the_biggest_comes_first_and_godot_and_ffmpeg_are_covered(self):
        rows = [proc(10, 999, "godot", 5, mb=900), proc(11, 999, "ffmpeg", 5, mb=100), proc(12, 999, "python", 5, "python fixture.py", mb=40)]
        self.assertEqual(self.ids(rows), [10, 11, 12])

    def test_stop_closes_only_what_was_listed_and_still_matches(self):
        rows = [proc(10, 999, "python", 40, "python fixture.py --port 8800", 44), proc(11, 999, "python", 40, "python fixture.py --port 8801", 44), proc(12, 5, "python", 40, "python fixture.py"), proc(5, 1, "explorer", 100)]
        ended = []
        chosen = [{"pid": 10, "started": round(NOW - 40 * HOUR)}, {"pid": 12, "started": round(NOW - 40 * HOUR)}, {"pid": 99, "started": 1}, {"junk": 1}]
        result = leftovers.stop(chosen, rows, NOW, end=lambda pid: ended.append(pid) or True)
        self.assertEqual(ended, [10])
        self.assertEqual([s["pid"] for s in result["stopped"]], [10])
        self.assertEqual(sorted(s["pid"] for s in result["skipped"]), [12, 99])
        self.assertEqual(result["mb"], 44)

    def test_a_reused_number_with_a_different_start_time_is_not_stopped(self):
        rows = [proc(10, 999, "python", 40, "python fixture.py")]
        ended = []
        result = leftovers.stop([{"pid": 10, "started": round(NOW - 1 * HOUR)}], rows, NOW, end=lambda pid: ended.append(pid) or True)
        self.assertEqual((ended, result["stopped"]), ([], []))

    def test_a_refused_stop_is_reported(self):
        rows = [proc(10, 999, "python", 40, "python fixture.py")]
        result = leftovers.stop([{"pid": 10, "started": round(NOW - 40 * HOUR)}], rows, NOW, end=lambda pid: False)
        self.assertEqual(result["stopped"], [])
        self.assertEqual(len(result["skipped"]), 1)

    def test_stop_with_nothing_chosen_does_nothing(self):
        self.assertEqual(leftovers.stop(None, [], NOW, end=lambda pid: 1 / 0)["stopped"], [])


if __name__ == "__main__":
    unittest.main()
