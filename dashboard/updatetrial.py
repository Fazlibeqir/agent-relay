"""A new version is tried before the old one is thrown away.

When "Restart to update" opens the new version, appupdate.relaunch() writes a trial note (updates/trial.json) naming the version that was running. The new
version then watches itself for its first minute: an uncaught error, a server error, or a window that cannot open counts as a bad first start.

  clean minute       the note says "ok" and the old version's folder is deleted (only a folder that really is an Agent Relay app, never the new one)
  bad first start    the note says "failed", the new version is set aside (its downloaded folder is deleted and it is not offered again), and the old version is
                     started again on the same project, so nothing is lost
  never came up      the new version could not even start (a missing file, a crash before Python ran): the old version, when it is next opened, sees a trial
                     that never began, and treats it the same way as a bad first start

A newer release than the bad one is tried again as usual. Nothing here touches a project's files."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time

import about
import appapi

HEALTHY_SECONDS = 60          # how long the new version must run without an error before the old one goes
NEVER_STARTED_SECONDS = 180   # a trial that has not begun after this long means the new version never came up
BEAT = 5
LOCK = threading.RLock()
ERRORS = []                   # what went wrong in this running copy during its trial


def _updates():
    import appupdate
    return pathlib.Path(appupdate.UPDATES)


def _file():
    return _updates() / "trial.json"


def _bad_file():
    return _updates() / "bad-versions.json"


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, (dict, list)) else None
    except (OSError, ValueError):
        return None


def load():
    data = _read(_file())
    return data if isinstance(data, dict) else None


def _write(path, data):
    """Write a note so a reader never sees half of it: a new file is written beside it, then swapped in."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".%d.tmp" % threading.get_ident())
    temp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temp, path)


def save(trial):
    try:
        _write(_file(), trial)
    except OSError:
        pass


def clear():
    try:
        _file().unlink()
    except OSError:
        pass


def bad():
    data = _read(_bad_file())
    return {str(v) for v in data} if isinstance(data, list) else set()


def _mark_bad(version):
    versions = bad() | {str(version)}
    try:
        _write(_bad_file(), sorted(versions))
    except OSError:
        pass


def current():
    return about.version()


def begin(new_version, project=""):
    """Called just before the new version is started: remember what was running, so it can be started again or removed."""
    exe = sys.executable if hasattr(sys, "_MEIPASS") else ""
    now = time.time()
    save({"version": str(new_version), "previous": {"version": current(), "exe": exe, "dir": str(pathlib.Path(exe).parent) if exe else ""},
          "project": str(project or ""), "status": "trying", "up": False, "startedAt": now, "lastSeen": now, "errors": [], "removed": False})


def _mine(trial):
    return bool(trial) and trial.get("version") == current()


def active():
    """The trial this running copy is in, or None."""
    trial = load()
    return trial if _mine(trial) and trial.get("status") == "trying" else None


def _looks_like_the_app(folder):
    folder = pathlib.Path(folder)
    return (folder / ("AgentRelay.exe" if os.name == "nt" else "AgentRelay")).is_file() and (folder / "_internal").is_dir()


def remove_folder(folder):
    """Delete an Agent Relay app folder, only when it is one, is not the running copy, and is not above the running copy. True when it is gone."""
    if not folder:
        return True
    folder = pathlib.Path(folder)
    if not folder.exists():
        return True
    try:
        here = pathlib.Path(sys.executable).resolve().parent
        target = folder.resolve()
        if target == here or target in here.parents or here in target.parents or len(target.parts) < 3 or not _looks_like_the_app(target):
            return False
    except OSError:
        return False
    parent = target.parent
    shutil.rmtree(str(target), ignore_errors=True)
    if target.exists():
        return False
    if parent.name.startswith("v") and parent.parent.resolve() == _updates().resolve():       # a downloaded update's own folder (it also holds the ".verified" note)
        shutil.rmtree(str(parent), ignore_errors=True)
    elif parent.name == "x":                                                                   # a hand-unpacked copy: the folder it was unpacked into, if left empty
        try:
            parent.rmdir()
        except OSError:
            pass
    return True


def _launch_previous(trial):
    previous = trial.get("previous") or {}
    exe = previous.get("exe") or ""
    if not exe or not pathlib.Path(exe).is_file():
        return False
    args = [exe] + (["--relay", trial["project"]] if trial.get("project") else [])
    try:
        flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0
        subprocess.Popen(args, cwd=str(pathlib.Path(exe).parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, start_new_session=(os.name != "nt"))
        return True
    except OSError:
        return False


def _set_aside(trial, reason):
    """The new version failed: say so, never offer it again, and delete its downloaded copy."""
    trial.update(status="failed", reason=str(reason)[:200], endedAt=time.time())
    save(trial)
    try:
        import crashreport
        crashreport.record("update", ("Version %s failed its first start, so it was set aside and %s was kept." + chr(10) + "%s")
                           % (trial.get("version", ""), (trial.get("previous") or {}).get("version", ""), reason))
    except Exception:
        pass
    _mark_bad(trial.get("version", ""))
    try:
        shutil.rmtree(str(_updates() / ("v" + str(trial.get("version", "")))), ignore_errors=True)
    except OSError:
        pass


def fail(reason, quit_app=None):
    """A bad first start: set the new version aside and start the old one again. `quit_app` closes this copy."""
    with LOCK:
        trial = active()
        if not trial:
            return False
        _set_aside(trial, reason)
        started = _launch_previous(trial)
        trial["rolledBack"] = started
        save(trial)
    if started and quit_app:
        try:
            quit_app()
        except Exception:
            pass
    return True


def succeed():
    with LOCK:
        trial = active()
        if not trial:
            return
        trial.update(status="ok", endedAt=time.time())
        save(trial)
        _clean_previous(trial)


def _clean_previous(trial):
    """Delete the old version once the new one has proved itself. Tried again at every start until it is gone (a folder in use cannot be deleted yet)."""
    if trial.get("removed"):
        return
    previous = trial.get("previous") or {}
    if remove_folder(previous.get("dir") or ""):
        trial["removed"] = True
        save(trial)


def note_error(text):
    with LOCK:
        if len(ERRORS) < 20:
            ERRORS.append(str(text)[:200])


def startup_failed(reason):
    """The window could not open or the app died while starting. Only does anything while a new version is on trial."""
    note_error(reason)
    return fail(reason)


def _watch(quit_app):
    began = time.time()
    while True:
        time.sleep(BEAT)
        with LOCK:
            trial = active()
            if not trial:
                return
            if ERRORS:
                fail(ERRORS[0], quit_app)
                return
            trial["lastSeen"] = time.time()
            save(trial)
        if time.time() - began >= HEALTHY_SECONDS:
            succeed()
            return


def start(quit_app=None, hooks=True):
    """Called once when the app starts, whatever the version: finish or settle a trial, and watch this copy if it is the one on trial."""
    trial = load()
    if not trial:
        return
    if _mine(trial):
        if trial.get("status") == "trying":
            trial.update(up=True, lastSeen=time.time())
            save(trial)
            if hooks:
                _hook_errors()
            threading.Thread(target=_watch, args=(quit_app,), daemon=True).start()
        elif trial.get("status") == "ok":
            _clean_previous(trial)
        return
    if trial.get("status") == "trying" and not trial.get("up") and time.time() - trial.get("startedAt", 0) > NEVER_STARTED_SECONDS:
        _set_aside(trial, "it never started")
    elif trial.get("status") == "failed":
        _mark_bad(trial.get("version", ""))


def _hook_errors():
    before = sys.excepthook

    def seen(kind, value, tb):
        note_error("%s: %s" % (getattr(kind, "__name__", "error"), value))
        before(kind, value, tb)
    sys.excepthook = seen
    if hasattr(threading, "excepthook"):
        thread_before = threading.excepthook

        def thread_seen(args):
            note_error("%s: %s" % (getattr(args.exc_type, "__name__", "error"), args.exc_value))
            thread_before(args)
        threading.excepthook = thread_seen


def summary():
    """For the page: {"state": "none" | "trying" | "ok" | "failed", "message": ...}."""
    trial = load()
    if not trial:
        return {"state": "none", "message": ""}
    version, previous = trial.get("version", ""), (trial.get("previous") or {}).get("version", "")
    if trial.get("status") == "trying":
        message = ("Checking version %s for a minute before the old one is removed." % version) if _mine(trial) else ""
        return {"state": "trying", "message": message}
    if trial.get("status") == "ok":
        return {"state": "ok", "message": "Updated from %s. The old version was removed after the new one started cleanly." % previous if trial.get("removed")
                else "Updated from %s. The old version is removed as soon as it is not in use." % previous}
    return {"state": "failed", "recent": time.time() - trial.get("endedAt", 0) < 7 * 86400, "message": "Version %s had a problem when it first started (%s) and was set aside. You are on version %s." % (version, trial.get("reason", "an error"), previous or current())}
