"""More than one account for Claude Code or Codex.

Your usual signed-in account stays the "main" one. An extra account is a folder of its own that holds only that account's login: Claude Code reads
its login from CLAUDE_CONFIG_DIR and Codex from CODEX_HOME, so starting the tool with another folder is all it takes. This app never reads, copies
or stores a login: it creates the folder, opens the tool's own sign-in in a terminal with that folder, and asks the tool whether it is signed in
(only the yes or no is kept, never an email or a name).

The list is accounts.json in the app's settings folder. The relay reads the same file (template/relay-accounts.py) to choose, call by call, which
account to use: main first, the next account when one is waiting for a limit or is near it, and another AI only when every account of the tool is.

Be aware: each provider has its own terms about accounts. This is meant for accounts that are really yours (for example a personal and a work one), each on
its own plan. Check that your plan's terms allow it before you rely on it."""
import json, os, pathlib, re, shutil, subprocess, tempfile, threading, time

import appapi
import osops

FILE = appapi.APPDATA / "accounts.json"
ROOT = appapi.APPDATA / "accounts"
TOOLS = {
    "claude": {"name": "Claude Code", "env": "CLAUDE_CONFIG_DIR", "login": ["auth", "login"], "status": ["auth", "status"]},
    "codex": {"name": "Codex", "env": "CODEX_HOME", "login": ["login"], "status": ["login", "status"]},
}
MAX_EXTRA = 5
LOCK = threading.Lock()
CACHE = {}                        # (tool, id) -> (when, signed in)


def _empty():
    return {"useMain": {"claude": True, "codex": True}, "claude": [], "codex": []}


def load():
    try: data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError): return _empty()
    if not isinstance(data, dict): return _empty()
    out = _empty()
    if isinstance(data.get("useMain"), dict):
        for tool in TOOLS: out["useMain"][tool] = data["useMain"].get(tool, True) is not False
    for tool in TOOLS:
        items = data.get(tool)
        if isinstance(items, list):
            out[tool] = [i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str) and isinstance(i.get("dir"), str) and isinstance(i.get("label"), str)]
    return out


def _save(data):
    """Write the whole file next to itself and swap it in, so the relay never reads half of it."""
    FILE.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".accounts-", suffix=".tmp", dir=str(FILE.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as fh: json.dump(data, fh, indent=1)
        os.replace(temporary, FILE)
    except Exception:
        try: os.unlink(temporary)
        except OSError: pass
        raise


def _slug(label):
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:24] or "account"


def _inside_root(folder):
    try: pathlib.Path(folder).resolve().relative_to(ROOT.resolve()); return True
    except (OSError, ValueError): return False


def _tool_path(tool):
    found = osops.which(tool)
    if found or not osops.IS_WIN: return found
    if tool == "claude": return osops.glob_first([str(appapi.HOME / ".local/bin/claude.exe")])
    return osops.glob_first([r"C:\Program Files\WindowsApps\OpenAI.Codex_*\app\resources\codex.exe"])


def _check(tool, folder):
    """True / False / None (cannot tell). Runs the tool's own status command against that account's folder."""
    found = _tool_path(tool)
    if not found: return None
    env = dict(os.environ)
    if folder: env[TOOLS[tool]["env"]] = folder
    cmd = (["cmd.exe", "/c", found] if osops.IS_WIN and found.lower().endswith((".cmd", ".bat")) else [found]) + TOOLS[tool]["status"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, env=env,
                           creationflags=osops.NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError): return None
    out = (r.stdout or "") + (r.stderr or "")
    if tool == "claude":
        try: return bool(json.loads(out[out.index("{"):out.rindex("}") + 1]).get("loggedIn"))
        except ValueError: return None
    return r.returncode == 0 and "logged in" in out.lower() and "not logged in" not in out.lower()


def signed_in(tool, item_id, folder, fresh=False):
    key = (tool, item_id)
    with LOCK: hit = CACHE.get(key)
    if hit and not fresh and time.time() - hit[0] < 60: return hit[1]
    value = _check(tool, folder)
    with LOCK: CACHE[key] = (time.time(), value)
    return value


def listing(check=True, fresh=False):
    """{claude: [...], codex: [...]} with the main account first. Each row: {id, label, main, enabled, signedIn}."""
    data = load()
    out = {}
    for tool in TOOLS:
        rows = [{"id": "-", "label": "Main account", "main": True, "enabled": data["useMain"][tool], "signedIn": signed_in(tool, "-", "", fresh) if check else None}]
        for item in data[tool]:
            rows.append({"id": item["id"], "label": item["label"], "main": False, "enabled": item.get("enabled") is not False,
                         "signedIn": signed_in(tool, item["id"], item["dir"], fresh) if check and os.path.isdir(item["dir"]) else None})
        out[tool] = rows
    return out


def add(tool, label):
    """Create the folder for a new account and list it. Returns the row, or raises ValueError with a sentence for the person."""
    if tool not in TOOLS: raise ValueError("Choose Claude Code or Codex.")
    label = " ".join(str(label or "").split())
    if not 1 <= len(label) <= 40: raise ValueError("Give the account a short name, like Work or Second.")
    with LOCK:
        data = load()
        if len(data[tool]) >= MAX_EXTRA: raise ValueError("That is the most extra accounts (%d) for one tool." % MAX_EXTRA)
        if label.lower() in {i["label"].lower() for i in data[tool]} | {"main", "main account"}: raise ValueError("An account with that name already exists.")
        taken = {i["id"] for i in data[tool]}
        base = _slug(label); ident, n = base, 2
        while ident in taken: ident = "%s-%d" % (base, n); n += 1
        folder = ROOT / ("%s-%s" % (tool, ident))
        folder.mkdir(parents=True, exist_ok=True)
        data[tool].append({"id": ident, "label": label, "dir": str(folder), "enabled": True})
        _save(data)
    return {"id": ident, "label": label, "main": False, "enabled": True, "signedIn": False}


def sign_in(tool, item_id):
    """Open the tool's own sign-in in a terminal, pointed at that account's folder. Returns (ok, message)."""
    if tool not in TOOLS: return False, "Choose Claude Code or Codex."
    item = next((i for i in load()[tool] if i["id"] == item_id), None)
    if item is None: return False, "That account is not in the list."
    found = _tool_path(tool)
    if not found: return False, TOOLS[tool]["name"] + " is not installed yet. Install it first (AI tools and sign-ins)."
    folder = pathlib.Path(item["dir"]); folder.mkdir(parents=True, exist_ok=True)
    var = TOOLS[tool]["env"]
    run = " ".join(osops.quote(a) for a in [found] + TOOLS[tool]["login"])
    line = ("set %s=%s&& %s" % (var, folder, run)) if osops.IS_WIN else ("%s=%s %s" % (var, osops.quote(folder), run))
    with LOCK: CACHE.pop((tool, item_id), None)
    ok, message = osops.open_terminal_keep_shell("Sign in - %s (%s)" % (TOOLS[tool]["name"], item["label"]), line)
    return ok, ("A terminal opens: follow the sign-in steps in your browser. Sign in with the account you want to add as \"%s\"." % item["label"]) if ok else message


def set_enabled(tool, item_id, enabled):
    if tool not in TOOLS: raise ValueError("Choose Claude Code or Codex.")
    with LOCK:
        data = load()
        if item_id == "-": data["useMain"][tool] = bool(enabled)
        else:
            item = next((i for i in data[tool] if i["id"] == item_id), None)
            if item is None: raise ValueError("That account is not in the list.")
            item["enabled"] = bool(enabled)
        _save(data)


def remove(tool, item_id):
    """Take an extra account out of the list and delete its login folder (only a folder this app made inside its own accounts folder)."""
    if tool not in TOOLS: raise ValueError("Choose Claude Code or Codex.")
    if item_id == "-": raise ValueError("The main account is not removed here. Sign out of it in the tool itself.")
    with LOCK:
        data = load()
        item = next((i for i in data[tool] if i["id"] == item_id), None)
        if item is None: raise ValueError("That account is not in the list.")
        data[tool] = [i for i in data[tool] if i["id"] != item_id]
        _save(data)
        CACHE.pop((tool, item_id), None)
    if _inside_root(item["dir"]): shutil.rmtree(item["dir"], ignore_errors=True)
