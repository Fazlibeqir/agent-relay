#!/usr/bin/env python3
"""Memory and priority guards for the relay (#85). Standard library only: it runs inside the project, next to the other relay-*.py scripts.

    python relay-memory.py lanes <wanted> [--root .]      prints  "<allowed>|<one sentence for the log>"
    python relay-memory.py status [--root .]              prints the memory reading and the settings as JSON
    python relay-memory.py priority [root]                prints 1 when the relay should run below normal priority, else 0
    python relay-memory.py watch <file> <lanes>           samples free memory every few seconds while lanes run, until <file>.stop appears
    python relay-memory.py learn <file> [--root .]        turns that recording into the measured memory one lane needs (.relay/lane-memory.json)
    python relay-memory.py godot-run [--root .] -- cmd... runs a command that starts Godot: one at a time in this project, after memory is free, ended after godotTimeoutMinutes

How many lanes may start: (free memory - the floor kept for the person's own programs) / the memory one lane needs, at most as many as were wanted.
Free memory is the smaller of the free RAM and the free commit charge (RAM plus page file not yet promised), so a nearly full page file also stops new lanes.
Settings (relay.settings.json): memoryFloorMB (default 3072; 0 turns the guard off), laneMemoryMB (a number, or "auto" = what the last lane runs measured, else 1500),
godotTimeoutMinutes (default 60 for the relay's own test run; 0 = no limit) and lowPriority (default true: the relay and what it starts run below normal priority).
When memory cannot be read the guard lets everything start: it only ever holds back, it never invents a shortage.
Tests set RELAY_MEMORY_FAKE="<freeMB>[,<totalMB>]".
"""
import json
import os
import pathlib
import subprocess
import sys
import time

DEFAULT_FLOOR_MB = 3072
DEFAULT_LANE_MB = 1500
DEFAULT_GODOT_MINUTES = 60
MIN_LANE_MB, MAX_LANE_MB = 300, 8000


def _windows():
    import ctypes
    from ctypes import wintypes

    class Status(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD), ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    st = Status()
    st.dwLength = ctypes.sizeof(st)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return None
    mb = 1024 * 1024
    return {"totalMB": st.ullTotalPhys // mb, "freeMB": st.ullAvailPhys // mb, "commitFreeMB": st.ullAvailPageFile // mb}


def _linux():
    info = {}
    with open("/proc/meminfo", encoding="utf-8") as handle:
        for line in handle:
            if ":" in line:
                key, value = line.split(":", 1)
                parts = value.split()
                if parts and parts[0].isdigit():
                    info[key] = int(parts[0])           # kB
    out = {"totalMB": info["MemTotal"] // 1024, "freeMB": info["MemAvailable"] // 1024}
    if "CommitLimit" in info and "Committed_AS" in info:
        out["commitFreeMB"] = max(0, info["CommitLimit"] - info["Committed_AS"]) // 1024
    return out


def read():
    """{"totalMB", "freeMB", "commitFreeMB"?} or None when this computer's memory cannot be read."""
    fake = os.environ.get("RELAY_MEMORY_FAKE")
    if fake:
        try:
            free, _, total = fake.partition(",")
            return {"totalMB": int(total or 16384), "freeMB": int(free)}
        except ValueError:
            return None
    try:
        return _windows() if os.name == "nt" else _linux()
    except (OSError, KeyError, ValueError, AttributeError):
        return None


def usable_mb(memory):
    """The memory that can really be handed out now: the smaller of free RAM and free commit charge."""
    if not memory:
        return None
    return min(memory["freeMB"], memory.get("commitFreeMB", memory["freeMB"]))


def learned_lane_mb(root="."):
    """The memory one lane needed in the lane runs measured so far (learn()), or None."""
    try:
        value = json.loads((pathlib.Path(root) / ".relay" / "lane-memory.json").read_text(encoding="utf-8-sig")).get("laneMB")
    except (OSError, ValueError, AttributeError):
        return None
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 1 else None


def settings(root="."):
    try:
        raw = json.loads((pathlib.Path(root) / "relay.settings.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}

    def number(key, default, whole=True):
        value = raw.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            return int(value) if whole else float(value)
        return default
    lane = raw.get("laneMemoryMB")
    if isinstance(lane, (int, float)) and not isinstance(lane, bool) and lane >= 1:
        lane_mb, source = int(lane), "setting"
    elif learned_lane_mb(root):
        lane_mb, source = learned_lane_mb(root), "measured"
    else:
        lane_mb, source = DEFAULT_LANE_MB, "default"
    return {"floorMB": number("memoryFloorMB", DEFAULT_FLOOR_MB), "laneMB": lane_mb, "laneSource": source,
            "godotMinutes": number("godotTimeoutMinutes", DEFAULT_GODOT_MINUTES, whole=False), "lowPriority": raw.get("lowPriority") is not False}


def lanes_allowed(wanted, free_mb, floor_mb=DEFAULT_FLOOR_MB, lane_mb=DEFAULT_LANE_MB):
    """How many of `wanted` lanes may start. Unknown memory (None) or a floor of 0 never holds anything back."""
    wanted = max(0, int(wanted))
    if free_mb is None or floor_mb == 0:
        return wanted
    return max(0, min(wanted, int((free_mb - floor_mb) // max(1, lane_mb))))


def decide(wanted, root="."):
    """(allowed, sentence): the sentence is empty when nothing is held back."""
    memory, conf = read(), settings(root)
    free = usable_mb(memory)
    allowed = lanes_allowed(wanted, free, conf["floorMB"], conf["laneMB"])
    if allowed >= wanted:
        return allowed, ""
    gb = lambda mb: "%.1f GB" % (mb / 1024)                                                          # noqa: E731
    why = "memory is tight (%s free, %s kept for your own programs, about %s per lane)" % (gb(free), gb(conf["floorMB"]), gb(conf["laneMB"]))
    if allowed == 0:
        return 0, "waiting for memory: " + why + "; no lane starts"
    return allowed, "waiting for memory: " + why + "; %d of %d lane%s start, the rest wait" % (allowed, wanted, "s" if wanted != 1 else "")


def watch(out, lanes, interval=3.0, limit=6 * 3600, clock=time.time, nap=time.sleep):
    """Records the lowest free memory seen while `lanes` lanes run, in <out> (JSON), until <out>.stop exists. Returns the recording."""
    out = pathlib.Path(out)
    stop = pathlib.Path(str(out) + ".stop")
    start = usable_mb(read())
    record = {"lanes": max(1, int(lanes)), "startMB": start, "lowMB": start}
    began = clock()
    while not stop.exists() and clock() - began < limit:
        now = usable_mb(read())
        if now is not None and (record["lowMB"] is None or now < record["lowMB"]):
            record["lowMB"] = now
        out.write_text(json.dumps(record), encoding="utf-8")
        nap(interval)
    out.write_text(json.dumps(record), encoding="utf-8")
    return record


def learn(out, root="."):
    """The memory one lane needs = the drop in free memory while the lanes ran / their number, kept between 300 and 8000 MB and never forgotten faster than 30 % per run
    (other programs also move free memory, so this errs on the high side). Returns the new value, or None when nothing was measured."""
    out = pathlib.Path(out)
    try:
        record = json.loads(out.read_text(encoding="utf-8"))
        drop = record["startMB"] - record["lowMB"]
        per_lane = drop / max(1, record["lanes"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    for leftover in (out, pathlib.Path(str(out) + ".stop")):
        try:
            leftover.unlink()
        except OSError:
            pass
    if per_lane <= 0:
        return None
    old = learned_lane_mb(root)
    value = int(min(MAX_LANE_MB, max(MIN_LANE_MB, per_lane if old is None else max(per_lane, old * 0.7))))
    target = pathlib.Path(root) / ".relay"
    target.mkdir(exist_ok=True)
    (target / "lane-memory.json").write_text(json.dumps({"laneMB": value, "updated": int(time.time())}), encoding="utf-8")
    return value


def _alive(pid):
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))       # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259                                                   # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _kill_tree(proc):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            proc.kill()


def _take_lock(folder, stale_after, wait, nap=time.sleep, clock=time.time):
    """One Godot run at a time in this project: a folder as the lock, with the owner's PID and start. A lock whose owner is gone, or older than its own time limit, is broken."""
    lock = folder / "godot.lock"
    waited = clock()
    while True:
        try:
            lock.mkdir(parents=True)
            (lock / "owner.json").write_text(json.dumps({"pid": os.getpid(), "started": clock()}), encoding="utf-8")
            return lock
        except FileExistsError:
            try:
                owner = json.loads((lock / "owner.json").read_text(encoding="utf-8"))
                stale = not _alive(owner["pid"]) or clock() - owner["started"] > stale_after
            except (OSError, ValueError, KeyError):
                stale = clock() - lock.stat().st_mtime > 60 if lock.exists() else True
            if stale:
                for child in lock.glob("*"):
                    child.unlink(missing_ok=True)
                lock.rmdir() if lock.exists() else None
                continue
            if clock() - waited > wait:
                return None
            nap(2)


def godot_run(root, command, say=print, nap=time.sleep, clock=time.time):
    """Runs `command` (a list) the way a Godot run must be: alone in this project, only while free memory is above the floor (it waits up to 10 minutes for that, then
    runs anyway and says so: a held-back test run must not stop the relay), and ended after godotTimeoutMinutes. Returns the exit code (124 on the time limit, like timeout)."""
    conf = settings(root)
    limit = conf["godotMinutes"] * 60
    folder = pathlib.Path(root) / ".relay"
    lock = _take_lock(folder, (limit or 6 * 3600) + 120, wait=900, nap=nap, clock=clock)
    if lock is None:
        say("another Godot run in this project did not end within 15 minutes; this one starts anyway")
    try:
        waited, floor = clock(), conf["floorMB"]
        while floor and usable_mb(read()) is not None and usable_mb(read()) < floor:
            if clock() - waited > 600:
                say("waiting for memory: still tight after 10 minutes (%d MB free, %d MB kept); the Godot run starts anyway" % (usable_mb(read()), floor))
                break
            say("waiting for memory: %d MB free, %d MB kept for your own programs" % (usable_mb(read()), floor))
            nap(30)
        kwargs = {"start_new_session": True} if os.name != "nt" else {}
        proc = subprocess.Popen(command, **kwargs)
        try:
            return proc.wait(timeout=limit or None)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.wait()
            say("[stopped: a Godot run may take at most %s minutes (godotTimeoutMinutes)]" % ("%g" % conf["godotMinutes"]))
            return 124
    finally:
        if lock is not None:
            for child in lock.glob("*"):
                child.unlink(missing_ok=True)
            try:
                lock.rmdir()
            except OSError:
                pass


def main(argv):
    if "--" in argv:                                            # godot-run [--root .] -- command...
        head, command = argv[:argv.index("--")], argv[argv.index("--") + 1:]
        root = head[head.index("--root") + 1] if "--root" in head else "."
        if head and head[0] == "godot-run" and command:
            return godot_run(root, command)
    root = argv[argv.index("--root") + 1] if "--root" in argv else "."
    args = [a for i, a in enumerate(argv) if a != "--root" and (i == 0 or argv[i - 1] != "--root")]
    if args and args[0] == "lanes" and len(args) > 1 and args[1].isdigit():
        allowed, sentence = decide(int(args[1]), root)
        print("%d|%s" % (allowed, sentence))
        return 0
    if args and args[0] == "status":
        print(json.dumps({"memory": read(), "settings": settings(root)}))
        return 0
    if args and args[0] == "priority":
        print(1 if settings(args[1] if len(args) > 1 else root)["lowPriority"] else 0)
        return 0
    if args and args[0] == "watch" and len(args) > 2 and args[2].isdigit():
        watch(args[1], int(args[2]))
        return 0
    if args and args[0] == "learn" and len(args) > 1:
        value = learn(args[1], root)
        print(value if value is not None else "")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
