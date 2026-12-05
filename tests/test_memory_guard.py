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
            conf = mem.settings(tmp)                                      # unusable values and "auto" mean the defaults
            self.assertEqual((conf["floorMB"], conf["laneMB"], conf["laneSource"]), (3072, 1500, "default"))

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


class MeasuredLanes(unittest.TestCase):
    def record(self, tmp, free_values, lanes):
        values = iter(free_values)
        stop = Path(tmp) / "watch.json.stop"
        calls = []

        def fake_read():
            try:
                return {"totalMB": 16384, "freeMB": next(values)}
            except StopIteration:
                stop.write_text("")
                return {"totalMB": 16384, "freeMB": free_values[-1]}
        with mock.patch.object(mem, "read", fake_read):
            return mem.watch(Path(tmp) / "watch.json", lanes, nap=lambda _: calls.append(1))

    def test_the_lowest_free_memory_while_lanes_run_becomes_the_size_of_one_lane(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = self.record(tmp, [9000, 8000, 5000, 6000], 3)
            self.assertEqual((record["startMB"], record["lowMB"]), (9000, 5000))
            self.assertEqual(mem.learn(Path(tmp) / "watch.json", tmp), 1333)           # (9000 - 5000) / 3
            self.assertEqual(mem.settings(tmp)["laneMB"], 1333)
            self.assertEqual(mem.settings(tmp)["laneSource"], "measured")
            self.assertFalse((Path(tmp) / "watch.json").exists())                      # the recording is used up

    def test_a_setting_beats_the_measurement_and_a_calm_run_does_not_forget_it_at_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.record(tmp, [9000, 3000], 2)
            mem.learn(Path(tmp) / "watch.json", tmp)                                    # 3000 per lane
            self.record(tmp, [9000, 8800], 2)
            self.assertEqual(mem.learn(Path(tmp) / "watch.json", tmp), 2100)            # 100 measured, but never below 70 % of the old value
            (Path(tmp) / "relay.settings.json").write_text(json.dumps({"laneMemoryMB": 2500}))
            self.assertEqual((mem.settings(tmp)["laneMB"], mem.settings(tmp)["laneSource"]), (2500, "setting"))

    def test_nothing_measured_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.record(tmp, [9000, 9000], 2)
            self.assertIsNone(mem.learn(Path(tmp) / "watch.json", tmp))
            self.assertIsNone(mem.learned_lane_mb(tmp))
            self.assertIsNone(mem.learn(Path(tmp) / "missing.json", tmp))

    def test_a_measured_value_is_kept_in_a_sensible_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.record(tmp, [16000, 100], 1)
            self.assertEqual(mem.learn(Path(tmp) / "watch.json", tmp), 8000)

    def test_priority_follows_the_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(mem.settings(tmp)["lowPriority"])
            (Path(tmp) / "relay.settings.json").write_text(json.dumps({"lowPriority": False}))
            self.assertFalse(mem.settings(tmp)["lowPriority"])
            out = subprocess.run([sys.executable, str(TOOL), "priority", tmp], capture_output=True, text=True).stdout.strip()
            self.assertEqual(out, "0")


class GodotRunTool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".relay").mkdir()

    def conf(self, **kw):
        (self.root / "relay.settings.json").write_text(json.dumps(kw))

    def test_a_godot_run_goes_through_and_leaves_no_lock(self):
        with fake(12000):
            code = mem.godot_run(self.root, [sys.executable, "-c", "raise SystemExit(7)"], say=lambda *_: None)
        self.assertEqual(code, 7)
        self.assertFalse((self.root / ".relay" / "godot.lock").exists())

    def test_a_run_that_takes_too_long_is_ended_with_124(self):
        self.conf(godotTimeoutMinutes=0.03)
        said = []
        with fake(12000):
            started = time.time()
            code = mem.godot_run(self.root, [sys.executable, "-c", "import time; time.sleep(60)"], say=said.append)
        self.assertEqual(code, 124)
        self.assertLess(time.time() - started, 30)
        self.assertTrue(any("may take at most" in line for line in said))
        self.assertFalse((self.root / ".relay" / "godot.lock").exists())

    def test_tight_memory_waits_and_then_goes_on_instead_of_stopping_the_relay(self):
        said, naps, now = [], [], [0.0]

        def nap(seconds):
            naps.append(seconds)
            now[0] += seconds
        with fake(500):
            code = mem.godot_run(self.root, [sys.executable, "-c", "pass"], say=said.append, nap=nap, clock=lambda: now[0])
        self.assertEqual(code, 0)
        self.assertTrue(any("waiting for memory" in line for line in said))
        self.assertTrue(any("starts anyway" in line for line in said))
        self.assertGreaterEqual(sum(naps), 600)

    def test_enough_memory_does_not_wait(self):
        said = []
        with fake(12000):
            mem.godot_run(self.root, [sys.executable, "-c", "pass"], say=said.append)
        self.assertEqual(said, [])

    def test_a_second_run_waits_for_the_first(self):
        import threading
        order = []
        first = [sys.executable, "-c", "import time; time.sleep(2)"]
        with fake(12000):
            t = threading.Thread(target=lambda: (mem.godot_run(self.root, first, say=lambda *_: None), order.append("first")))
            t.start()
            time.sleep(0.8)
            self.assertTrue((self.root / ".relay" / "godot.lock").exists())
            mem.godot_run(self.root, [sys.executable, "-c", "pass"], say=lambda *_: None)
            order.append("second")
            t.join()
        self.assertEqual(order, ["first", "second"])

    def test_a_lock_left_by_a_dead_run_is_broken(self):
        lock = self.root / ".relay" / "godot.lock"
        lock.mkdir()
        (lock / "owner.json").write_text(json.dumps({"pid": 2 ** 22 - 3, "started": time.time()}))       # a process id nobody has
        with fake(12000):
            started = time.time()
            self.assertEqual(mem.godot_run(self.root, [sys.executable, "-c", "pass"], say=lambda *_: None), 0)
        self.assertLess(time.time() - started, 20)

    def test_a_lock_older_than_its_own_time_limit_is_broken_even_if_the_pid_lives(self):
        self.conf(godotTimeoutMinutes=1)
        lock = self.root / ".relay" / "godot.lock"
        lock.mkdir()
        (lock / "owner.json").write_text(json.dumps({"pid": os.getpid(), "started": time.time() - 3600}))
        with fake(12000):
            self.assertEqual(mem.godot_run(self.root, [sys.executable, "-c", "pass"], say=lambda *_: None), 0)

    def test_the_command_line_runs_a_command_after_two_dashes(self):
        with fake(12000):
            r = subprocess.run([sys.executable, str(TOOL), "godot-run", "--root", str(self.root), "--", sys.executable, "-c", "print('godot output')"],
                               capture_output=True, text=True, env={**os.environ, "RELAY_MEMORY_FAKE": "12000"})
        self.assertEqual(r.returncode, 0)
        self.assertIn("godot output", r.stdout)


class MemorySettings(unittest.TestCase):
    def load(self, raw):
        spec = importlib.util.spec_from_file_location("relay_settings_under_test", ROOT / "template" / "relay-settings.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "relay.settings.json"
            path.write_text(json.dumps(raw))
            return module.effective(str(path))

    def test_the_defaults(self):
        cfg, _problems, ok = self.load({})
        self.assertTrue(ok)
        self.assertEqual((cfg["memoryFloorMB"], cfg["laneMemoryMB"], cfg["godotTimeoutMinutes"], cfg["lowPriority"]), (3072, "auto", 60, True))

    def test_good_values_are_kept_and_bad_ones_are_refused(self):
        cfg, _p, ok = self.load({"memoryFloorMB": 0, "laneMemoryMB": 2000, "godotTimeoutMinutes": 0, "lowPriority": False})
        self.assertTrue(ok)
        self.assertEqual((cfg["memoryFloorMB"], cfg["laneMemoryMB"], cfg["lowPriority"]), (0, 2000, False))
        for bad in ({"memoryFloorMB": -5}, {"laneMemoryMB": "lots"}, {"laneMemoryMB": 10}, {"godotTimeoutMinutes": 9999}, {"lowPriority": "yes"}):
            self.assertFalse(self.load(bad)[2], bad)

    def test_the_settings_page_has_the_four_controls_and_saves_them(self):
        html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
        for needle in ('id="mem_floor"', 'id="mem_lane"', 'id="mem_godot"', 'id="mem_low"', "memoryFloorMB:parseInt", "lowPriority:$(\"#mem_low\").checked"):
            self.assertIn(needle, html)
        for key in ("memoryFloorMB", "laneMemoryMB", "godotTimeoutMinutes", "lowPriority"):
            self.assertIn('"%s"' % key, (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8"))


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

    def test_a_side_lane_needs_room_for_one_not_two(self):
        script = 'log() { echo "LOG:$*"; }; round=1; . "%s"; par_memory 2 1; echo "rc=$? allowed=$PAR_ALLOWED"' % (ROOT / "template" / "relay-parallel.sh").as_posix()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "relay-memory.py").write_bytes(TOOL.read_bytes())
            out = subprocess.run([self.bash, "-c", script], cwd=tmp, env={**os.environ, "RELAY_MEMORY_FAKE": "5120"}, capture_output=True, text=True, encoding="utf-8", timeout=60).stdout
        self.assertIn("rc=0 allowed=1", out)

    def test_measuring_the_lanes_leaves_nothing_behind(self):
        script = 'log() { echo "LOG:$*"; }; round=1; . "%s"; par_watch_start 2; sleep 1; par_watch_end; ls .relay' % (ROOT / "template" / "relay-parallel.sh").as_posix()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "relay-memory.py").write_bytes(TOOL.read_bytes())
            out = subprocess.run([self.bash, "-c", script], cwd=tmp, env={**os.environ, "RELAY_MEMORY_FAKE": "9000"}, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("mem-watch", out.stdout)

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
