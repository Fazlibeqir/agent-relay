"""Programs the relay's tools started and then forgot: test servers, headless game runs, video encoders and browser helpers whose parent is gone and that have run for
hours. They hold memory for nothing. This finds them and, only when the person presses the button, stops exactly the ones that were listed.

What is NEVER touched: this app and everything above or below it, the relay itself and everything it started (relay*.sh, relay-*.py), and any program not on the short
list below (browsers, chat apps, games, the AI apps). A program is listed only when its parent no longer exists AND it has run for at least MIN_AGE_HOURS AND it
looks like something the relay's tools start. Before stopping, the program is looked at again: same number, same start time, still a leftover."""
import json
import os
import re
import subprocess
import time

IS_WIN = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MIN_AGE_HOURS = 3
BROWSER_HELPER_HOURS = 12      # helper daemons of AI tools idle for a long time; kept longer so a session in use is left alone

PROTECT = re.compile(r"relay[\w.-]*\.(sh|py)\b|relay-files|relay-parallel|agent_relay_app|AgentRelay\.exe", re.I)
PYTHON_LEFTOVER = re.compile(r"fixture|relay|server\.py|http\.server|--port\s+\d+", re.I)

RULES = (
    # (label, name test, command test, minimum age hours, why)
    ("A test server", lambda n: n in ("python", "pythonw", "python3"), lambda c: bool(PYTHON_LEFTOVER.search(c)), MIN_AGE_HOURS, "its test or page server was left running after the work that started it ended"),
    ("A game run", lambda n: n.startswith("godot"), lambda c: True, MIN_AGE_HOURS, "a game or test run that never closed"),
    ("A video encoder", lambda n: n.startswith("ffmpeg"), lambda c: True, MIN_AGE_HOURS, "a clip encode that never finished"),
    ("A browser helper", lambda n: n.startswith("agent-browser"), lambda c: True, BROWSER_HELPER_HOURS, "a browser helper an AI tool started and did not close"),
)


def _clean_name(name):
    return re.sub(r"\.exe$", "", str(name or ""), flags=re.I).lower()


def read_processes():
    """Every running program as {pid, ppid, name, started (epoch seconds), mb, cmd}."""
    rows = []
    if IS_WIN:
        script = ("Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,WorkingSetSize,CommandLine,"
                  "@{n='s';e={[DateTimeOffset]::new($_.CreationDate).ToUnixTimeSeconds()}} | ConvertTo-Json -Compress")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=40,
                                 stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            data = json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else []
        except (OSError, subprocess.SubprocessError, ValueError):
            return []
        for p in data if isinstance(data, list) else [data]:
            if isinstance(p, dict) and p.get("ProcessId") is not None:
                rows.append({"pid": int(p["ProcessId"]), "ppid": int(p.get("ParentProcessId") or 0), "name": _clean_name(p.get("Name")), "started": float(p.get("s") or 0),
                             "mb": round((p.get("WorkingSetSize") or 0) / 1048576.0), "cmd": p.get("CommandLine") or ""})
        return rows
    try:
        out = subprocess.run(["ps", "-eo", "pid=,ppid=,etimes=,rss=,comm=,args="], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    now = time.time()
    for line in out.splitlines():
        parts = line.split(None, 5)
        if len(parts) >= 5 and all(x.isdigit() for x in parts[:4]):
            rows.append({"pid": int(parts[0]), "ppid": int(parts[1]), "name": _clean_name(os.path.basename(parts[4])), "started": now - int(parts[2]),
                         "mb": round(int(parts[3]) / 1024.0), "cmd": parts[5] if len(parts) > 5 else ""})
    return rows


def _family(rows, roots):
    """The given pids plus everything they started, directly or not."""
    kids = {}
    for r in rows:
        kids.setdefault(r["ppid"], []).append(r["pid"])
    seen, stack = set(), list(roots)
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        stack.extend(kids.get(pid, []))
    return seen


def protected(rows, own_pid):
    """This app, what is above it (what started it), and the relay with everything it started: never listed."""
    by_pid = {r["pid"]: r for r in rows}
    safe, pid = set(), own_pid
    while pid in by_pid and pid not in safe:
        safe.add(pid)
        pid = by_pid[pid]["ppid"]
    roots = [r["pid"] for r in rows if PROTECT.search(r["cmd"])] + list(safe)
    return _family(rows, roots)


def find(rows=None, now=None, own_pid=None):
    """The leftovers, biggest memory first: [{pid, started, name, label, mb, hours, why, cmd}]."""
    rows = read_processes() if rows is None else rows
    now = time.time() if now is None else now
    alive = {r["pid"] for r in rows}
    safe = protected(rows, os.getpid() if own_pid is None else own_pid)
    out = []
    for r in rows:
        orphan = r["ppid"] not in alive or (not IS_WIN and r["ppid"] == 1)        # on Linux a forgotten program is handed to the first process
        if r["pid"] in safe or not orphan or not r["started"]:
            continue
        hours = (now - r["started"]) / 3600.0
        for label, name_ok, cmd_ok, min_hours, why in RULES:
            if name_ok(r["name"]) and cmd_ok(r["cmd"]) and hours >= min_hours:
                out.append({"pid": r["pid"], "started": round(r["started"]), "name": r["name"], "label": label, "mb": r["mb"], "hours": round(hours, 1), "why": why,
                            "cmd": r["cmd"][-160:]})
                break
    return sorted(out, key=lambda x: -x["mb"])


def scan():
    items = find()
    return {"items": items, "mb": sum(i["mb"] for i in items)}


def _end(pid):
    if IS_WIN:
        return subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, text=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).returncode == 0
    import signal
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def stop(chosen, rows=None, now=None, end=None):
    """Stop the chosen leftovers: [{pid, started}] as listed. Each is checked again first and skipped if it is no longer a leftover or is a different program now
    (the number was reused). Returns {"stopped": [...], "skipped": [...], "mb"}."""
    end = end or _end
    current = {(i["pid"], i["started"]): i for i in find(rows, now)}
    stopped, skipped, mb = [], [], 0
    for c in chosen if isinstance(chosen, list) else []:
        try:
            key = (int(c.get("pid")), int(c.get("started")))
        except (TypeError, ValueError, AttributeError):
            continue
        item = current.get(key)
        if not item:
            skipped.append({"pid": key[0], "why": "no longer a leftover"})
        elif end(item["pid"]):
            stopped.append({"pid": item["pid"], "name": item["name"]})
            mb += item["mb"]
        else:
            skipped.append({"pid": item["pid"], "why": "Windows would not let it be stopped"})
    return {"stopped": stopped, "skipped": skipped, "mb": mb}
