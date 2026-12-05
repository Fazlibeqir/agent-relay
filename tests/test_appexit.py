"""Closing the app closes the test runs and games it started (and what they started), and nothing else."""
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appexit  # noqa: E402
import launcher  # noqa: E402
import osops  # noqa: E402
import testruns  # noqa: E402

SLEEP = "import time; time.sleep(120)"
PARENT = ("import subprocess, sys, time\n"
          "child = subprocess.Popen([sys.executable, '-c', %r])\n"
          "open(sys.argv[1], 'w').write(str(child.pid))\n"
          "time.sleep(120)\n") % SLEEP


def alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True, text=True, creationflags=osops.NO_WINDOW).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:                                              # an ended program nobody has collected yet is a "zombie": it no longer runs
        with open("/proc/%d/stat" % pid) as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def gone(pid, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(0.2)
    return False


class AppExit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.procs = []
        self.addCleanup(self.cleanup)
        testruns.LIVE.clear()
        launcher.PROCESS.clear()

    def cleanup(self):
        testruns.LIVE.clear()
        launcher.PROCESS.clear()
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()

    def spawn(self, code, *args):
        p = subprocess.Popen([sys.executable, "-c", code, *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=osops.NO_WINDOW)
        self.procs.append(p)
        return p

    def child_pid(self, path):
        end = time.time() + 10
        while time.time() < end:
            try:
                return int(pathlib.Path(path).read_text())
            except (OSError, ValueError):
                time.sleep(0.1)
        self.fail("the test run never started its child")

    def test_a_running_test_run_and_what_it_started_are_stopped(self):
        marker = str(pathlib.Path(self.tmp.name) / "child.txt")
        run = self.spawn(PARENT, marker)
        testruns.LIVE["project-a"] = run
        child = self.child_pid(marker)
        self.assertTrue(alive(child))
        stopped = appexit.shutdown()
        self.assertEqual(stopped, [("test run", run.pid)])
        self.assertTrue(gone(run.pid))
        self.assertTrue(gone(child))

    def test_a_game_launched_from_the_app_is_stopped(self):
        game = self.spawn(SLEEP)
        launcher.PROCESS["project-a"] = game
        self.assertEqual(appexit.shutdown(), [("game", game.pid)])
        self.assertTrue(gone(game.pid))

    def test_nothing_else_is_touched(self):
        bystander = self.spawn(SLEEP)
        finished = self.spawn("pass")
        finished.wait()
        testruns.LIVE["done"] = finished              # an ended run is left alone
        game = self.spawn(SLEEP)
        launcher.PROCESS["g"] = game
        appexit.shutdown()
        self.assertTrue(gone(game.pid))
        self.assertTrue(alive(bystander.pid))

    def test_nothing_running_means_nothing_stopped(self):
        self.assertEqual(appexit.shutdown(rows={}, kill=lambda pid: self.fail("nothing should be stopped")), [])

    def test_leaving_python_normally_runs_the_cleanup(self):
        marker = str(pathlib.Path(self.tmp.name) / "pid.txt")
        script = ("import subprocess, sys\n"
                  "sys.path.insert(0, %r)\n"
                  "import appexit, launcher\n"
                  "p = subprocess.Popen([sys.executable, '-c', %r])\n"
                  "launcher.PROCESS['p'] = p\n"
                  "open(%r, 'w').write(str(p.pid))\n") % (str(ROOT / "dashboard"), SLEEP, marker)
        subprocess.run([sys.executable, "-c", script], check=True, timeout=60, creationflags=osops.NO_WINDOW)
        pid = self.child_pid(marker)
        self.assertTrue(gone(pid), "the program was still running after the app ended")


if __name__ == "__main__":
    unittest.main()
