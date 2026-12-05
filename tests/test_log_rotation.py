"""relay.log is rotated by size without losing a line when nothing is writing, and a worker that still has it open keeps working and loses at most the odd line in the instant of the emptying (relay-logs.py), and from the Storage tab."""
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "template" / "relay-logs.py"
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import storageinfo  # noqa: E402

BASH = os.environ.get("BASH_BIN") or (r"C:\Program Files\Git\bin\bash.exe" if os.name == "nt" else shutil.which("bash"))


def numbers(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as stream:
        return [int(line.split()[0]) for line in stream if line.strip()]


class Rotation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.log = self.dir / "relay.log"

    def rotate(self, *extra):
        done = subprocess.run([sys.executable, str(TOOL), "rotate", str(self.log), *extra], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def files(self):
        return sorted(p.name for p in self.dir.iterdir())

    def every_number(self):
        found = []
        for name in ("relay.log.3.gz", "relay.log.2.gz", "relay.log.1.gz", "relay.log"):
            if (self.dir / name).exists():
                found += numbers(self.dir / name)
        return found

    @unittest.skipUnless(BASH and Path(BASH).exists(), "bash is required")
    def test_25_mb_through_the_real_log_function_leaves_at_most_three_files_and_every_line(self):
        script = r'''
LOG=relay.log
log() { echo "[$(date '+%F %T')] $*" | tee -a "$LOG"; }
pad=$(head -c 100000 /dev/zero | tr '\0' x)
for i in $(seq 1 260); do log "$i $pad" > /dev/null; done
'''
        # the app's own log() is `echo ... | tee -a "$LOG"` (relay-files.sh); every line starts with a time stamp, then the number
        subprocess.run([BASH, "-c", script], cwd=self.dir, check=True, timeout=300)
        self.assertGreater(self.log.stat().st_size, 25_000_000)
        result = self.rotate()
        self.assertTrue(result["rotated"])
        self.assertLessEqual(len(self.files()), 3, self.files())
        self.assertLess(self.log.stat().st_size, 1000)
        self.assertEqual(result["files"], ["relay.log", "relay.log.1.gz"])
        packed = gzip.open(self.dir / "relay.log.1.gz", "rt", encoding="utf-8").read().splitlines()
        self.assertEqual(len(packed), 260)
        self.assertTrue(packed[0].endswith("x") and "] 1 xxxx" in packed[0] and "] 260 xxxx" in packed[-1])
        # the next lines go on in the same file, and a second rotation moves the first copy back
        with open(self.log, "ab") as stream:
            stream.write(b"after the restart\n")
        self.rotate("--force")
        self.assertEqual(self.files(), ["relay.log", "relay.log.1.gz", "relay.log.2.gz"])
        self.assertEqual(len(gzip.open(self.dir / "relay.log.2.gz", "rt", encoding="utf-8").read().splitlines()), 260)
        self.assertEqual(gzip.open(self.dir / "relay.log.1.gz", "rt", encoding="utf-8").read(), "after the restart\n")
        with open(self.log, "ab") as stream:
            stream.write(b"newer\n")
        self.rotate("--force")
        self.assertEqual(self.files(), ["relay.log", "relay.log.1.gz", "relay.log.2.gz"])          # the oldest copy is deleted, never more than three files
        self.assertEqual(gzip.open(self.dir / "relay.log.2.gz", "rt", encoding="utf-8").read(), "after the restart\n")

    def test_a_small_log_is_left_alone_unless_forced(self):
        self.log.write_text("1 a\n2 b\n")
        self.assertFalse(self.rotate()["rotated"])
        self.assertEqual(self.files(), ["relay.log"])
        self.assertTrue(self.rotate("--force")["rotated"])
        self.assertEqual(self.log.read_text(), "")
        self.assertEqual(numbers(self.dir / "relay.log.1.gz"), [1, 2])
        self.assertFalse(self.rotate("--force")["rotated"])             # an empty log is not rotated into an empty copy
        self.assertEqual(self.files(), ["relay.log", "relay.log.1.gz"])

    def test_rotating_while_a_writer_holds_the_log_open_keeps_it_working_and_loses_next_to_nothing(self):
        if not BASH or not Path(BASH).exists():
            self.skipTest("bash is required")
        self.log.write_text("")
        writer = subprocess.Popen([BASH, "-c", 'exec 3>>relay.log; for i in $(seq 1 4000); do echo "$i some words in the line" >&3; if [ $((i % 400)) = 0 ]; then sleep 0.05; fi; done'],
                                  cwd=self.dir)
        rotations = 0
        try:
            while writer.poll() is None:
                time.sleep(0.03)
                if self.log.stat().st_size > 1000:
                    self.assertTrue(self.rotate("--force", "--keep", "200")["rotated"])
                    rotations += 1
        finally:
            writer.wait(timeout=60)
        self.rotate("--force", "--keep", "200")
        found = []
        for index in range(200, 0, -1):
            copy = self.dir / ("relay.log.%d.gz" % index)
            if copy.exists():
                found += numbers(copy)
        found += numbers(self.log)
        self.assertGreater(rotations, 1)
        self.assertEqual(found, sorted(set(found)))                          # in order, nothing twice
        self.assertEqual(found[-1], 4000)                                    # the writer went on to its last line after every rotation
        lost = 4000 - len(found)
        self.assertLessEqual(lost, 2 * rotations, "%d lines lost in %d rotations" % (lost, rotations))      # only a line appended in the instant of the emptying can go

    def test_the_storage_tab_reports_sizes_and_rotates_on_request(self):
        folder = self.dir / "project"
        folder.mkdir()
        self.assertFalse(storageinfo.rotate_log(folder)["ok"])
        (folder / "relay.log").write_bytes(b"1 line\n" * 1000)
        info = storageinfo.log_info(folder)
        self.assertEqual(info["files"], [{"name": "relay.log", "bytes": 7000}])
        done = storageinfo.rotate_log(folder)
        self.assertTrue(done["ok"] and done["rotated"])
        self.assertEqual(storageinfo.log_info(folder)["logBytes"], 0)
        self.assertEqual([f["name"] for f in storageinfo.log_info(folder)["files"]], ["relay.log", "relay.log.1.gz"])
        self.assertIn("relay-logs.py", appapi.RELAY_FILES)
        self.assertTrue((ROOT / "template" / "relay-logs.py").is_file())
        page = (ROOT / "dashboard" / "storage.js").read_text(encoding="utf-8")
        self.assertIn("/api/storage/rotate-log", page)
        self.assertIn("rotate_log", (ROOT / "template" / "relay-files.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
