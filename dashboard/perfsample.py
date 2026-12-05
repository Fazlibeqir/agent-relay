"""How much do CPU, memory, disk and the graphics card get used while Relay works, and by whom? A small sampler (standard library only) writes one line per sample, and a
report says where the machine ran short, with the programs that were using the memory at the worst moment, so changes are made from numbers.

  python perfsample.py now                         one snapshot, printed
  python perfsample.py run <file.jsonl> [--seconds N] [--interval S]    sample until stopped (Ctrl+C) or N seconds, appending to the file
  python perfsample.py report <file.jsonl> [--json]                     summarise a recording

Read-only: it only reads system counters and the process list. Nothing is stopped, changed or sent anywhere."""
import csv
import io
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict

IS_WIN = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# programs the relay itself starts or depends on; everything else is "other programs"
RELAY_TOOLS = ("python", "godot", "git", "bash", "sh", "ffmpeg", "claude", "codex", "opencode", "copilot", "gh", "node", "agent-browser", "cmd", "conhost")
LOW_RAM_MB = 1500           # less than this available counts as short of memory
BUSY_CPU = 90               # percent
SUSTAINED = 4               # this many samples in a row


def _run(cmd, timeout=20):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW if IS_WIN else 0)
        return out.stdout if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


# ------------------------------------------------------------------ parsing (pure, tested)
def parse_tasklist(text):
    """tasklist /fo csv /nh -> {process name: [count, working set MB]}."""
    out = defaultdict(lambda: [0, 0.0])
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 5:
            continue
        digits = re.sub(r"\D", "", row[4])
        if not digits:
            continue
        name = re.sub(r"\.exe$", "", row[0], flags=re.I).lower()
        out[name][0] += 1
        out[name][1] += int(digits) / 1024.0
    return dict(out)


def parse_ps(text):
    """ps -eo comm=,rss= -> {name: [count, MB]}."""
    out = defaultdict(lambda: [0, 0.0])
    for line in text.splitlines():
        parts = line.rsplit(None, 1)
        if len(parts) == 2 and parts[1].isdigit():
            name = os.path.basename(parts[0].strip()).lower()
            out[name][0] += 1
            out[name][1] += int(parts[1]) / 1024.0
    return dict(out)


def parse_meminfo(text):
    """/proc/meminfo -> (total MB, available MB, commit used MB, commit limit MB)."""
    kb = {m[1]: int(m[2]) for m in re.finditer(r"^(\w+):\s+(\d+)", text, re.M)}
    total, avail = kb.get("MemTotal", 0) / 1024.0, kb.get("MemAvailable", 0) / 1024.0
    return total, avail, kb.get("Committed_AS", 0) / 1024.0, kb.get("CommitLimit", 0) / 1024.0


def parse_nvidia(text):
    """nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total,name --format=csv,noheader,nounits -> dict or None."""
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 4 and all(re.fullmatch(r"\d+(\.\d+)?", p) for p in parts[:3]):
            return {"util": float(parts[0]), "memUsedMB": float(parts[1]), "memTotalMB": float(parts[2]), "name": parts[3]}
    return None


def parse_typeperf(text):
    """typeperf -sc 1 output for (bytes/sec, % disk time) -> (MB/s, busy %) or (None, None)."""
    for line in reversed(text.splitlines()):
        fields = [f.strip().strip('"') for f in line.split('","')]
        if len(fields) >= 3 and re.fullmatch(r"\d+(\.\d+)?", fields[1]) and re.fullmatch(r"\d+(\.\d+)?", fields[2].strip('"')):
            return float(fields[1]) / 1048576.0, min(100.0, float(fields[2].strip('"')))
    return None, None


def cpu_percent(before, after):
    """Two (busy, total) readings -> percent busy between them."""
    busy, total = after[0] - before[0], after[1] - before[1]
    return round(100.0 * busy / total, 1) if total > 0 else 0.0


# ------------------------------------------------------------------ reading the machine
def _win_memory():
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                    ("pageTotal", ctypes.c_ulonglong), ("pageAvail", ctypes.c_ulonglong), ("vTotal", ctypes.c_ulonglong), ("vAvail", ctypes.c_ulonglong),
                    ("ext", ctypes.c_ulonglong)]
    status = Status()
    status.length = ctypes.sizeof(Status)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    mb = 1048576.0
    return status.total / mb, status.avail / mb, (status.pageTotal - status.pageAvail) / mb, status.pageTotal / mb


def _win_cpu_times():
    import ctypes
    from ctypes import wintypes
    idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    value = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime       # noqa: E731
    total = value(kernel) + value(user)
    return total - value(idle), total


def _nix_cpu_times():
    try:
        fields = [int(x) for x in open("/proc/stat").readline().split()[1:8]]
    except (OSError, ValueError):
        return 0, 0
    idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
    return sum(fields) - idle, sum(fields)


def cpu_times():
    return _win_cpu_times() if IS_WIN else _nix_cpu_times()


def memory():
    if IS_WIN:
        return _win_memory()
    try:
        return parse_meminfo(open("/proc/meminfo").read())
    except OSError:
        return 0.0, 0.0, 0.0, 0.0


def processes():
    return parse_tasklist(_run(["tasklist", "/fo", "csv", "/nh"])) if IS_WIN else parse_ps(_run(["ps", "-eo", "comm=,rss="]))


def gpu():
    return parse_nvidia(_run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,name", "--format=csv,noheader,nounits"], 10))


def disk():
    if IS_WIN:
        return parse_typeperf(_run(["typeperf", r"\PhysicalDisk(_Total)\Disk Bytes/sec", r"\PhysicalDisk(_Total)\% Disk Time", "-sc", "1"], 15))
    return None, None


def sample(previous_cpu=None):
    """One reading. previous_cpu is the cpu_times() from the last call (None for the first, which then reports 0 %)."""
    now_cpu = cpu_times()
    total, avail, used, limit = memory()
    procs = processes()
    top = sorted(([n, round(v[1]), v[0]] for n, v in procs.items()), key=lambda r: -r[1])[:10]
    mbs, busy = disk()
    return {"t": round(time.time(), 1), "cpu": cpu_percent(previous_cpu, now_cpu) if previous_cpu else 0.0, "ramTotalMB": round(total), "ramAvailMB": round(avail),
            "commitUsedMB": round(used), "commitLimitMB": round(limit), "diskMBs": None if mbs is None else round(mbs, 1), "diskBusy": None if busy is None else round(busy),
            "gpu": gpu(), "top": top}, now_cpu


def run(path, seconds=None, interval=5.0):
    previous, end = cpu_times(), (time.time() + seconds) if seconds else None
    time.sleep(1)
    with open(path, "a", encoding="utf-8") as handle:
        while True:
            row, previous = sample(previous)
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            if end and time.time() >= end:
                return
            time.sleep(interval)


# ------------------------------------------------------------------ the report
def load(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and "ramAvailMB" in row:
                    rows.append(row)
    except OSError:
        pass
    return rows


def is_relay_tool(name):
    return any(name == t or name.startswith(t) for t in RELAY_TOOLS)


def longest_run(flags):
    best = cur = 0
    for f in flags:
        cur = cur + 1 if f else 0
        best = max(best, cur)
    return best


def report(rows):
    if not rows:
        return {"ok": False, "error": "No samples."}
    n = len(rows)
    cpu = [r["cpu"] for r in rows]
    avail = [r["ramAvailMB"] for r in rows]
    worst = min(rows, key=lambda r: r["ramAvailMB"])
    top = worst.get("top", [])
    relay_mb = sum(mb for name, mb, _ in top if is_relay_tool(name))
    other_mb = sum(mb for name, mb, _ in top if not is_relay_tool(name))
    disks = [r["diskMBs"] for r in rows if r.get("diskMBs") is not None]
    busy = [r["diskBusy"] for r in rows if r.get("diskBusy") is not None]
    gpus = [r["gpu"] for r in rows if r.get("gpu")]
    commit = max((r["commitUsedMB"] / r["commitLimitMB"] for r in rows if r.get("commitLimitMB")), default=0)
    out = {"ok": True, "samples": n, "seconds": round(rows[-1]["t"] - rows[0]["t"]), "cpu": {"avg": round(sum(cpu) / n, 1), "peak": max(cpu), "sustained": longest_run([c >= BUSY_CPU for c in cpu])},
           "ram": {"totalMB": rows[0]["ramTotalMB"], "minAvailMB": min(avail), "avgAvailMB": round(sum(avail) / n), "lowShare": round(100.0 * sum(a < LOW_RAM_MB for a in avail) / n),
                   "peakCommitShare": round(100 * commit)},
           "worstMoment": {"t": worst["t"], "availMB": worst["ramAvailMB"], "top": top, "relayToolsMB": relay_mb, "otherMB": other_mb},
           "disk": {"peakMBs": max(disks) if disks else None, "avgMBs": round(sum(disks) / len(disks), 1) if disks else None, "peakBusy": max(busy) if busy else None},
           "gpu": {"name": gpus[0]["name"], "avgUtil": round(sum(g["util"] for g in gpus) / len(gpus)), "peakUtil": max(g["util"] for g in gpus),
                   "peakMemMB": max(g["memUsedMB"] for g in gpus), "memTotalMB": gpus[0]["memTotalMB"]} if gpus else None}
    out["findings"] = findings(out)
    return out


def findings(r):
    out, ram, worst = [], r["ram"], r["worstMoment"]
    if ram["lowShare"]:
        total = worst["relayToolsMB"] + worst["otherMB"] or 1
        who = ", ".join("%s %d MB" % (name, mb) for name, mb, _ in worst["top"][:4])
        if worst["otherMB"] > worst["relayToolsMB"]:
            out.append("Memory was short in %d%% of the samples (down to %d MB available). At the worst moment %d%% of the biggest users were programs outside the relay: %s. "
                       "Closing or limiting those is the biggest gain; running fewer builder lanes at once only helps a little."
                       % (ram["lowShare"], ram["minAvailMB"], round(100 * worst["otherMB"] / total), who))
        else:
            out.append("Memory was short in %d%% of the samples (down to %d MB available), mostly the relay's own tools: %s. Run fewer Godot runs or builder lanes at once."
                       % (ram["lowShare"], ram["minAvailMB"], who))
    if ram["peakCommitShare"] >= 90:
        out.append("The page file was nearly full (%d%% of the memory limit committed): programs may fail to start." % ram["peakCommitShare"])
    if r["cpu"]["sustained"] >= SUSTAINED:
        out.append("The processor stayed above %d%% for %d samples in a row (peak %s%%): work that is CPU-bound was waiting for it." % (BUSY_CPU, r["cpu"]["sustained"], r["cpu"]["peak"]))
    elif r["cpu"]["avg"] < 40:
        out.append("The processor averaged only %s%%: it was not the limit. The time went on waiting for AI calls, the network or the disk." % r["cpu"]["avg"])
    if r["disk"]["peakBusy"] is not None and r["disk"]["peakBusy"] >= 90:
        out.append("The disk was busy up to %d%% (peak %s MB/s). Keep project folders and caches on the fast drive, and consider excluding them from the virus scanner." % (r["disk"]["peakBusy"], r["disk"]["peakMBs"]))
    if r["gpu"] and r["gpu"]["peakUtil"] < 15:
        out.append("The graphics card (%s) was idle (peak %d%%). It only helps for speech recognition and video encoding." % (r["gpu"]["name"], r["gpu"]["peakUtil"]))
    return out or ["Nothing ran short in this recording."]


def markdown(r):
    if not r.get("ok"):
        return r.get("error", "No data.")
    c, m, d, g, w = r["cpu"], r["ram"], r["disk"], r["gpu"], r["worstMoment"]
    lines = ["# Performance recording", "", "%d samples over %d s." % (r["samples"], r["seconds"]), "",
             "- Processor: average %s%%, peak %s%%, longest stretch at or above %d%%: %d samples" % (c["avg"], c["peak"], BUSY_CPU, c["sustained"]),
             "- Memory: %d MB total, lowest available %d MB, average available %d MB, short (under %d MB) in %d%% of samples, page file up to %d%% committed"
             % (m["totalMB"], m["minAvailMB"], m["avgAvailMB"], LOW_RAM_MB, m["lowShare"], m["peakCommitShare"]),
             "- Disk: peak %s MB/s, average %s MB/s, busiest %s%%" % (d["peakMBs"], d["avgMBs"], d["peakBusy"]),
             "- Graphics card: " + ("%s, average %d%%, peak %d%%, memory up to %d of %d MB" % (g["name"], g["avgUtil"], g["peakUtil"], g["peakMemMB"], g["memTotalMB"]) if g else "not found"),
             "", "## Biggest memory users at the worst moment (%d MB available)" % w["availMB"], ""]
    lines += ["- %s: %d MB%s%s" % (n, mb, " (%d processes)" % k if k > 1 else "", "  [relay tool]" if is_relay_tool(n) else "") for n, mb, k in w["top"][:8]]
    return "\n".join(lines + ["", "## What this says", ""] + ["- " + f for f in r["findings"]] + [""])


def main(argv):
    if not argv:
        sys.exit(__doc__)
    cmd, rest = argv[0], argv[1:]
    flag = lambda name, default: float(rest[rest.index(name) + 1]) if name in rest else default      # noqa: E731
    files = [a for a in rest if not a.startswith("--") and not re.fullmatch(r"\d+(\.\d+)?", a)]
    if cmd == "now":
        row, _ = sample(None)
        print(json.dumps(row, indent=1))
    elif cmd == "run" and files:
        try:
            run(files[0], flag("--seconds", None), flag("--interval", 5.0))
        except KeyboardInterrupt:
            pass
    elif cmd == "report" and files:
        data = report(load(files[0]))
        print(json.dumps(data, indent=1) if "--json" in rest else markdown(data))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
