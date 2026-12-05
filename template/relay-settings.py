"""Relay settings: which model plays which role. Read by relay.sh before every agent call, so a change needs no restart.

  python relay-settings.py shell [file]      print shell assignments (S_*) for relay.sh; problems go to stderr as 'settings: ...'
  python relay-settings.py check [file]      print problems as JSON {"errors": [...], "warnings": [...]}; exit 2 on errors
  python relay-settings.py show  [file]      print the effective settings as JSON

File: relay.settings.json next to relay.sh (ignored by git). Missing, unreadable or invalid -> the built-in defaults, which are exactly
what the relay did before this file existed. Environment variables set in relay.sh (CLAUDE_MODEL, CODEX_MODEL, FALLBACKS, ...) still win.

Roles: dispatcher, builder, reviewer, cleaner. Dispatcher and reviewer can fall back to another installed tool.
Reviews must use a different model from every builder that worked on the current round, unless "solo": true (one AI does every role:
it then reviews its own work, the tests still run, and the review is marked solo).
"""
import json, os, pathlib, re, sys

PROVIDERS = ("claude", "codex", "copilot", "opencode")
SAFE = re.compile(r"^[A-Za-z0-9._/:@+-]{1,80}$")
DEFAULTS = {
    "roles": {
        "dispatcher": {"provider": "claude", "model": "claude-sonnet-5-5", "effort": "high"},
        "builder":    {"provider": "codex", "model": "auto", "effort": "auto"},   # auto = follow the task's RECOMMENDED_AI line
        "reviewer":   {"provider": "claude", "model": "claude-sonnet-5-5", "effort": "high"},
        "cleaner":    {"provider": "none"},
    },
    # solo = one AI plays every role, so the same model may review what it built. Off by default: a second AI catches what the first misses.
    "solo": False,
    # providerLimits: {"<ai>": {"allowedRoles": ["reviewer"]}}: the roles an AI may take. It is what the owner decided, not something the relay measured.
    "providerLimits": {},
    "fallbackBuilders": ["copilot", "opencode"],
    "fallbackRoles": {"dispatcher": ["codex", "copilot", "opencode"], "reviewer": ["copilot", "opencode", "codex"]},
    # serial = one task at a time. parallel = the dispatcher hands different tasks to different builders at the same time, each in its own worktree;
    # merging, testing and review still go one at a time. Only relay-files.sh projects support it.
    "mode": "serial",
    "parallel": {"workers": ["codex", "copilot", "opencode"]},
    # sideLanes: while ONE builder works a task, the other builders (the parallel workers) may take other tasks the dispatcher hands them, each in its own
    # worktree; they are merged, tested and reviewed one at a time after the main task. Only in parallel mode.
    #   mode "low-usage" (default): only when the main builder is at or above nearLimit, so the work goes on while it cannot.  "always": whenever a builder is idle.  "off".
    #   max: side lanes at most.  waitMinutes: how long a side lane may build (it is stopped after that).
    "sideLanes": {"mode": "low-usage", "max": 2, "waitMinutes": 60},
    # spareChores: while the main builder works, an AI that has nothing to do (not the main builder, not in a side lane) does one small job in an empty scratch folder
    # (it cannot change the project): a draft reply for an open GitHub issue (`gh` must be signed in; nothing is posted unless postComments is true) and a second
    # opinion on a rejected task (added to its notes). mode "on" or "off".  max: chores at the same time.  waitMinutes: how long one chore may take.
    "spareChores": {"mode": "on", "issues": True, "rejected": True, "postComments": False, "max": 1, "waitMinutes": 15},
    "fallbackMaxPerDay": 10,
    # memory and speed (#85, read by relay-memory.py): memoryFloorMB is kept free for the person's own programs (0 = no guard); laneMemoryMB is what one parallel lane needs
    # ("auto" = what the last lane runs measured, else 1500); godotTimeoutMinutes ends a Godot run (0 = no limit); lowPriority runs the relay and what it starts below normal priority.
    "memoryFloorMB": 3072,
    "laneMemoryMB": "auto",
    "godotTimeoutMinutes": 60,
    "lowPriority": True,
    # nearLimit: move to the next AI BEFORE one runs out. When Claude or Codex reports a usage window at or above this share (0.9 = 90%) that has not reset yet,
    # the relay tries the other AIs first and uses that one only when none of them can. 0 turns it off. Only what the tool itself reported is used.
    "nearLimit": 0.9,
    # run tunables (an environment variable of the same name in capitals still wins): automatic fix attempts after failed tests, reviews one task gets before it
    # comes to the person, rounds in a row without a new commit before the relay stops, and minutes to wait when no AI says when its limit resets.
    "maxRepairs": 2,
    "maxTaskRounds": 6,
    "maxStalls": 3,
    "waitOnLimitMinutes": 30,
    "models": {"copilot": "auto", "opencode": "opencode/deepseek-v4.1-flash-free", "advisor": "claude-opus-5-5"},
    "idleChores": ["backend", "digest"],
    "capabilities": {p: ["repository", "shell"] for p in PROVIDERS},
    "limits": {"callsPerTask": 24, "callsPerProviderDay": 100, "failuresPerTask": 3,
               "sameFailureLimit": 2, "timeoutSeconds": 5400, "idleWarningSeconds": 600},
    # who answers an AI's request for permission: the person ("ask") or an AI judge ("auto"). Secrets and uploads stay with the person unless autoSecrets is on.
    "approvals": {"mode": "ask", "autoSecrets": False, "judge": {"provider": "reviewer", "model": "auto", "effort": "auto"}},
}


def custom_providers(path):
    """Other AIs the person added (relay.providers.json next to the settings file): {id: spec}."""
    f = pathlib.Path(path).with_name("relay.providers.json")
    try: items = json.loads(f.read_text(encoding="utf-8-sig")).get("providers", [])
    except (OSError, ValueError, AttributeError): return {}
    return {x["id"]: x for x in items if isinstance(x, dict) and re.match(r"^[a-z0-9][a-z0-9-]{0,30}$", str(x.get("id", "")))}


def all_providers(path):
    return list(PROVIDERS) + [i for i in custom_providers(path) if i not in PROVIDERS]


def build_cmd(spec, model, effort):
    """The command line for a custom AI: bin + base args + model flag + effort flag (+ the prompt-file instruction). First element: STDIN or FILE."""
    args = [str(spec["bin"])] + [str(a) for a in spec.get("args", [])]
    if model and model != "auto": args += [str(a).replace("{model}", model) for a in spec.get("modelArgs", [])]
    if effort and effort != "auto": args += [str(a).replace("{effort}", effort) for a in spec.get("effortArgs", [])]
    mode = "FILE" if spec.get("promptMode") == "file" else "STDIN"
    if mode == "FILE": args += [str(a).replace("{promptfile}", "relay-fallback-prompt.txt") for a in spec.get("promptArgs", [])]
    return [mode] + args


def load(path):
    problems = {"errors": [], "warnings": []}
    cfg = json.loads(json.dumps(DEFAULTS))
    cfg["_custom"] = list(custom_providers(path))
    p = pathlib.Path(path)
    if not p.exists():
        return cfg, problems
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict): raise ValueError("top level must be an object")
    except (OSError, ValueError) as ex:
        problems["errors"].append(f"{p.name} unreadable ({ex}); using the built-in defaults")
        return cfg, problems
    for role, val in (raw.get("roles") or {}).items():
        if role not in cfg["roles"]:
            problems["warnings"].append(f"unknown role '{role}' ignored"); continue
        if isinstance(val, str): val = {"provider": val}
        if not isinstance(val, dict):
            problems["errors"].append(f"role {role}: must be an object"); continue
        cfg["roles"][role] = {**cfg["roles"][role], **val} if val.get("provider", cfg["roles"][role].get("provider")) == cfg["roles"][role].get("provider") else dict(val)
    for k in ("fallbackBuilders", "fallbackMaxPerDay", "idleChores", "nearLimit", "maxRepairs", "maxTaskRounds", "maxStalls", "waitOnLimitMinutes", "memoryFloorMB", "laneMemoryMB", "godotTimeoutMinutes", "lowPriority"):
        if k in raw: cfg[k] = raw[k]
    fallback_roles = raw.get("fallbackRoles")
    if isinstance(fallback_roles, dict):
        cfg["fallbackRoles"].update(fallback_roles)
    elif fallback_roles is not None:
        problems["errors"].append("fallbackRoles must be an object")
    if "providerLimits" in raw:
        if isinstance(raw["providerLimits"], dict): cfg["providerLimits"] = raw["providerLimits"]
        else: problems["errors"].append("providerLimits must be an object")
    if "solo" in raw:
        if isinstance(raw["solo"], bool): cfg["solo"] = raw["solo"]
        else: problems["errors"].append("solo must be true or false")
    if "mode" in raw: cfg["mode"] = raw["mode"]
    par = raw.get("parallel")
    if isinstance(par, dict): cfg["parallel"] = {**cfg["parallel"], **par}
    elif par is not None: problems["errors"].append("parallel must be an object")
    side = raw.get("sideLanes")
    if isinstance(side, dict): cfg["sideLanes"] = {**cfg["sideLanes"], **side}
    elif side is not None: problems["errors"].append("sideLanes must be an object")
    chores = raw.get("spareChores")
    if isinstance(chores, dict): cfg["spareChores"] = {**cfg["spareChores"], **chores}
    elif chores is not None: problems["errors"].append("spareChores must be an object")
    cfg["models"].update(raw.get("models") or {})
    for key in ("capabilities", "limits"):
        if key in raw:
            if isinstance(raw[key], dict): cfg[key].update(raw[key])
            else: problems["errors"].append(key + " must be an object")
    ap = raw.get("approvals")
    if isinstance(ap, dict):
        j = ap.get("judge") if isinstance(ap.get("judge"), dict) else {}
        cfg["approvals"] = {"mode": ap.get("mode", "ask"), "autoSecrets": bool(ap.get("autoSecrets", False)), "judge": {**cfg["approvals"]["judge"], **j}}
    return cfg, problems


def validate(cfg, problems):
    errs = problems["errors"]
    roles = cfg["roles"]
    for role, r in roles.items():
        prov = r.get("provider", "none")
        if prov == "none": continue
        custom = cfg.get("_custom", [])
        if prov not in PROVIDERS and prov not in custom:
            errs.append(f"role {role}: unknown provider '{prov}' (choose from {', '.join(list(PROVIDERS) + custom)} or none)")
            continue
        if prov in custom and not r.get("experimental"):
            errs.append(f"role {role}: {prov} is a custom AI that the relay cannot stop from using git (no deny list), so it needs \"experimental\": true")
        for key in ("model", "effort"):
            v = r.get(key)
            if v is not None and (not isinstance(v, str) or not SAFE.match(v)): errs.append(f"role {role}: {key} has characters that are not allowed")
    for role in ("dispatcher", "builder", "reviewer"):
        if roles[role].get("provider", "none") == "none": errs.append(f"role {role} cannot be none")
    b, rv = roles["builder"], roles["reviewer"]
    if b.get("provider") == rv.get("provider") and (b.get("model", "auto") == rv.get("model", "auto") or "auto" in (b.get("model"), rv.get("model"))):
        if cfg.get("solo") is True:
            problems["warnings"].append("solo mode: the same AI builds and reviews, so a mistake it makes can pass its own review. The tests still run and HUMAN gates stay yours.")
        else:
            errs.append("reviewer must be a different model from the builder (no self-review). To use one AI for everything, turn on solo mode.")
    fb = cfg["fallbackBuilders"]
    if not isinstance(fb, list) or any(x not in ["copilot", "opencode", "codex"] + cfg.get("_custom", []) for x in fb): errs.append("fallbackBuilders must be a list of copilot / opencode / codex / custom AIs")
    elif b.get("provider") in fb: problems["warnings"].append(f"builder {b.get('provider')} removed from its own fallback chain")
    if not isinstance(cfg["fallbackMaxPerDay"], int) or not 0 <= cfg["fallbackMaxPerDay"] <= 200: errs.append("fallbackMaxPerDay must be 0-200")
    for key, lo, hi in (("memoryFloorMB", 0, 65536), ("godotTimeoutMinutes", 0, 480)):
        v = cfg[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi: errs.append(f"{key} must be a number from {lo} to {hi}")
    lane = cfg["laneMemoryMB"]
    if lane != "auto" and (isinstance(lane, bool) or not isinstance(lane, (int, float)) or not 100 <= lane <= 65536): errs.append("laneMemoryMB must be auto or a number from 100 to 65536")
    if not isinstance(cfg["lowPriority"], bool): errs.append("lowPriority must be true or false")
    for key, lo, hi in (("maxRepairs", 0, 5), ("maxTaskRounds", 1, 20), ("maxStalls", 1, 10), ("waitOnLimitMinutes", 5, 480)):
        v = cfg[key]
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi: errs.append(f"{key} must be a whole number from {lo} to {hi}")
    nl = cfg["nearLimit"]
    if isinstance(nl, bool) or not isinstance(nl, (int, float)) or not (nl == 0 or 0.5 <= nl <= 0.99): errs.append("nearLimit must be 0 (off) or between 0.5 and 0.99")
    for role, backups in cfg["fallbackRoles"].items():
        if role not in ("dispatcher", "reviewer"):
            errs.append(f"fallbackRoles: unknown role '{role}'")
        if not isinstance(backups, list) or any(p not in PROVIDERS for p in backups):
            errs.append(f"fallbackRoles.{role} must list built-in providers")
        elif len(backups) != len(set(backups)):
            errs.append(f"fallbackRoles.{role} contains duplicate providers")
    limits = cfg.get("providerLimits") or {}
    for prov, lim in (limits.items() if isinstance(limits, dict) else []):
        if prov not in list(PROVIDERS) + cfg.get("_custom", []): errs.append("providerLimits: unknown AI '%s'" % prov); continue
        allowed = lim.get("allowedRoles") if isinstance(lim, dict) else None
        if allowed is None: continue
        if not isinstance(allowed, list) or any(a not in ("dispatcher", "builder", "reviewer", "cleaner") for a in allowed):
            errs.append("providerLimits.%s.allowedRoles must list dispatcher, builder, reviewer and/or cleaner" % prov)
        elif allowed:
            for role in ("dispatcher", "builder", "reviewer"):
                if roles[role].get("provider") == prov and role not in allowed:
                    errs.append("%s is limited to %s, so it cannot be the %s. Change the limit or pick another AI for this role." % (prov, ", ".join(allowed), role))
    if cfg["mode"] not in ("serial", "parallel"): errs.append("mode must be serial or parallel")
    elif cfg.get("solo") is True and cfg["mode"] == "parallel": errs.append("solo mode runs one task at a time: set the mode to serial (parallel needs two or more AIs)")
    workers = cfg["parallel"].get("workers")
    if not isinstance(workers, list) or any(w not in ("codex", "copilot", "opencode") for w in workers):
        errs.append("parallel.workers must list codex, copilot and opencode (Claude plans and reviews; it does not build in parallel)")
    elif len(workers) != len(set(workers)): errs.append("parallel.workers contains duplicate providers")
    chores = cfg["spareChores"]
    if chores.get("mode") not in ("off", "on"): errs.append("spareChores.mode must be off or on")
    for key in ("issues", "rejected", "postComments"):
        if not isinstance(chores.get(key), bool): errs.append("spareChores.%s must be true or false" % key)
    for key, low, high in (("max", 1, 3), ("waitMinutes", 5, 60)):
        v = chores.get(key)
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high: errs.append("spareChores.%s must be a whole number from %d to %d" % (key, low, high))
    side = cfg["sideLanes"]
    if side.get("mode") not in ("off", "low-usage", "always"): errs.append("sideLanes.mode must be off, low-usage or always")
    for key, low, high in (("max", 1, 3), ("waitMinutes", 5, 240)):
        v = side.get(key)
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high: errs.append("sideLanes.%s must be a whole number from %d to %d" % (key, low, high))
    for k, v in cfg["models"].items():
        if not isinstance(v, str) or not SAFE.match(v): errs.append(f"models.{k} has characters that are not allowed")
    for provider, capabilities in cfg["capabilities"].items():
        if provider not in list(PROVIDERS) + cfg.get("_custom", []): errs.append("capabilities: unknown provider " + provider)
        if not isinstance(capabilities, list) or any(not isinstance(c, str) or not SAFE.fullmatch(c) for c in capabilities):
            errs.append("capabilities." + provider + " must be a list of capability names")
    for key, value in cfg["limits"].items():
        if key not in DEFAULTS["limits"] or isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 86400:
            errs.append("limits." + key + " must be an integer from 1 to 86400")
    ap = cfg["approvals"]
    if ap["mode"] not in ("ask", "auto"): errs.append("approvals.mode must be ask or auto")
    jp = ap["judge"].get("provider", "reviewer")
    if jp != "reviewer" and jp not in list(PROVIDERS) + cfg.get("_custom", []): errs.append("approvals.judge.provider: unknown provider '%s'" % jp)
    for k in ("model", "effort"):
        v = ap["judge"].get(k, "auto")
        if not isinstance(v, str) or not SAFE.match(v): errs.append("approvals.judge." + k + " has characters that are not allowed")
    if not isinstance(cfg["idleChores"], list) or any(x not in ("backend", "digest") for x in cfg["idleChores"]): errs.append("idleChores may contain backend and digest")


def effective(path):
    cfg, problems = load(path)
    validate(cfg, problems)
    if problems["errors"]:
        good, _ = load(os.devnull)   # a bad file changes nothing: run on the defaults
        return good, problems, False
    cfg["fallbackBuilders"] = [x for x in cfg["fallbackBuilders"] if x != cfg["roles"]["builder"]["provider"]]
    return cfg, problems, True


def shell(path):
    cfg, problems, ok = effective(path)
    for e in problems["errors"]: print("settings: ERROR " + e + " -- using the defaults", file=sys.stderr)
    for w in problems["warnings"]: print("settings: " + w, file=sys.stderr)
    out = []
    for role in ("dispatcher", "builder", "reviewer", "cleaner"):
        r = cfg["roles"][role]
        for k in ("provider", "model", "effort"):
            out.append(f"S_{role.upper()}_{k.upper()}='{r.get(k, '')}'")
    out.append(f"S_FALLBACKS='{' '.join(cfg['fallbackBuilders'])}'")
    for role in ("dispatcher", "reviewer"):
        out.append(f"S_{role.upper()}_FALLBACKS='{' '.join(cfg['fallbackRoles'][role])}'")
    out.append(f"S_FALLBACK_MAX='{cfg['fallbackMaxPerDay']}'")
    out.append(f"S_NEAR_LIMIT='{cfg['nearLimit']}'")
    out.append(f"S_MAX_REPAIRS='{cfg['maxRepairs']}'")
    out.append(f"S_MAX_TASK_ROUNDS='{cfg['maxTaskRounds']}'")
    out.append(f"S_MAX_STALLS='{cfg['maxStalls']}'")
    out.append(f"S_WAIT_ON_LIMIT='{cfg['waitOnLimitMinutes'] * 60}'")
    out.append(f"S_MODE='{cfg['mode']}'")
    out.append(f"S_SOLO='{1 if cfg.get('solo') is True else 0}'")
    out.append(f"S_PARALLEL_WORKERS='{' '.join(cfg['parallel']['workers'])}'")
    out.append(f"S_SIDE_MODE='{cfg['sideLanes']['mode']}'")
    out.append(f"S_SIDE_MAX='{cfg['sideLanes']['max']}'")
    out.append(f"S_SIDE_WAIT='{cfg['sideLanes']['waitMinutes']}'")
    sc = cfg["spareChores"]
    out.append(f"S_CHORE_MODE='{sc['mode']}'")
    out.append(f"S_CHORE_ISSUES='{1 if sc['issues'] else 0}'")
    out.append(f"S_CHORE_REJECTED='{1 if sc['rejected'] else 0}'")
    out.append(f"S_CHORE_POST='{1 if sc['postComments'] else 0}'")
    out.append(f"S_CHORE_MAX='{sc['max']}'")
    out.append(f"S_CHORE_WAIT='{sc['waitMinutes']}'")
    out.append(f"S_COPILOT_MODEL='{cfg['models']['copilot']}'")
    out.append(f"S_OPENCODE_MODEL='{cfg['models']['opencode']}'")
    out.append(f"S_ADVISOR='{cfg['models']['advisor']}'")
    out.append(f"S_IDLE_CHORES='{' '.join(cfg['idleChores'])}'")
    ap = cfg["approvals"]; jd = ap["judge"]
    out.append(f"S_APPROVALS_MODE='{ap['mode']}'")
    out.append(f"S_APPROVALS_SECRETS='{1 if ap['autoSecrets'] else 0}'")
    out.append(f"S_JUDGE_PROVIDER='{'' if jd.get('provider', 'reviewer') == 'reviewer' else jd['provider']}'")
    out.append(f"S_JUDGE_MODEL='{jd.get('model', 'auto')}'")
    out.append(f"S_JUDGE_EFFORT='{jd.get('effort', 'auto')}'")
    out.append(f"S_VALID='{1 if ok else 0}'")
    out.append(f"S_AGENT_TIMEOUT='{cfg['limits']['timeoutSeconds']}'")
    print("\n".join(out))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    path = sys.argv[2] if len(sys.argv) > 2 else str(pathlib.Path(__file__).with_name("relay.settings.json"))
    if cmd == "shell": shell(path)
    elif cmd == "check":
        cfg, problems = load(path); validate(cfg, problems); print(json.dumps(problems)); sys.exit(2 if problems["errors"] else 0)
    elif cmd == "cmd":      # relay-settings.py cmd <provider> <model> <effort>  -> STDIN|FILE then one argument per line
        spec = custom_providers(path).get(sys.argv[3] if len(sys.argv) > 3 else "")
        if not spec: sys.exit(1)
        print(chr(10).join(build_cmd(spec, sys.argv[4] if len(sys.argv) > 4 else "", sys.argv[5] if len(sys.argv) > 5 else "")))
    elif cmd == "show":
        cfg, problems, ok = effective(path); print(json.dumps({"settings": cfg, "valid": ok, **problems}, indent=1))
    else: sys.exit("usage: relay-settings.py shell|check|show [file]")
