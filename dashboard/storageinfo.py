"""The Storage tab: what takes room on the computer and what can go, in three tiers of risk. Nothing is deleted by looking; everything is deleted only from
a button, and only things the last look listed (a name that was not listed is refused).

  safe     throwaway folders a project's checks leave in its work/ folder (names with check, scratch, tmp or temp) that are over a day old, and the
           computer's Temp items over a week old. They are rebuilt on demand.
  old      other folders in work/ over 30 days old and 20 MB or more (run evidence, authoring leftovers). The owner picks which; the ones the project's notes
           still name are marked.
  copies   git worktrees (extra checkouts of the same project). One with no changes whose commit is on a branch can go: nothing is lost. One with changes is
           checked file by file against the project itself: when every change is already in the project (the same file, or a version that already has the added
           lines) it can go too, and the table says so. One with work that exists nowhere else is shown with the files named and kept, unless the person ticks
           "remove anyway", and then its changes are saved as a patch under work/removed-copies/ first.

Looking at a big folder takes a while, so the look runs in the background and the page shows the last result. Nothing runs while the relay works in the project.
"""
import ctypes
import datetime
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


def _git_bytes(path, *args):
    return subprocess.run(["git", "-C", str(path)] + list(args), capture_output=True, stdin=subprocess.DEVNULL, timeout=300)


def worktree_changes(path):
    """(None if it could not be read, else [(kind, file)]) for what a copy has that is not saved: kind is modified, new or deleted. Generated folders are ignored."""
    status = _git_bytes(path, "status", "--porcelain", "-z", "-uall")
    if status.returncode:
        return None
    out, parts, i = [], status.stdout.decode("utf-8", "replace").split("\0"), 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        code, name = entry[:2], entry[3:]
        if code[0] in "RC":
            i += 1                                          # the next item is the name it came from
        if code == "??":
            if not name.replace("\\", "/").startswith(GENERATED):
                out.append(("new", name))
        elif "D" in code:
            out.append(("deleted", name))
        elif code[0] == "A" and code[1] == " ":
            out.append(("new", name))
        else:
            out.append(("modified", name))
    return out


def _lines(data):
    return data.replace(b"\r\n", b"\n").decode("utf-8", "replace").split("\n")


def change_check(relay, path, changes):
    """Is each change of a copy already in the project? Returns [{file, kind, state}] with state 'saved' (the project has the same file, or a version that already
    has every line this copy added, or this copy only removed something) or 'only here' (work that exists nowhere else). Compared with the project's checked-out commit."""
    rows = []
    for kind, name in changes:
        git_name = name.replace("\\", "/")
        here = None
        file = pathlib.Path(path) / name
        if kind != "deleted":
            try:
                here = file.read_bytes()
            except OSError:
                here = None
        ref = _git_bytes(relay, "show", "HEAD:" + git_name)
        ref = ref.stdout if ref.returncode == 0 else None
        if kind == "deleted" or here is None:
            state = "saved"                                  # taking a file away loses no content
        elif ref is None:
            state = "only here"
        elif here.replace(b"\r\n", b"\n") == ref.replace(b"\r\n", b"\n"):
            state = "saved"
        elif b"\0" in here or kind == "new":
            state = "only here"
        else:
            base = _git_bytes(path, "show", "HEAD:" + git_name)
            known = set(_lines(base.stdout if base.returncode == 0 else b"")) | set(_lines(ref))
            added = [x for x in _lines(here) if x.strip() and x not in known]
            state = "only here" if added else "saved"        # every line it added is already in the project (or is unchanged)
        rows.append({"file": name, "kind": kind, "state": state})
    return rows


def assess(relay, path):
    """What a copy holds and whether it may go: {state, verdict, why, changes, onlyHere}. verdict: clean | covered (all changes already in the project) | unique (work only
    here) | unsaved-commit (its commit is on no branch) | unknown."""
    changes = worktree_changes(path)
    if changes is None:
        return {"state": "unknown", "verdict": "unknown", "why": "could not be read", "changes": [], "onlyHere": 0}
    if changes:
        rows = change_check(relay, path, changes)
        only = sum(1 for r in rows if r["state"] == "only here")
        n = len(rows)
        if only:
            return {"state": "changes", "verdict": "unique", "why": "%d of %d change%s only here" % (only, n, "" if n == 1 else "s"), "changes": rows[:60], "onlyHere": only}
        return {"state": "changes", "verdict": "covered", "why": "all %d change%s already in the project" % (n, "" if n == 1 else "s"), "changes": rows[:60], "onlyHere": 0}
    state, why = worktree_state(path)
    return {"state": state, "verdict": "clean" if state == "clean" else "unsaved-commit", "why": why, "changes": [], "onlyHere": 0}


def worktree_state(path):
    """('clean' | 'changes' | 'unknown', reason). Clean means no tracked change, no stray untracked file, and the commit is on a branch."""
    changes = worktree_changes(path)
    if changes is None:
        return "unknown", "could not be read"
    if changes:
        return "changes", "%d change%s not saved" % (len(changes), "" if len(changes) == 1 else "s")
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
        a = assess(relay, path)
        row = _row(path, now, path=path, state=a["state"], verdict=a["verdict"], why=a["why"], changes=a["changes"], onlyHere=a["onlyHere"],
                   branch=(b.get("branch") or "").replace("refs/heads/", ""), removable=a["verdict"] in ("clean", "covered"), anyway=a["verdict"] == "unique")
        if row["days"] is not None and row["days"] < SAFE_DAYS and (row["removable"] or row["anyway"]):       # touched today: somebody may be working in it
            row["removable"], row["anyway"], row["verdict"], row["why"] = False, False, "today", "used today"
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


BACKUP_LIMIT = 200 * 2**20


def backup_copy(relay, path, name):
    """Saves what a copy has that is not saved (its changes as a patch, its new files as they are) under work/removed-copies/ before it is removed. Returns the folder,
    or None when it could not be saved completely: then the copy stays."""
    changes = worktree_changes(path)
    if changes is None:
        return None
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = pathlib.Path(relay) / "work" / "removed-copies" / (stamp + "-" + re.sub(r"[^\w.-]", "_", name))
    try:
        folder.mkdir(parents=True, exist_ok=True)
        patch = _git_bytes(path, "diff", "HEAD", "--binary")
        if patch.returncode:
            return None
        (folder / "changes.patch").write_bytes(patch.stdout)
        total = len(patch.stdout)
        for kind, rel in changes:
            if kind != "new":
                continue
            src = pathlib.Path(path) / rel
            if not src.is_file():
                continue
            total += src.stat().st_size
            if total > BACKUP_LIMIT:
                return None
            dest = folder / "new-files" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    except OSError:
        return None
    return folder


def clean(relay, kind, names, busy, anyway=None):
    """Delete what the owner picked from one tier. `busy` says the relay or a test run is working in the project. `anyway` lists copies with work that exists nowhere
    else that the owner ticked to remove regardless: their changes are saved under work/removed-copies/ first."""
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
            forced = norm(n) in {norm(x) for x in (anyway or []) if isinstance(x, str)}
            now_ = assess(relay, n)                                               # looked at again right before removing
            if not (row["removable"] or (forced and row.get("anyway"))) or now_["verdict"] not in (("clean", "covered", "unique") if forced else ("clean", "covered")):
                failed.append(row["name"] + " (has changes now)")
                continue
            if now_["changes"]:
                saved = backup_copy(relay, n, row["name"])
                if saved is None:
                    failed.append(row["name"] + " (its changes could not be saved first)")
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
