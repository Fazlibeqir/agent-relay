"""Memory guards (#85): how many lanes the free memory allows, the Overview note, and the limits on Godot runs the app starts (one at a time, memory floor, timeout,
lower priority, a Windows Job Object)."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import osops  # noqa: E402
import server  # noqa: E402
import testruns  # noqa: E402

TOOL = ROOT / "template" / "relay-memory.py"
spec = importlib.util.spec_from_file_location("relay_memory_under_test", TOOL)
mem = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mem)

SLEEP = '"%s" -c "import time; time.sleep(60)"' % sys.executable


def fake(free_mb, total_mb=16384):
    return mock.patch.dict(os.environ, {"RELAY_MEMORY_FAKE": "%d,%d" % (free_mb, total_mb)})


class LaneBudget(unittest.TestCase):
    def test_a_fake_reader_gives_zero_one_and_three_lanes(self):
        # floor 3 GB, 1.5 GB per lane, 3 lanes wanted
        self.assertEqual(mem.lanes_allowed(3, 1024), 0)              # 1 GB free: below the floor
        self.assertEqual(mem.lanes_allowed(3, 5120), 1)              # 5 GB free: 2 GB usable, one lane
        self.assertEqual(mem.lanes_allowed(3, 8192), 3)              # 8 GB free: 5 GB usable, all three
        self.assertEqual(mem.lanes_allowed(2, 8192), 2)              # never more than were wanted
        self.assertEqual(mem.lanes_allowed(3, 3072), 0)              # exactly the floor leaves nothing

    def test_unreadable_memory_or_a_zero_floor_never_holds_anything_back(self):
        self.assertEqual(mem.lanes_allowed(3, None), 3)
        self.assertEqual(mem.lanes_allowed(3, 100, floor_mb=0), 3)

    def test_the_smaller_of_free_ram_and_free_commit_charge_counts(self):
        self.assertEqual(mem.usable_mb({"freeMB": 9000, "commitFreeMB": 2000}), 2000)
        self.assertEqual(mem.usable_mb({"freeMB": 9000}), 9000)
        self.assertIsNone(mem.usable_mb(None))

    def test_the_sentence_for_the_log_says_how_many_lanes_start(self):
        with tempfile.TemporaryDirectory() as tmp, fake(5120):
            allowed, why = mem.decide(3, tmp)
        self.assertEqual(allowed, 1)
        self.assertIn("1 of 3 lanes start", why)
        self.assertIn("5.0 GB free", why)
        self.assertIn("3.0 GB kept", why)
        with tempfile.TemporaryDirectory() as tmp, fake(1024):
            allowed, why = mem.decide(2, tmp)
        self.assertEqual(allowed, 0)
        self.assertIn("no lane starts", why)
        with tempfile.TemporaryDirectory() as tmp, fake(9000):
            self.assertEqual(mem.decide(2, tmp), (2, ""))             # nothing held back: nothing to say

    def test_the_settings_change_the_floor_and_the_lane_size(self):
        with tempfile.TemporaryDirectory() as tmp, fake(6000):
            (Path(tmp) / "relay.settings.json").write_text(json.dumps({"memoryFloorMB": 1000, "laneMemoryMB": 2000}))
            self.assertEqual(mem.decide(5, tmp)[0], 2)                # (6000 - 1000) / 2000
            (Path(tmp) / "relay.settings.json").write_text(json.dumps({"memoryFloorMB": "lots", "laneMemoryMB": "auto"}))
            self.assertEqual(mem.settings(tmp), {"floorMB": 3072, "laneMB": 1500})      # unusable values and "auto" mean the defaults

    def test_the_command_line_prints_the_count_and_the_sentence(self):
        env = {**os.environ, "RELAY_MEMORY_FAKE": "1024"}
        out = subprocess.run([sys.executable, str(TOOL), "lanes", "3"], capture_output=True, text=True, env=env, cwd=tempfile.gettempdir()).stdout.strip()
        self.assertTrue(out.startswith("0|waiting for memory: memory is tight"), out)
        env["RELAY_MEMORY_FAKE"] = "not a number"
        out = subprocess.run([sys.executable, str(TOOL), "lanes", "3"], capture_output=True, text=True, env=env, cwd=tempfile.gettempdir()).stdout.strip()
        self.assertEqual(out, "3|")                                   # unreadable: everything may start

    def test_this_computers_memory_can_be_read(self):
        reading = mem.read()
        if reading is None:
            self.skipTest("memory cannot be read on this computer")
        self.assertGreater(reading["totalMB"], reading["freeMB"] > 0 and 0)
        self.assertGreater(reading["freeMB"], 0)

    def test_the_relay_files_include_the_guard(self):
        import appapi
        self.assertIn("relay-memory.py", appapi.RELAY_FILES)


class Overview(unittest.TestCase):
    def test_the_state_says_when_lanes_were_held_back_for_memory(self):
        stamp = lambda ago: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - ago))      # noqa: E731
        with tempfile.TemporaryDirectory() as tmp:
            relay = Path(tmp)
            (relay / "relay.log").write_text("\n".join("[%s] %s" % (stamp(a), m) for a, m in (
                (300, "relay started on branch agent-run"),
                (60, "round 2 — parallel: waiting for memory: memory is tight (1.0 GB free, 3.0 GB kept for your own programs, about 1.5 GB per lane); no lane starts"))) + "\n", encoding="utf-8")
            (relay / ".relay.lock").mkdir()
            note = server.build_state(relay, [])["memoryNote"]
        self.assertTrue(note["msg"].startswith("waiting for memory: memory is tight"))
        self.assertIn("memoryNote", (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8"))

    def test_no_note_when_nothing_was_held_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            relay = Path(tmp)
            (relay / "relay.log").write_text("[%s] relay started on branch agent-run\n" % time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
            self.assertIsNone(server.build_state(relay, [])["memoryNote"])


class ShellGuard(unittest.TestCase):
    def setUp(self):
        self.bash = os.environ.get("BASH_BIN") or (r"C:\Program Files\Git\bin\bash.exe" if os.name == "nt" else "bash")
        if not Path(self.bash).exists() and os.name == "nt":
            self.skipTest("Git Bash is required")

    def run_guard(self, free, wanted, settings=None):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "relay-memory.py").write_bytes(TOOL.read_bytes())
            if settings is not None:
                (Path(tmp) / "relay.settings.json").write_text(json.dumps(settings))
            script = 'log() { echo "LOG:$*"; }; round=1; . "%s"; par_memory %d; echo "rc=$? allowed=$PAR_ALLOWED"' % ((ROOT / "template" / "relay-parallel.sh").as_posix(), wanted)
            r = subprocess.run([self.bash, "-c", script], cwd=tmp, env={**os.environ, "RELAY_MEMORY_FAKE": str(free)}, capture_output=True, text=True, encoding="utf-8", timeout=60)
        return r.stdout

    def test_par_memory_fails_the_round_only_when_fewer_than_two_lanes_fit(self):
        self.assertIn("rc=1 allowed=0", self.run_guard(1024, 3))
        self.assertIn("rc=1 allowed=1", self.run_guard(5120, 3))
        self.assertIn("rc=0 allowed=3", self.run_guard(9000, 3))
        self.assertIn("rc=0 allowed=2", self.run_guard(1024, 2, {"memoryFloorMB": 0}))

    def test_par_memory_logs_the_reason_and_stays_quiet_when_nothing_is_held_back(self):
        self.assertIn("LOG:round 1 — parallel: waiting for memory", self.run_guard(1024, 3))
        self.assertNotIn("LOG:", self.run_guard(9000, 3))


@unittest.skipUnless(os.name == "nt", "the Windows priority class and Job Object")
class WindowsLimits(unittest.TestCase):
    def priority_class(self, proc):
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetPriorityClass.restype = ctypes.c_uint
        k.GetPriorityClass.argtypes = [ctypes.c_void_p]
        return k.GetPriorityClass(int(proc._handle))

    def test_a_lowered_program_runs_at_below_normal_priority(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdin=subprocess.DEVNULL, **osops.lower_priority_kwargs())
        self.addCleanup(lambda: (proc.kill(), proc.wait(), proc.stdout and proc.stdout.close()))
        self.assertEqual(self.priority_class(proc), 0x4000)

    def test_closing_the_job_ends_the_program(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL, creationflags=osops.NO_WINDOW)
        self.addCleanup(lambda: (proc.kill(), proc.wait(), proc.stdout and proc.stdout.close()))
        job = osops.KillOnClose.adopt(proc)
        self.assertIsNotNone(job)
        self.assertIsNone(proc.poll())
        job.close()
        self.assertIsNotNone(proc.wait(timeout=10))

    def test_the_whole_tree_ends_with_the_job(self):
        code = "import subprocess,sys,time; c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); print(c.pid, flush=True); time.sleep(60)"
        proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, creationflags=osops.NO_WINDOW)
        self.addCleanup(lambda: (proc.kill(), proc.wait(), proc.stdout and proc.stdout.close()))
        job = osops.KillOnClose.adopt(proc)
        child = int(proc.stdout.readline())
        self.assertIn(child, osops.process_table())
        job.close()
        proc.wait(timeout=10)
        deadline = time.time() + 10
        while time.time() < deadline and child in osops.process_table():
            time.sleep(0.2)
        self.assertNotIn(child, osops.process_table())


class GodotRuns(unittest.TestCase):
    def setUp(self):
        self.temps = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for project in self.temps:
            testruns.stop(project.name)
        for project in self.temps:
            testruns.settle(project.name)
            project.cleanup()

    def project(self, settings=None):
        temp = tempfile.TemporaryDirectory()
        self.temps.append(temp)
        root = Path(temp.name)
        (root / ".relay").mkdir()
        if settings is not None:
            (root / "relay.settings.json").write_text(json.dumps(settings))
        return root

    def configure(self, root, command):
        testruns.save_config(root, command, "")

    def test_a_godot_run_does_not_start_when_memory_is_below_the_floor(self):
        root = self.project()
        self.configure(root, SLEEP + " godot")
        with fake(1024):
            result = testruns.start(root, "all")
        self.assertFalse(result["ok"])
        self.assertIn("1.0 GB of memory is free", result["error"])
        self.assertIn("memoryFloorMB", result["error"])
        self.assertEqual(testruns.status(root)["state"], "none")

    def test_a_run_that_does_not_name_godot_is_not_held_back_by_memory(self):
        root = self.project()
        self.configure(root, SLEEP)
        with fake(1024):
            self.assertTrue(testruns.start(root, "all")["ok"])

    def test_a_zero_floor_turns_the_check_off(self):
        root = self.project({"memoryFloorMB": 0})
        self.configure(root, SLEEP + " godot")
        with fake(1024):
            self.assertTrue(testruns.start(root, "all")["ok"])

    def test_godot_runs_go_one_at_a_time_across_projects(self):
        first, second = self.project(), self.project()
        self.configure(first, SLEEP + " godot")
        self.configure(second, SLEEP + " godot")
        with fake(12000):
            self.assertTrue(testruns.start(first, "all")["ok"])
            refused = testruns.start(second, "all")
        self.assertFalse(refused["ok"])
        self.assertIn("Another Godot run is going", refused["error"])
        testruns.stop(first)
        testruns.settle(first)
        with fake(12000):
            self.assertTrue(testruns.start(second, "all")["ok"])

    def test_a_godot_run_is_ended_when_it_takes_too_long(self):
        root = self.project({"godotTimeoutMinutes": 0.03})            # about two seconds
        self.configure(root, SLEEP + " godot")
        with fake(12000):
            self.assertTrue(testruns.start(root, "all")["ok"])
        testruns.settle(root, timeout=30)
        status = testruns.status(root)
        self.assertEqual(status["state"], "timeout")
        self.assertIn("may take at most", status["output"])
        self.assertLess(status["seconds"], 30)

    def test_another_kind_of_run_has_no_time_limit_of_its_own(self):
        root = self.project({"godotTimeoutMinutes": 0.01})
        self.configure(root, SLEEP)
        self.assertTrue(testruns.start(root, "all")["ok"])
        time.sleep(1.5)
        self.assertEqual(testruns.status(root)["state"], "running")

    @unittest.skipUnless(os.name == "nt", "the Windows priority class")
    def test_a_godot_run_starts_at_below_normal_priority(self):
        root = self.project()
        self.configure(root, SLEEP + " godot")
        with fake(12000):
            self.assertTrue(testruns.start(root, "all")["ok"])
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetPriorityClass.restype = ctypes.c_uint
        k.GetPriorityClass.argtypes = [ctypes.c_void_p]
        self.assertEqual(k.GetPriorityClass(int(testruns.LIVE[str(root)]._handle)), 0x4000)

    def test_the_tests_tab_names_the_new_end(self):
        self.assertIn("timeout:", (ROOT / "dashboard" / "tests.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
