"""The Storage tab: what takes room on the computer and what can go, in three tiers of risk. Nothing is deleted by looking; everything is deleted only from
a button, and only things the last look listed (a name that was not listed is refused).

  safe     throwaway folders a project's checks leave in its work/ folder (names with check, scratch, tmp or temp) that are over a day old, and the
           computer's Temp items over a week old. They are rebuilt on demand.
  old      other folders in work/ over 30 days old and 20 MB or more (run evidence, authoring leftovers). The owner picks which; the ones the project's notes
           still name are marked.
  copies   git worktrees (extra checkouts of the same project) with no changes at all whose commit is on a branch, so removing the folder loses nothing.
           One with changes is shown and kept.

Looking at a big folder takes a while, so the look runs in the background and the page shows the last result. Nothing runs while the relay works in the project.
"""
import ctypes
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time

THROWAWAY = re.compile(r"check|scratch|tmp|temp", re.I)
SAFE_DAYS, OLD_DAYS, TEMP_DAYS, MIN_MB = 1, 30, 7, 20
GENERATED = ("graphify-out/", ".godot/", "work/", ".relay/", "__pycache__/", "node_modules/")
TEMP_KEEP = re.compile(r"^(claude|_MEI.*|AgentRelay.*|\.|~).*$", re.I)   # this app's own unpacked files and the AI tool's session folder are never touched
ACTIVITY = {}        # project path -> what the Storage tab is doing or just did, for the Overview's live view
STATE = {}           # project path -> {"scanning": bool, "result": dict | None, "error": str}
LOCK = threading.Lock()
DOC_LIMIT = 3_000_000


def _long(path):
    path = os.path.abspath(str(path))
    return "\\\\?\\" + path if os.name == "nt" and not path.startswith("\\\\?\\") else path


def tree(path):
    """(bytes, newest modification time, file count) of a folder or file; links are never followed."""
    size, newest, files = 0, 0.0, 0
    stack = [_long(path)]
    while stack:
        top = stack.pop()
        try:
            with os.scandir(top) as it:
                for entry in it:
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if entry.is_dir(follow_symlinks=False):
                            newest = max(newest, info.st_mtime)
                            stack.append(entry.path)
                        else:
                            size += info.st_size
                            files += 1
                            newest = max(newest, info.st_mtime)
                    except OSError:
                        continue
        except NotADirectoryError:
            try:
                info = os.lstat(top)
                return info.st_size, info.st_mtime, 1
            except OSError:
                return 0, 0.0, 0
        except OSError:
            continue
    return size, newest, files


def memory():
    """{"totalGB", "freeGB"} of the computer's memory, or None where it cannot be read."""
    try:
        if os.name == "nt":
            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("pt", ctypes.c_ulonglong),
                            ("pf", ctypes.c_ulonglong), ("vt", ctypes.c_ulonglong), ("vf", ctypes.c_ulonglong), ("ve", ctypes.c_ulonglong)]
            st = Status()
            st.length = ctypes.sizeof(Status)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            return {"totalGB": round(st.total / 2**30, 1), "freeGB": round(st.free / 2**30, 1)}
        if sys.platform.startswith("linux"):
            info = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in open("/proc/meminfo").read().splitlines() if ":" in line)}
            return {"totalGB": round(info["MemTotal"] / 2**20, 1), "freeGB": round(info["MemAvailable"] / 2**20, 1)}
    except (OSError, KeyError, ValueError, AttributeError):
        pass
    return None


def disk(path):
    try:
        u = shutil.disk_usage(str(path))
        return {"totalGB": round(u.total / 2**30, 1), "freeGB": round(u.free / 2**30, 1), "usedPercent": round(100 * u.used / u.total)}
    except OSError:
        return None


def _git(path, *args):
    return subprocess.run(["git", "-C", str(path)] + list(args), capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)


def _notes(relay):
    """The project's own notes as one lowercase text, to see which folders they still name."""
    text, used = [], 0
    for folder in (relay, relay / "docs", relay / "tasks"):
        try:
            for f in sorted(folder.glob("*.md")):
                if used > DOC_LIMIT:
                    break
                body = f.read_text(encoding="utf-8", errors="ignore")
                used += len(body)
                text.append(body)
        except OSError:
            continue
    return "\n".join(text).lower()


def _row(target, now, **extra):
    size, newest, files = tree(target)
    return dict({"name": pathlib.Path(target).name, "mb": round(size / 2**20, 1), "days": round((now - newest) / 86400, 1) if newest else None, "files": files}, **extra)


def worktrees(relay):
    """Other checkouts of this project's repository, each with whether removing it would lose anything."""
    out = _git(relay, "worktree", "list", "--porcelain")
    if out.returncode:
        return []
    blocks, cur = [], {}
    for line in out.stdout.splitlines() + [""]:
        if not line.strip():
            if cur:
                blocks.append(cur)
            cur = {}
        else:
            key, _, value = line.partition(" ")
            cur[key] = value
    here = os.path.normcase(os.path.abspath(str(relay)))
    rows = []
    for i, b in enumerate(blocks):
        path = b.get("worktree", "")
        if i == 0 or not path or os.path.normcase(os.path.abspath(path)) == here or not os.path.isdir(path):
            continue
        rows.append((path, b))
    return rows


def worktree_state(path):
    """('clean' | 'changes' | 'unknown', reason). Clean means no tracked change, no stray untracked file, and the commit is on a branch."""
    status = _git(path, "status", "--porcelain", "-uall")
    if status.returncode:
        return "unknown", "could not be read"
    lines = [x for x in status.stdout.splitlines() if x.strip()]
    tracked = [x for x in lines if not x.startswith("??")]
    stray = [x[3:] for x in lines if x.startswith("??") and not x[3:].replace("\\", "/").startswith(GENERATED)]
    if tracked or stray:
        return "changes", "%d change%s not saved" % (len(tracked) + len(stray), "" if len(tracked) + len(stray) == 1 else "s")
    head = _git(path, "rev-parse", "HEAD").stdout.strip()
    if not _git(path, "symbolic-ref", "-q", "HEAD").stdout.strip() and not _git(path, "branch", "-a", "--contains", head).stdout.strip():
        return "changes", "its commit is on no branch"
    return "clean", ""


def temp_items(now):
    base = pathlib.Path(tempfile.gettempdir())
    rows = []
    try:
        entries = list(base.iterdir())
    except OSError:
        return rows
    for entry in entries:
        if TEMP_KEEP.match(entry.name) or entry.is_symlink():
            continue
        try:
            if now - entry.stat().st_mtime < TEMP_DAYS * 86400:
                continue
        except OSError:
            continue
        rows.append(_row(entry, now))
    return rows


def scan(relay, now=None):
    now = time.time() if now is None else now
    relay = pathlib.Path(relay)
    work = relay / "work"
    notes = _notes(relay)
    safe, old, wt_roots = [], [], set()
    copies = []
    for path, b in worktrees(relay):
        wt_roots.add(os.path.normcase(os.path.abspath(path)))
        state, why = worktree_state(path)
        row = _row(path, now, path=path, state=state, why=why, branch=(b.get("branch") or "").replace("refs/heads/", ""), removable=state == "clean")
        if row["removable"] and row["days"] is not None and row["days"] < SAFE_DAYS:       # touched today: somebody may be working in it
            row["removable"], row["why"] = False, "used today"
        copies.append(row)
    try:
        entries = sorted(work.iterdir()) if work.is_dir() else []
    except OSError:
        entries = []
    for entry in entries:
        if entry.is_symlink() or os.path.normcase(os.path.abspath(entry)) in wt_roots or (entry / ".git").exists():
            continue
        row = _row(entry, now, mentioned=entry.name.lower() in notes)
        if row["days"] is None:
            continue
        if THROWAWAY.search(entry.name) and row["days"] >= SAFE_DAYS:
            safe.append(row)
        elif row["days"] >= OLD_DAYS and row["mb"] >= MIN_MB:
            old.append(row)
    temp = temp_items(now)
    total = lambda rows: round(sum(r["mb"] for r in rows), 1)
    return {"at": now, "path": str(relay), "disk": disk(relay), "memory": memory(),
            "safe": {"items": sorted(safe, key=lambda r: -r["mb"]), "mb": total(safe)},
            "old": {"items": sorted(old, key=lambda r: -r["mb"]), "mb": total(old)},
            "copies": {"items": sorted(copies, key=lambda r: -r["mb"]), "mb": total([c for c in copies if c["removable"]])},
            "temp": {"items": sorted(temp, key=lambda r: -r["mb"])[:200], "count": len(temp), "mb": total(temp)}}


def _logs_module():
    """The app's own copy of relay-logs.py (the same file Update Relay puts in the project)."""
    import importlib.util
    import appapi
    spec = importlib.util.spec_from_file_location("relay_logs_tool", appapi.TEMPLATE / "relay-logs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def log_info(relay):
    """Sizes of the relay's main log and its rotated copies (a cheap look: file sizes only)."""
    log = pathlib.Path(relay) / "relay.log"
    try:
        info = _logs_module().status(log)
    except (OSError, ValueError, ImportError):
        return {"bytes": 0, "logBytes": 0, "files": []}
    return {**info, "mb": round(info["bytes"] / 1048576, 1), "logMb": round(info["logBytes"] / 1048576, 1)}


def rotate_log(relay):
    """Rotate the project's relay.log now, even when it is small. Safe while the relay runs: the file is copied and emptied in place, never renamed."""
    log = pathlib.Path(relay) / "relay.log"
    if not log.is_file():
        return {"ok": False, "error": "This project has no relay log yet."}
    try:
        done = _logs_module().rotate(log, force=True)
    except (OSError, ValueError, ImportError) as exc:
        return {"ok": False, "error": "Could not rotate the log: %s" % str(exc)[:160]}
    return {"ok": True, **done, **log_info(relay)}


def _note(key, what, on, outcome="", detail="", since=None):
    ACTIVITY[key] = {"what": what, "on": on, "outcome": outcome, "detail": detail, "since": since or time.time(), "endedAt": None if on else time.time()}


def activity(relay):
    """What the Storage tab is doing in this project (looking, or cleaning up), or just did. None when nothing was done since the app started."""
    return ACTIVITY.get(str(relay))


def _scan_thread(key, relay):
    started = time.time()
    _note(key, "Looking for old files", True, since=started)
    try:
        result, error = scan(relay), ""
    except Exception as exc:                       # a bad folder must not leave the page waiting for ever
        result, error = None, str(exc)[:200]
    _note(key, "Looking for old files", False, "failed" if error else "done", error or "%.1f GB can go" % (sum(result[k]["mb"] for k in ("safe", "old", "copies")) / 1024), started)
    with LOCK:
        entry = STATE.setdefault(key, {})
        entry.update(scanning=False, error=error)
        if result:
            entry["result"] = result


def state(relay, rescan=False):
    """The last look at this project, starting one in the background when there is none yet (or when asked to)."""
    key = str(relay)
    with LOCK:
        entry = STATE.setdefault(key, {"scanning": False, "result": None, "error": ""})
        if (rescan or entry["result"] is None) and not entry["scanning"]:
            entry["scanning"] = True
            threading.Thread(target=_scan_thread, args=(key, relay), daemon=True).start()
        out = {"project": True, "scanning": entry["scanning"], "error": entry["error"], "result": entry["result"]}
    out["disk"] = disk(relay)           # the free space is always live
    out["memory"] = memory()
    out["log"] = log_info(relay)
    return out


def _remove_tree(path):
    def fix(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    target = _long(path)
    if os.path.isdir(target) and not os.path.islink(target):
        shutil.rmtree(target, onerror=fix)
    else:
        try:
            os.chmod(target, stat.S_IWRITE)
            os.unlink(target)
        except OSError:
            pass
    return not os.path.exists(target)


def clean(relay, kind, names, busy):
    """Delete what the owner picked from one tier. `busy` says the relay or a test run is working in the project."""
    relay = pathlib.Path(relay)
    if kind not in ("safe", "old", "copies", "temp"):
        return {"ok": False, "error": "Unknown kind of cleanup."}
    if busy and kind != "temp":
        return {"ok": False, "error": "The relay or a test run is working in this project. Wait until it is idle, then try again."}
    with LOCK:
        result = (STATE.get(str(relay)) or {}).get("result")
    if not result:
        return {"ok": False, "error": "Look first: the page has no list yet."}
    norm = (lambda n: os.path.normcase(os.path.abspath(n))) if kind == "copies" else (lambda n: n)       # git writes a path with / and a page may send it with \
    listed = {norm(x.get("path") if kind == "copies" else x["name"]): x for x in result[kind]["items"]}
    names = [n for n in (names or []) if isinstance(n, str)]
    unknown = [n for n in names if norm(n) not in listed]
    if unknown or not names:
        return {"ok": False, "error": "Nothing to delete, or the list changed. Look again."}
    base = {"safe": relay / "work", "old": relay / "work", "temp": pathlib.Path(tempfile.gettempdir())}.get(kind)
    freed, done, failed = 0.0, [], []
    started = time.time()
    label = {"safe": "Clearing leftovers", "old": "Deleting old evidence", "copies": "Removing old copies of the project", "temp": "Clearing the computer's temporary files"}[kind]
    _note(str(relay), label, True, since=started)
    for n in names:
        row = listed[norm(n)]
        if kind == "copies":
            n = row["path"]
            if not row["removable"] or worktree_state(n)[0] != "clean":      # looked at again right before removing
                failed.append(row["name"] + " (has changes now)")
                continue
            out = _git(relay, "worktree", "remove", "--force", n)
            if out.returncode and os.path.isdir(n):
                _remove_tree(n)
            _git(relay, "worktree", "prune")
            ok = not os.path.isdir(n)
        else:
            target = base / n
            if target.parent != base or target.is_symlink() or not target.exists() or n in (".", ".."):
                failed.append(n)
                continue
            if kind != "temp":                       # the age was checked when listed; check again so a folder a run is writing to now is never removed
                size, newest, _ = tree(target)
                if newest and time.time() - newest < (SAFE_DAYS if kind == "safe" else OLD_DAYS) * 86400:
                    failed.append(n + " (changed recently)")
                    continue
            ok = _remove_tree(target)
        (done if ok else failed).append(row["name"])
        freed += row["mb"] if ok else 0
    _note(str(relay), label, False, "done" if done else "failed", "%.1f GB freed" % (freed / 1024) if done else "nothing could be removed", started)
    with LOCK:
        entry = STATE.get(str(relay))
        if entry:
            entry["result"] = None            # the list is out of date: the next look builds a new one
    return {"ok": not failed or bool(done), "removed": done, "failed": failed, "freedMB": round(freed, 1), "error": ("Could not remove: " + ", ".join(failed)) if failed and not done else ""}
