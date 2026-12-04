"""Usage the AI tools report about themselves, so the relay can move to another AI BEFORE one runs out (nearLimit in relay.settings.json).

  python relay-usage.py record claude            read a `claude -p --output-format stream-json` log on stdin; keep the usage windows it reports
  python relay-usage.py record codex [--since N] [--home DIR]   read the newest Codex session log (modified at or after epoch N; DIR is another account's CODEX_HOME); keep its usage windows
                                                 (an account key like claude@work or codex@second keeps that account's own reading: relay-usage-claude@work.json)
  python relay-usage.py near <provider> [0.9]    exit 0 and say why when a window of the provider is at or above the threshold and has not reset yet; 1 otherwise
  python relay-usage.py show                     JSON of everything kept

What is kept is only what the tool itself printed: Claude's `rate_limit_event` (utilization 0..1 per window, with its reset time) and Codex's
`token_count` event (used_percent 0..100 per window). Nothing is estimated and nothing is invented: a provider that reports nothing (Copilot, opencode,
custom AIs) is never treated as near its limit. Files: relay-usage-<provider>.json in the project folder (never committed: relay-* files are excluded)."""
import json, os, pathlib, re, sys, time

PROVIDERS = ("claude", "codex")
TAIL_BYTES = 1_500_000


def usage_file(provider, root=None):
    return pathlib.Path(root or os.getcwd()) / ("relay-usage-%s.json" % provider)


def windows_from_claude(lines):
    """Windows from the LAST rate_limit_event in the stream: [{name, used (0..1), resetsAt}]."""
    found = None
    for line in lines:
        line = line.strip()
        if not line.startswith("{") or "rate_limit_event" not in line: continue
        try: ev = json.loads(line)
        except ValueError: continue
        if ev.get("type") != "rate_limit_event": continue
        info = ev.get("rate_limit_info") or {}
        wins = []
        for name, w in (info.get("unifiedWindows") or {}).items():
            if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
                wins.append({"name": name, "used": float(w["utilization"]), "resetsAt": int(w.get("resetsAt") or 0)})
        if not wins and isinstance(info.get("utilization"), (int, float)):
            wins.append({"name": str(info.get("rateLimitType") or "limit"), "used": float(info["utilization"]), "resetsAt": int(info.get("resetsAt") or 0)})
        if wins: found = wins
    return found


def windows_from_codex(lines):
    """Windows from the LAST token_count event that carries rate_limits: primary and secondary, used_percent 0..100 -> 0..1."""
    found = None
    for line in lines:
        if "rate_limits" not in line or "token_count" not in line: continue
        try: ev = json.loads(line)
        except ValueError: continue
        rl = ((ev.get("payload") or {}).get("rate_limits")) or {}
        wins = []
        for key in ("primary", "secondary"):
            w = rl.get(key)
            if isinstance(w, dict) and isinstance(w.get("used_percent"), (int, float)):
                minutes = int(w.get("window_minutes") or 0)
                name = "five_hour" if minutes and minutes <= 360 else "seven_day" if minutes >= 7200 else (key if not minutes else "%dm" % minutes)
                wins.append({"name": name, "used": float(w["used_percent"]) / 100.0, "resetsAt": int(w.get("resets_at") or 0)})
        if wins: found = wins
    return found


def newest_codex_log(since=0, home=None):
    base = pathlib.Path(home or os.environ.get("CODEX_HOME") or (pathlib.Path.home() / ".codex")) / "sessions"
    best, best_m = None, 0
    try:
        for p in base.rglob("rollout-*.jsonl"):
            m = p.stat().st_mtime
            if m >= since and m > best_m: best, best_m = p, m
    except OSError: return None
    return best


def tail_lines(path):
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END); size = fh.tell(); fh.seek(max(0, size - TAIL_BYTES))
        data = fh.read()
    return data.decode("utf-8", errors="replace").splitlines()


def save(provider, windows, root=None, now=None):
    """Keep the newest reading of every window by name; a window the new reading leaves out is kept until it resets (an event may report only one window)."""
    now = now or time.time()
    merged = {w["name"]: w for w in windows}
    for w in (load(provider, root) or {}).get("windows", []):
        if w.get("name") not in merged and w.get("resetsAt", 0) > now: merged[w["name"]] = w
    usage_file(provider, root).write_text(json.dumps({"at": int(now), "windows": list(merged.values())}), encoding="utf-8")


def load(provider, root=None):
    try: return json.loads(usage_file(provider, root).read_text(encoding="utf-8"))
    except (OSError, ValueError): return None


def near(provider, threshold, root=None, now=None):
    """(True, why) when a window that has not reset yet is at or above the threshold. Unknown means not near."""
    data = load(provider, root)
    if not data or not threshold or threshold <= 0: return False, ""
    now = now or time.time()
    worst = None
    for w in data.get("windows", []):
        if w.get("resetsAt", 0) and w["resetsAt"] <= now: continue          # that window has reset since the reading
        if w.get("used", 0) >= threshold and (worst is None or w["used"] > worst["used"]): worst = w
    if not worst: return False, ""
    when = time.strftime("%a %H:%M", time.localtime(worst["resetsAt"])) if worst.get("resetsAt") else "later"
    return True, "%s %s usage is %d%% (limit window resets %s)" % (provider, worst["name"].replace("_", " "), round(worst["used"] * 100), when)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "record" and len(argv) > 2 and re.fullmatch(r"(claude|codex)(@[A-Za-z0-9_-]{1,40})?", argv[2]):
        if argv[2].split("@")[0] == "claude":
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
            wins = windows_from_claude(sys.stdin.read().splitlines())
        else:
            since = float(argv[argv.index("--since") + 1]) - 60 if "--since" in argv else 0
            home = argv[argv.index("--home") + 1] if "--home" in argv and argv.index("--home") + 1 < len(argv) else None
            p = newest_codex_log(since, home)
            wins = windows_from_codex(tail_lines(p)) if p else None
        if wins: save(argv[2], wins)
        return 0
    if cmd == "near" and len(argv) > 2:
        try: threshold = float(argv[3]) if len(argv) > 3 else float(os.environ.get("RELAY_NEAR_LIMIT", "0.9"))
        except ValueError: threshold = 0.9
        hit, why = near(argv[2], threshold)
        if hit: print(why); return 0
        return 1
    if cmd == "show":
        print(json.dumps({p: load(p) for p in PROVIDERS})); return 0
    print(__doc__, file=sys.stderr); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
