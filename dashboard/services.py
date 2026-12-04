"""Things a project needs running that may be stopped (Docker, the project's own containers), and a way to start them from the app.

Only fixed, built-in actions are run: the page sends a service id and nothing else, so it can never choose a command.
  docker      Docker itself. Windows: opens Docker Desktop. Linux: starts the Docker Desktop user service when there is one, otherwise says what to type
              (starting the system service needs your password, which this app never asks for).
  containers  The project's own compose file (`docker compose up -d`), shown only when the project has one. Needs Docker running first.
Starting takes a while, so a start is remembered as "starting" until the service really answers or about three minutes pass."""
import pathlib, subprocess, threading, time

import osops

IS_WIN = osops.IS_WIN
STARTING = {}                 # id -> when it was started
FAILED = {}                   # id -> why the last start did not work
LOCK = threading.Lock()
GIVE_UP = 180
COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")


def _docker_desktop():
    if not IS_WIN: return None
    return osops.glob_first([r"C:\Program Files\Docker\Docker\Docker Desktop.exe", r"C:\Program Files (x86)\Docker\Docker\Docker Desktop.exe"])


def _run(args, timeout=10, cwd=None):
    cli = osops.which("docker")
    if not cli: return None
    try: return osops.run(cli, args, timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError): return None


def docker_running():
    r = _run(["info", "--format", "{{.ServerVersion}}"], 10)
    return bool(r and r[0] == 0 and r[1].strip() and "error" not in r[1].lower())


def compose_file(project):
    if not project: return None
    for name in COMPOSE_FILES:
        f = pathlib.Path(project) / name
        if f.is_file(): return f
    return None


def containers_running(project):
    r = _run(["compose", "ps", "--status", "running", "-q"], 15, cwd=str(project))
    return bool(r and r[0] == 0 and r[1].strip())


def _finish(sid, running):
    with LOCK:
        if running: STARTING.pop(sid, None); FAILED.pop(sid, None)
        elif sid in STARTING and time.time() - STARTING[sid] > GIVE_UP:
            STARTING.pop(sid, None); FAILED[sid] = "It did not come up within three minutes. Open it yourself to see why."
        return sid in STARTING


def status(project=None):
    """One row per service that applies: {id, name, installed, running, starting, canLaunch, note}."""
    rows = []
    installed = bool(osops.which("docker") or _docker_desktop())
    running = installed and docker_running()
    starting = _finish("docker", running)
    note = FAILED.get("docker", "")
    if not installed: note = "Docker is not installed. Install it from the AI tools and sign-ins tab."
    rows.append({"id": "docker", "name": "Docker", "installed": installed, "running": running, "starting": starting,
                 "canLaunch": installed and not running and not starting, "note": note})
    cf = compose_file(project)
    if cf:
        up = running and containers_running(project)
        starting_c = _finish("containers", up)
        note = FAILED.get("containers", "")
        if not running and not starting_c: note = note or "Start Docker first."
        rows.append({"id": "containers", "name": "Project containers (" + cf.name + ")", "installed": True, "running": up, "starting": starting_c,
                     "canLaunch": running and not up and not starting_c, "note": note})
    return rows


def _start_docker():
    if IS_WIN:
        exe = _docker_desktop()
        if not exe: return False, "Docker Desktop was not found. Open it from the Start menu."
        subprocess.Popen([exe], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x00000008 | 0x00000200)
        return True, "Starting Docker Desktop. It can take a minute."
    systemctl = osops.which("systemctl")
    if systemctl:
        try:
            if osops.run(systemctl, ["--user", "cat", "docker-desktop"], 8)[0] == 0:
                osops.run(systemctl, ["--user", "start", "docker-desktop"], 30)
                return True, "Starting Docker Desktop. It can take a minute."
        except (OSError, subprocess.SubprocessError): pass
    return False, "Start Docker yourself with: sudo systemctl start docker (it needs your password)."


def _start_containers(project):
    def work():
        r = _run(["compose", "up", "-d"], 600, cwd=str(project))
        if not r or r[0] != 0:
            with LOCK: STARTING.pop("containers", None); FAILED["containers"] = ("docker compose said: " + (r[1].strip().splitlines() or ["it failed"])[-1])[:200] if r else "Docker could not be run."
    threading.Thread(target=work, daemon=True).start()
    return True, "Starting the project containers. The first start can download images."


def launch(sid, project=None):
    """Start one stopped service. Returns (ok, message). Unknown ids are refused."""
    if sid not in ("docker", "containers"): return False, "Unknown service."
    row = next((r for r in status(project) if r["id"] == sid), None)
    if row is None: return False, "This project has no such service."
    if row["running"]: return True, row["name"] + " is already running."
    if row["starting"]: return True, row["name"] + " is already starting."
    if not row["canLaunch"]: return False, row["note"] or "It cannot be started from here."
    with LOCK: FAILED.pop(sid, None); STARTING[sid] = time.time()
    try:
        ok, message = _start_docker() if sid == "docker" else _start_containers(project)
    except (OSError, subprocess.SubprocessError) as exc:
        ok, message = False, "It could not be started: " + str(exc)[:120]
    if not ok:
        with LOCK: STARTING.pop(sid, None); FAILED[sid] = message
    return ok, message
