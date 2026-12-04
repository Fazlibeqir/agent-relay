"""Launch the project itself from the app, and say what is missing first.

Only one thing is ever started here: the project's own Godot game, with the engine found on this computer. The page sends no command and no path; this
module finds the engine and the project folder itself. What the game needs is listed so the page can offer to turn each thing on (the engine's installer,
Docker, the project containers) through the same fixed actions the Launch card already uses.

  needs   godot       required: the engine that runs the game
          docker      recommended when the project has a compose file (the online part of the game)
          containers  recommended, same reason; needs Docker running first
"""
import os, pathlib, re, subprocess

import osops
import services

IS_WIN = osops.IS_WIN
PROCESS = {}                  # project folder -> the game process this app started
GAME_SUBDIRS = ("", "game")


def game_dir(project):
    """The folder that holds project.godot (the project folder itself, or its game/ folder), or None."""
    if not project: return None
    base = pathlib.Path(project)
    for sub in GAME_SUBDIRS:
        d = base / sub if sub else base
        if (d / "project.godot").is_file(): return d
    return None


def _game_build(path):
    """Prefer the window version of the engine to the console one (the console one keeps a black window open)."""
    p = pathlib.Path(path)
    name = p.name
    if "_console" in name:
        window = p.with_name(name.replace("_console", ""))
        if window.is_file(): return str(window)
    return str(p)


def _godot_from_command(command):
    """The engine path the project's own test command names (-Godot 'C:\\...\\Godot_v4.exe'), when it is a real engine file."""
    for m in re.finditer(r"""-Godot\s+(?:'([^']+)'|"([^"]+)"|(\S+))""", command or ""):
        found = m.group(1) or m.group(2) or m.group(3)
        if found and pathlib.Path(found).is_file() and pathlib.Path(found).name.lower().startswith("godot"): return _game_build(found)
    return None


def find_godot(test_command=""):
    env = os.environ.get("GODOT_BIN", "")
    if env and pathlib.Path(env).is_file() and pathlib.Path(env).name.lower().startswith("godot"): return _game_build(env)
    for name in ("godot", "godot4"):
        found = osops.which(name)
        if found: return found
    return _godot_from_command(test_command)


def running(project):
    proc = PROCESS.get(str(project))
    return bool(proc and proc.poll() is None)


def plan(project, test_command="", quick=False):
    """{available, name, running, needs: [...]}. quick skips the Docker checks (they can take several seconds)."""
    gd = game_dir(project)
    if gd is None: return {"available": False, "needs": []}
    out = {"available": True, "name": "this project", "dir": gd.name or ".", "running": running(project), "needs": []}
    if quick: return out
    engine = find_godot(test_command)
    out["needs"].append({"id": "godot", "name": "Godot engine", "required": True, "ok": bool(engine), "starting": False,
                         "fix": "" if engine else "install",
                         "note": "" if engine else "The engine that runs this project is not installed yet."})
    for row in services.status(project):
        ok = bool(row["running"])
        fix = "launch" if row.get("canLaunch") else ""
        note = row.get("note") or ("" if ok else "Stopped.")
        if row["id"] == "docker" and not row["installed"]: fix, note = "install", "Docker is not installed."
        out["needs"].append({"id": row["id"], "name": row["name"], "required": False, "ok": ok, "starting": bool(row["starting"]), "fix": fix, "note": note})
    return out


def launch(project, test_command=""):
    """Start the game. Returns (ok, message). Refuses when the engine or the project is missing."""
    gd = game_dir(project)
    if gd is None: return False, "This project has nothing to launch."
    if running(project): return True, "It is already running."
    engine = find_godot(test_command)
    if not engine: return False, "The engine that runs this project is not installed yet."
    kwargs = {"creationflags": 0x00000008 | 0x00000200} if IS_WIN else {"start_new_session": True}
    try:
        PROCESS[str(project)] = subprocess.Popen([engine, "--path", str(gd)], cwd=str(gd), stdin=subprocess.DEVNULL,
                                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, "It could not be started: " + str(exc)[:120]
    return True, "Launching."
