"""Run the project's tests from the Tests tab: everything, or one test.

The commands are the owner's: written on the Tests tab and saved in the project's .relay/tests-tab.json (the app's own file, never a project file).
They run in the project folder through the system shell, one run at a time, with the output kept in .relay/tests-tab-run.log. A run is refused while the
relay is working in the same project: two runs at once would slow each other down and can share the same cache and temporary folders.

  .relay/tests-tab.json         {"all": "command", "one": "command with {test}"}
  .relay/tests-tab-run.json     the latest run: label, command, startedAt, endedAt, exitCode, stopped, timedOut
  .relay/tests-tab-run.log      its output

Godot runs (a command that names godot) are guarded (#85): one at a time across projects, only while free memory is above the floor (memguard), at below-normal priority,
inside a Windows Job Object (the OS ends the tree if the app dies), and ended after godotTimeoutMinutes (relay.settings.json, default 60, 0 = no limit).
"""
import json
import os
import pathlib
import re
import subprocess
import threading
import time

import memguard
import osops

NAME = re.compile(r"^(?!.*\.\.)[A-Za-z0-9_][A-Za-z0-9_.\-/]{0,159}$")
MAX_COMMAND = 2000
TAIL_BYTES = 30_000
LIVE = {}            # project -> the running Popen (a run that survived an app restart is reported as ended without a result)
THREADS = {}         # project -> the thread that records how that run ended
LOCK = threading.Lock()
GODOT = re.compile(r"godot", re.I)
GODOT_RUNS = set()     # the projects whose live run is a Godot run
DEFAULT_GODOT_MINUTES = 60


def _paths(relay):
    base = pathlib.Path(relay) / ".relay"
    return base / "tests-tab.json", base / "tests-tab-run.json", base / "tests-tab-run.log"


def _json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temporary, path)


# Command for one test, by the command that runs them all (the first word(s) of it). {test} is whatever the Run one test box holds.
ONE_TEST = (("python -m pytest", "python -m pytest -q {test}"), ("python -m unittest", "python -m unittest {test}"), ("npm test", "npm test -- {test}"),
            ("go test", "go test ./... -run {test}"), ("cargo test", "cargo test {test}"), ("dotnet test", "dotnet test --filter {test}"),
            ("mvn", "mvn -B test -Dtest={test}"), ("composer test", "composer test -- {test}"))
TEST_FILES = ("test_*.py", "*_test.py", "*_test.gd", "*.test.js", "*.test.ts", "*.spec.js", "*.spec.ts", "*_test.go", "*Test.java", "*Tests.cs", "test_*.rb", "*_spec.rb")
SKIP_FOLDERS = {".git", ".godot", ".relay", "node_modules", "venv", ".venv", "__pycache__", "target", "build", "dist", ".agent-relay-worktrees"}
MAX_FOUND = 600


def _godot(relay):
    """The Godot console program a Godot project's tests need: GODOT_BIN, else a Godot folder next to the project (the relay's own rule), else one on PATH."""
    import shutil
    found = os.environ.get("GODOT_BIN", "")
    if found and pathlib.Path(found).is_file():
        return found
    sibling = pathlib.Path(relay).resolve().parent / "Godot"
    if sibling.is_dir():
        hits = sorted(sibling.glob("*console*.exe")) or sorted(sibling.glob("Godot*"))
        if hits:
            return str(hits[0])
    return shutil.which("godot") or ""


def suggest(relay):
    """A guess at both commands from the project's own files (the same guess the project setup makes). It is used until the owner saves their own."""
    import existing
    root = pathlib.Path(relay)
    try:
        guess = existing.detect_project(relay)
    except (OSError, ValueError):
        guess = {}
    all_cmd = guess.get("testCommand", "") or ""
    one = next((template for prefix, template in ONE_TEST if all_cmd.startswith(prefix)), "")
    stack = guess.get("stack", [])
    if not all_cmd and ((root / "project.godot").is_file() or (root / "game" / "project.godot").is_file()):
        godot = _godot(relay)
        project = "game" if (root / "game" / "project.godot").is_file() else "."
        if godot and (root / "ops" / "run-checks.ps1").is_file():
            base = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File ops/run-checks.ps1 -Godot "%s"' % godot
            all_cmd, one = base, base + ' -Only "{test}"'
        elif godot:
            one = '"%s" --headless --path %s --script res://tests/{test}' % (godot, project)
    return {"all": all_cmd, "one": one, "stack": stack}


def discover(relay):
    """Test files of the project (a bounded walk): the names the Run one test box offers. Godot-style *_test.gd are listed by file name, the rest by path."""
    root, found = pathlib.Path(relay), []
    for current, folders, files in os.walk(root):
        folders[:] = sorted(f for f in folders if f not in SKIP_FOLDERS)
        for name in sorted(files):
            if any(re.fullmatch(re.escape(p).replace(r"\*", ".*"), name) for p in TEST_FILES):
                found.append(name if name.endswith("_test.gd") else pathlib.Path(current, name).relative_to(root).as_posix())
                if len(found) >= MAX_FOUND:
                    return sorted(set(found))
    return sorted(set(found))


def config(relay):
    saved = _json(_paths(relay)[0])
    project = _json(pathlib.Path(relay) / "relay.project.json")
    guess = suggest(relay)
    own = project.get("testCommand") if isinstance(project.get("testCommand"), str) and project.get("testCommand").strip() else ""
    all_cmd = saved["all"] if isinstance(saved.get("all"), str) else own or guess["all"]
    one = saved["one"] if isinstance(saved.get("one"), str) else guess["one"]
    return {"all": all_cmd, "one": one, "suggested": not isinstance(saved.get("all"), str) and not isinstance(saved.get("one"), str), "stack": guess["stack"]}


def save_config(relay, all_cmd, one_cmd):
    all_cmd, one_cmd = str(all_cmd or "").strip(), str(one_cmd or "").strip()
    if len(all_cmd) > MAX_COMMAND or len(one_cmd) > MAX_COMMAND:
        return {"ok": False, "error": "A command can be at most %d characters." % MAX_COMMAND}
    if one_cmd and "{test}" not in one_cmd:
        return {"ok": False, "error": "The command for one test must contain {test}, where the test's name goes."}
    _write(_paths(relay)[0], {"all": all_cmd, "one": one_cmd})
    return {"ok": True, **config(relay)}


def _alive(pid):
    return isinstance(pid, int) and pid in osops.process_table()


def status(relay, tail=TAIL_BYTES):
    _, run_file, log_file = _paths(relay)
    run = _json(run_file)
    if not run:
        return {"state": "none"}
    with LOCK:
        proc = LIVE.get(str(relay))
    running = proc is not None and proc.poll() is None
    if proc is not None and not running and not run.get("endedAt"):
        run = dict(run, endedAt=time.time(), exitCode=proc.returncode)                 # it just ended: its result is already known, the file follows in a moment
    elif not running and not run.get("endedAt"):
        run = dict(run, endedAt=run.get("startedAt"), exitCode=None, lost=True)       # the app was restarted while it ran: the result is not known
    try:
        with log_file.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - tail))
            output = handle.read().decode("utf-8", errors="replace")
    except OSError:
        output = ""
    state = "running" if running else "timeout" if run.get("timedOut") else "stopped" if run.get("stopped") else "lost" if run.get("lost") else "passed" if run.get("exitCode") == 0 else "failed"
    return {"state": state, "label": run.get("label", ""), "command": run.get("command", ""), "startedAt": run.get("startedAt"), "endedAt": run.get("endedAt"),
            "exitCode": run.get("exitCode"), "seconds": round((time.time() if running else run.get("endedAt") or time.time()) - (run.get("startedAt") or time.time()), 1),
            "output": output}


def godot_minutes(relay):
    try:
        raw = json.loads((pathlib.Path(relay) / "relay.settings.json").read_text(encoding="utf-8-sig"))
        value = raw.get("godotTimeoutMinutes")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            return value
    except (OSError, ValueError, AttributeError):
        pass
    return DEFAULT_GODOT_MINUTES


def godot_refusal(relay, command):
    """Why a Godot run must not start now (another one is going, or memory is tight), or "" when it may."""
    if not GODOT.search(command):
        return ""
    with LOCK:
        other = [k for k in GODOT_RUNS if k != str(relay) and LIVE.get(k) is not None and LIVE[k].poll() is None]
    if other:
        return "Another Godot run is going (%s). Godot runs go one at a time on this computer so they do not fill its memory; wait for it or stop it." % pathlib.Path(other[0]).name
    return memguard.check(relay)["message"]


def start(relay, mode, test="", relay_running=False):
    cfg = config(relay)
    if relay_running:
        return {"ok": False, "error": "The relay is working in this project. Stop it first: tests run at the same time would slow it down and can use the same cache and temporary folders."}
    if status(relay)["state"] == "running":
        return {"ok": False, "error": "A test run is already going. Wait for it or stop it."}
    if mode == "all":
        command, label = cfg["all"], "All tests"
        if not command.strip():
            return {"ok": False, "error": "Write the command that runs all the tests first (under Commands)."}
    elif mode == "one":
        test = str(test or "").strip()
        if not NAME.match(test):
            return {"ok": False, "error": "Give the test's name, for example t77_first_touch_trial_test.gd (letters, digits, _ . - only)."}
        if "{test}" not in cfg["one"]:
            return {"ok": False, "error": "Write the command that runs one test first (under Commands). It must contain {test}."}
        command, label = cfg["one"].replace("{test}", test), "One test: " + test
    else:
        return {"ok": False, "error": "Unknown kind of run."}
    refusal = godot_refusal(relay, command)
    if refusal:
        return {"ok": False, "error": refusal}
    is_godot = bool(GODOT.search(command))
    _, run_file, log_file = _paths(relay)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    began = time.time()
    run = {"label": label, "command": command, "startedAt": began, "endedAt": None, "exitCode": None, "stopped": False}
    _write(run_file, run)
    handle = open(log_file, "wb")
    handle.write(("$ " + command + "\n").encode("utf-8"))
    handle.flush()
    try:
        kwargs = osops.lower_priority_kwargs() if is_godot else {"creationflags": osops.NO_WINDOW} if osops.IS_WIN else {"start_new_session": True}
        proc = subprocess.Popen(command, shell=True, cwd=str(relay), stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT, **kwargs)
    except OSError as error:
        handle.close()
        _write(run_file, dict(run, endedAt=time.time(), exitCode=-1))
        return {"ok": False, "error": "Could not start the command: %s" % error}
    job = osops.KillOnClose.adopt(proc) if is_godot else None           # the OS ends the Godot tree if this app dies; closed (and so ended) when the run is over
    with LOCK:
        LIVE[str(relay)] = proc
        if is_godot:
            GODOT_RUNS.add(str(relay))
    limit = godot_minutes(relay) * 60 if is_godot else 0

    def finish():
        timed_out = False
        try:
            code = proc.wait(timeout=limit or None)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc)
            code = proc.wait()
        finally:
            if job:
                job.close()
            with LOCK:
                GODOT_RUNS.discard(str(relay))
        handle.close()
        if timed_out:
            try:
                with open(log_file, "ab") as more:
                    more.write(("\n[stopped: a Godot run may take at most %d minutes]\n" % (limit // 60)).encode("utf-8"))
            except OSError:
                pass
        current = _json(run_file)
        _write(run_file, dict(run, stopped=bool(current.get("stopped")), timedOut=timed_out, endedAt=time.time(), exitCode=code))
    thread = threading.Thread(target=finish, daemon=True)
    with LOCK:
        THREADS[str(relay)] = thread
    thread.start()
    return {"ok": True, "label": label}


def settle(relay, timeout=15):
    """Wait until the thread that records how the latest run ended has written it (used when the project folder is about to be removed, and by tests)."""
    with LOCK:
        thread = THREADS.get(str(relay))
    if thread is not None:
        thread.join(timeout)


def stop(relay):
    with LOCK:
        proc = LIVE.get(str(relay))
    if proc is None or proc.poll() is not None:
        return {"ok": False, "error": "No test run is going."}
    _, run_file, _ = _paths(relay)
    _write(run_file, dict(_json(run_file), stopped=True))                 # first: the run's end is then recorded as a stop, not a failure
    return {"ok": True, "killed": _kill_tree(proc)}


def _kill_tree(proc):
    """Ends a program this app started and everything it started."""
    rows = osops.process_table()
    doomed, frontier = {proc.pid}, [proc.pid]
    while frontier:
        current = frontier.pop()
        for row in rows.values():
            if row["ppid"] == current and row["pid"] not in doomed:
                doomed.add(row["pid"])
                frontier.append(row["pid"])
    for pid in sorted(doomed, reverse=True):
        osops.kill_pid(pid)
    return sorted(doomed)
