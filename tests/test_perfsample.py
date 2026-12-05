"""Performance sampler: the readers parse what the system prints, and the report says where the machine ran short and who was using the memory."""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import perfsample as ps  # noqa: E402


def row(t, cpu=10, avail=4000, top=None, disk=1.0, busy=5, gpu=None, commit=10000):
    return {"t": t, "cpu": cpu, "ramTotalMB": 16000, "ramAvailMB": avail, "commitUsedMB": commit, "commitLimitMB": 32000, "diskMBs": disk, "diskBusy": busy, "gpu": gpu,
            "top": top or [["chrome", 6000, 90], ["python", 200, 3]]}


class Parsing(unittest.TestCase):
    def test_tasklist_groups_by_program_and_adds_memory(self):
        text = '"chrome.exe","100","Console","1","340,000 K"\n"Chrome.exe","101","Console","1","10,240 K"\n"python.exe","7","Console","1","44,000 K"\n"bad line"\n'
        out = ps.parse_tasklist(text)
        self.assertEqual(out["chrome"][0], 2)
        self.assertAlmostEqual(out["chrome"][1], (340000 + 10240) / 1024, places=1)
        self.assertEqual(out["python"][0], 1)

    def test_ps_output(self):
        out = ps.parse_ps("python3 51200\n/usr/bin/godot 204800\nnonsense\n")
        self.assertEqual(round(out["python3"][1]), 50)
        self.assertEqual(round(out["godot"][1]), 200)

    def test_meminfo(self):
        total, avail, used, limit = ps.parse_meminfo("MemTotal: 16384000 kB\nMemAvailable: 8192000 kB\nCommitted_AS: 4096000 kB\nCommitLimit: 20480000 kB\n")
        self.assertEqual((round(total), round(avail), round(used), round(limit)), (16000, 8000, 4000, 20000))

    def test_nvidia(self):
        self.assertEqual(ps.parse_nvidia("37, 1054, 12288, NVIDIA GeForce RTX 3060\n"), {"util": 37.0, "memUsedMB": 1054.0, "memTotalMB": 12288.0, "name": "NVIDIA GeForce RTX 3060"})
        self.assertIsNone(ps.parse_nvidia("No devices were found"))

    def test_typeperf(self):
        text = '"(PDH-CSV 4.0)","\\\\PC\\PhysicalDisk(_Total)\\Disk Bytes/sec","\\\\PC\\PhysicalDisk(_Total)\\% Disk Time"\n"12/05/2026 18:00:00.123","10485760.000000","42.5"\n\nThe command completed successfully.\n'
        self.assertEqual(ps.parse_typeperf(text), (10.0, 42.5))
        self.assertEqual(ps.parse_typeperf("nothing"), (None, None))

    def test_cpu_percent(self):
        self.assertEqual(ps.cpu_percent((100, 1000), (150, 1100)), 50.0)
        self.assertEqual(ps.cpu_percent((100, 1000), (100, 1000)), 0.0)


class Report(unittest.TestCase):
    def test_no_samples(self):
        self.assertFalse(ps.report([])["ok"])

    def test_short_memory_is_blamed_on_the_biggest_users_outside_the_relay(self):
        rows = [row(0, avail=3000), row(5, avail=900), row(10, avail=1200)]
        r = ps.report(rows)
        self.assertEqual(r["ram"]["minAvailMB"], 900)
        self.assertEqual(r["ram"]["lowShare"], 67)
        text = " ".join(r["findings"])
        self.assertIn("outside the relay", text)
        self.assertIn("chrome 6000 MB", text)

    def test_short_memory_mostly_the_relays_own_tools(self):
        r = ps.report([row(0, avail=800, top=[["godot", 3000, 4], ["chrome", 500, 5]])])
        self.assertIn("relay's own tools", " ".join(r["findings"]))

    def test_sustained_cpu_and_low_cpu(self):
        busy = ps.report([row(i, cpu=95) for i in range(ps.SUSTAINED)])
        self.assertIn("stayed above", " ".join(busy["findings"]))
        idle = ps.report([row(i, cpu=5) for i in range(5)])
        self.assertIn("not the limit", " ".join(idle["findings"]))

    def test_busy_disk_and_idle_gpu(self):
        gpu = {"util": 2.0, "memUsedMB": 900.0, "memTotalMB": 12288.0, "name": "RTX"}
        r = ps.report([row(i, busy=97, disk=80.0, gpu=gpu) for i in range(ps.DISK_SUSTAINED)])
        text = " ".join(r["findings"])
        self.assertIn("disk stayed", text)
        self.assertIn("idle", text)
        burst = ps.report([row(0, busy=100, disk=600.0), row(1, busy=5), row(2, busy=100)])          # short bursts are normal
        self.assertNotIn("disk stayed", " ".join(burst["findings"]))

    def test_a_calm_recording_says_so_and_renders(self):
        r = ps.report([row(0, cpu=60), row(5, cpu=70)])
        self.assertEqual(r["findings"], ["Nothing ran short in this recording."])
        self.assertIn("## What this says", ps.markdown(r))

    def test_load_skips_damaged_lines(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "p.jsonl"
            path.write_text(json.dumps(row(0)) + "\nnot json\n" + json.dumps({"other": 1}) + "\n", encoding="utf-8")
            self.assertEqual(len(ps.load(path)), 1)
        self.assertEqual(ps.load("missing.jsonl"), [])


class Groups(unittest.TestCase):
    def test_programs_belong_to_the_right_group(self):
        self.assertEqual(ps.group_of("python")[0], "relay")
        self.assertEqual(ps.group_of("godot.windows.editor.x86_64")[0], "relay")
        self.assertEqual(ps.group_of("Chrome")[0], "browser")
        self.assertEqual(ps.group_of("msedgewebview2")[0], "browser")
        self.assertEqual(ps.group_of("claude")[0], "ai")
        self.assertEqual(ps.group_of("steamwebhelper")[0], "launchers")
        self.assertEqual(ps.group_of("svchost")[0], "windows")
        self.assertEqual(ps.group_of("somethingelse")[0], "other")

    def test_groups_are_totalled_and_sorted_biggest_first(self):
        out = ps.groups([["python", 100, 2], ["chrome", 6000, 90], ["chrome helper", 10, 1], ["claude", 1800, 9], ["python3", 50, 1]])
        self.assertEqual([g["key"] for g in out], ["browser", "ai", "relay"])
        browser = out[0]
        self.assertEqual((browser["mb"], browser["count"]), (6010, 91))
        self.assertEqual(browser["programs"][0]["name"], "chrome")
        self.assertEqual(out[2]["mb"], 150)

    def test_the_relays_own_share_does_not_count_the_ai_apps(self):
        rows = [row(0, avail=800, top=[["claude", 3000, 9], ["python", 200, 2]])]
        self.assertIn("outside the relay", " ".join(ps.report(rows)["findings"]))


class BiggestShare(unittest.TestCase):
    def test_a_big_browser_share_is_named_with_a_tip(self):
        note = ps.biggest_group_note(ps.groups([["chrome", 6600, 90], ["python", 100, 1]]), 16000)
        self.assertEqual(len(note), 1)
        self.assertIn("Browsers use 6.4 GB, 41% of the memory", note[0])
        self.assertIn("memory saver", note[0])

    def test_small_shares_and_the_relay_or_windows_are_not_blamed(self):
        self.assertEqual(ps.biggest_group_note(ps.groups([["chrome", 1000, 5]]), 16000), [])
        self.assertEqual(ps.biggest_group_note(ps.groups([["godot", 9000, 3]]), 16000), [])
        self.assertEqual(ps.biggest_group_note(ps.groups([["svchost", 9000, 3]]), 16000), [])
        self.assertEqual(ps.biggest_group_note([], 16000), [])


class LiveSampler(unittest.TestCase):
    def fake(self):
        calls = []

        def sampler(previous, full):
            calls.append(full)
            n = len(calls)
            r = row(float(n), cpu=n)
            if full:
                r["all"] = [["chrome", 5000, 9], ["python", 100, 1]]
            return r, (n, n)
        return sampler, calls

    def test_first_look_warms_up_then_snapshots_have_history_and_groups(self):
        import time
        sampler, calls = self.fake()
        live = ps.Live(sampler)
        live.EVERY, live.LINGER = 0.05, 5
        self.assertTrue(live.snapshot()["warming"])
        time.sleep(0.4)
        snap = live.snapshot()
        self.assertFalse(snap["warming"])
        self.assertGreaterEqual(len(snap["history"]), 2)
        self.assertEqual(snap["groups"][0]["key"], "browser")
        self.assertNotIn("all", snap["latest"])
        self.assertTrue(all("all" not in r for r in list(live.rows)[:-1]))        # only the newest row keeps the full list
        self.assertEqual(snap["history"][-1]["ramUsedMB"], 16000 - 4000)

    def test_it_stops_sampling_soon_after_nobody_looks(self):
        import time
        sampler, calls = self.fake()
        live = ps.Live(sampler)
        live.EVERY, live.LINGER = 0.05, 0.2
        live.snapshot()
        time.sleep(0.8)
        count = len(calls)
        time.sleep(0.4)
        self.assertEqual(len(calls), count)
        self.assertIsNone(live.thread)
        live.snapshot()                                                           # looking again starts it again
        time.sleep(0.3)
        self.assertGreater(len(calls), count)

    def test_a_failing_reading_does_not_stop_the_sampler(self):
        import time
        n = []

        def sampler(previous, full):
            n.append(1)
            if len(n) == 1:
                raise OSError("no counters")
            return row(1.0), (1, 1)
        live = ps.Live(sampler)
        live.EVERY, live.LINGER = 0.05, 5
        live.snapshot()
        time.sleep(0.4)
        self.assertFalse(live.snapshot()["warming"])


if __name__ == "__main__":
    unittest.main()
