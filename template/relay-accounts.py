"""More than one account for Claude Code or Codex: which one the next call uses.

The app keeps the list in accounts.json (next to roles in the app's own settings folder; RELAY_ACCOUNTS_FILE overrides the place). Your normal,
already-signed-in account is "main" and is always the first choice; each extra account is a folder of its own that holds that account's login
(CLAUDE_CONFIG_DIR for Claude Code, CODEX_HOME for Codex). Nothing here reads or copies a login: the tool itself is simply started with the
other folder.

  python relay-accounts.py pick <tool>            print "<id>\\t<label>\\t<VAR=folder>" for the account to use now ("-" for main, VAR empty); exit 1 when none can take a call
  python relay-accounts.py ready <tool>           exit 0 when some account of the tool is not waiting for a limit to reset
  python relay-accounts.py near <tool> [0.9]      exit 0 and say why when EVERY account of the tool is near its limit (one with room means the relay can keep going)
  python relay-accounts.py count <tool>           how many accounts the relay may use for the tool

The order: main first, then the extra accounts in the order they were added. An account is skipped while it waits for a limit (the same
relay-provider-<tool>[@<id>].limit files the relay already writes; main keeps the old file name) and, when there is a choice, while its own reported usage
is at or above nearLimit. If every account is near but some can still run, the first of those is used: near a limit is a reason to prefer another, not to stop.
Only claude and codex have accounts. Any other tool, a missing file or a damaged file means "main only", exactly as before."""
import importlib.util, json, os, pathlib, sys, time

ENV = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}


def accounts_file():
    given = os.environ.get("RELAY_ACCOUNTS_FILE")
    if given: return pathlib.Path(given)
    if os.name == "nt" and os.environ.get("APPDATA"): base = pathlib.Path(os.environ["APPDATA"])
    else: base = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or (pathlib.Path.home() / ".config"))
    return base / "AgentRelay" / "accounts.json"


def load(path=None):
    try:
        data = json.loads((path or accounts_file()).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def usable(tool, data=None):
    """[{id, label, env, key}] in the order they are tried. key is what usage and limit files are named after."""
    if tool not in ENV: return [{"id": "-", "label": "Main", "env": "", "key": tool}]
    data = load() if data is None else data
    out = []
    if (data.get("useMain") or {}).get(tool, True) is not False:
        out.append({"id": "-", "label": "Main", "env": "", "key": tool})
    for item in data.get(tool) or []:
        if not isinstance(item, dict) or item.get("enabled") is False: continue
        ident, folder = item.get("id"), item.get("dir")
        if not isinstance(ident, str) or not ident.replace("-", "").replace("_", "").isalnum() or not isinstance(folder, str) or not folder: continue
        if not os.path.isdir(folder): continue                                   # a folder that is gone cannot be signed in
        label = " ".join(str(item.get("label") or ident).split())[:40] or ident
        out.append({"id": ident, "label": label, "env": "%s=%s" % (ENV[tool], folder), "key": "%s@%s" % (tool, ident)})
    return out or [{"id": "-", "label": "Main", "env": "", "key": tool}]        # nothing usable listed: the relay behaves as it did before


def waiting(key, now=None):
    """True while a limit the tool reported for this account has not reset yet."""
    try: until = int(pathlib.Path("relay-provider-%s.limit" % key).read_text().strip())
    except (OSError, ValueError): return False
    return until > (now or time.time())


def usage_module():
    here = pathlib.Path(__file__).resolve().parent / "relay-usage.py"
    if not here.is_file(): return None
    spec = importlib.util.spec_from_file_location("relay_usage", here)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def near_why(key, threshold, usage):
    if usage is None: return ""
    hit, why = usage.near(key, threshold)
    return why if hit else ""


def threshold_from(argv, at):
    try: return float(argv[at]) if len(argv) > at else float(os.environ.get("RELAY_NEAR_LIMIT", "0.9"))
    except ValueError: return 0.9


def pick(tool, threshold, now=None, data=None, usage=None):
    candidates = [a for a in usable(tool, data) if not waiting(a["key"], now)]
    if not candidates: return None
    for a in candidates:
        if not near_why(a["key"], threshold, usage): return a
    return candidates[0]


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    tool = argv[2] if len(argv) > 2 else ""
    if cmd == "count": print(len(usable(tool))); return 0
    if cmd == "ready": return 0 if any(not waiting(a["key"]) for a in usable(tool)) else 1
    if cmd == "near":
        threshold = threshold_from(argv, 3)
        accounts = usable(tool)
        if not accounts or threshold <= 0: return 1
        usage = usage_module()
        reasons = [near_why(a["key"], threshold, usage) for a in accounts]
        if all(reasons):
            print(reasons[0] + ("; the other accounts are near their limits too" if len(reasons) > 1 else "")); return 0
        return 1
    if cmd == "pick":
        chosen = pick(tool, threshold_from(argv, 3), usage=usage_module())
        if chosen is None: return 1
        print("%s\t%s\t%s" % (chosen["id"], chosen["label"], chosen["env"])); return 0
    print(__doc__, file=sys.stderr); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
