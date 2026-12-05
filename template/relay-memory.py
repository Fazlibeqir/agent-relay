#!/usr/bin/env python3
"""Memory guard for the relay's parallel lanes (#85). Standard library only: it runs inside the project, next to the other relay-*.py scripts.

    python relay-memory.py lanes <wanted> [--root .]   prints  "<allowed>|<one sentence for the log>"
    python relay-memory.py status [--root .]           prints the memory reading and the settings as JSON

How many lanes may start: (free memory - the floor kept for the person's own programs) / the memory one lane needs, at most as many as were wanted.
Free memory is the smaller of the free RAM and the free commit charge (RAM plus page file not yet promised), so a nearly full page file also stops new lanes.
Settings (relay.settings.json): memoryFloorMB (default 3072; 0 turns the guard off) and laneMemoryMB (a number, or "auto" = the default 1500 until a measured value is set).
When memory cannot be read the guard lets everything start: it only ever holds back, it never invents a shortage.
Tests set RELAY_MEMORY_FAKE="<freeMB>[,<totalMB>]".
"""
import json
import os
import pathlib
import sys

DEFAULT_FLOOR_MB = 3072
DEFAULT_LANE_MB = 1500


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


def settings(root="."):
    try:
        raw = json.loads((pathlib.Path(root) / "relay.settings.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}

    def number(key, default):
        value = raw.get(key)
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else default
    return {"floorMB": number("memoryFloorMB", DEFAULT_FLOOR_MB), "laneMB": max(1, number("laneMemoryMB", DEFAULT_LANE_MB))}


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


def main(argv):
    root = argv[argv.index("--root") + 1] if "--root" in argv else "."
    args = [a for i, a in enumerate(argv) if a != "--root" and (i == 0 or argv[i - 1] != "--root")]
    if args and args[0] == "lanes" and len(args) > 1 and args[1].isdigit():
        allowed, sentence = decide(int(args[1]), root)
        print("%d|%s" % (allowed, sentence))
        return 0
    if args and args[0] == "status":
        print(json.dumps({"memory": read(), "settings": settings(root)}))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
