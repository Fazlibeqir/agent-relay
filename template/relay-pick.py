"""Task picker for projects whose tasks are markdown files (tasks/T00.md, tasks/T01.md, ...), as the planner writes them. No AI, no tokens.

  python relay-pick.py pick [repo]              choose the next task, write CURRENT_TASK.md (or NO_TASKS), print the task id
  python relay-pick.py done T00 [repo]          exit 0 when that task is Done (all gates ticked), 1 otherwise
  python relay-pick.py list [repo]              print every task with its state
  python relay-pick.py guard <task.md> <backup> restore any HUMAN gate that is ticked now but was not in the backup; print what was restored
  python relay-pick.py sync <task.md>          recalculate status and percentage from acceptance gates

Task file shape (the planner writes it):
  # T01 - Title
  Status: Not started | Completion: 0% (0/3 gates)
  - [ ] AUTO: something a command proves
  - [ ] HUMAN: something the person tries
Rules: explicit owner priorities come first, then unfinished started tasks, then untouched tasks in id order. A task waits for the person only after
its AUTO gates pass and its current review has footage. Missing clips remain automatic work. Genuine NEEDS OWNER blockers are skipped.
"""
import functools, hashlib, json, math, pathlib, re, subprocess, sys

GATE = re.compile(r"^\s*-\s*\[( |x|X)\]\s*(.*)$")
HUMAN = re.compile(r"^\**\s*(human|owner)\b", re.I)
SIGNOFF_FLAG = re.compile(r"human\s+(signoff required|signed off)\b", re.I)


def task_progress(text, reported=False):
    lines = text.splitlines()
    header = []
    for line in lines:
        if line.startswith("## "): break
        header.append(line.replace("**", ""))
    status = next((line.strip() for line in header if re.match(r"\s*Status:", line, re.I)), "")
    gates, required, signed = [], False, False
    for index, line in enumerate(lines):
        match = GATE.match(line)
        if not match: continue
        body = match[2].replace("**", "").strip()
        flag = SIGNOFF_FLAG.match(body)
        if flag:
            if index < len(header):
                if flag[1].lower() == "signoff required": required = match[1] != " "
                else: signed = match[1] != " "
            continue
        gates.append((match[1] != " ", bool(HUMAN.match(body))))
    if required: gates.append((signed, True))
    done = sum(closed for closed, human in gates)
    auto_open = sum(not closed for closed, human in gates if not human)
    human_open = sum(not closed for closed, human in gates if human)
    state = "done" if gates and done == len(gates) else "owner" if gates and not auto_open else "todo"
    completion = min(99 if done < len(gates) else 100, round(100 * done / len(gates))) if gates else None
    source = "gates" if gates else "unknown"
    warning = ""
    if reported:
        percent = re.search(r"Completion:\s*([^\s%]+)\s*%", "\n".join(header), re.I)
        percent = percent or re.search(r"\b(\d+(?:\.\d+)?)\s*%", status)
        if percent:
            try:
                value = float(percent[1])
                if not math.isfinite(value) or not 0 <= value <= 100: raise ValueError()
                completion = int(value) if value.is_integer() else value
                source = "reported"
            except ValueError:
                completion, source = None, "unknown"
                warning = "The task's recorded percentage is invalid."
        elif re.match(r"Status:\s*Done\b", status, re.I):
            completion, source = 100, "reported_status"
        if source.startswith("reported"):
            recorded_done = bool(re.match(r"Status:\s*Done\b", status, re.I))
            state = "done" if recorded_done and completion == 100 else "todo"
            if re.search(r"Status:\s*(Waiting for you|Needs? (?:your )?review)", status, re.I): state = "owner"
            if required and not signed and recorded_done:
                state = "owner"
                if completion == 100:
                    completion, source = None, "unknown"
                    warning = "100% was recorded, but required human sign-off is still open."
        elif source == "unknown": state = "todo"
    return {"status": status, "state": state, "completion": completion, "progressSource": source,
            "progressWarning": warning, "gates": len(gates), "gatesDone": done,
            "open_auto": auto_open, "open_human": human_open}


def sync_status(taskfile):
    path = pathlib.Path(taskfile)
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    progress = task_progress(text)
    if not progress["gates"]: return progress
    label = {"done": "Done", "owner": "Waiting for you", "todo": "In progress"}[progress["state"]]
    status = f"Status: {label} | Completion: {progress['completion']}% ({progress['gatesDone']}/{progress['gates']} gates)"
    lines = text.splitlines()
    previous = progress["status"]
    index = next((i for i, line in enumerate(lines) if line.replace("**", "").strip() == previous), None) if previous else None
    if index is None: lines.insert(1, status)
    else: lines[index] = status
    updated = "\n".join(lines) + "\n"
    if updated != text: path.write_text(updated, encoding="utf-8", newline="\n")
    progress["status"] = status
    return progress


def key(name):
    m = re.match(r"T(\d+)([a-z]?)", name)
    return (int(m.group(1)), m.group(2)) if m else (10 ** 9, name)


def runtime_state(repo):
    try:
        state = json.loads((pathlib.Path(repo) / ".relay/state.json").read_text(encoding="utf-8-sig"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


@functools.lru_cache(maxsize=128)
def clip_digest(path, size, modified, changed):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def review_clip(repo, task, state):
    """Only footage attached to the current review and unchanged on disk is ready."""
    history = state.get("reviews", {}).get(task, [])
    review = history[-1] if history else None
    if not review or review.get("status") != "pending": return None
    root = pathlib.Path(repo).resolve()
    path = root / "tasks" / (task + ".md")
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() != review.get("taskHash"): return None
    except OSError:
        return None
    for item in state.get("artifacts", {}).get(task, []):
        if item.get("reviewId") != review["id"] or item.get("head") != review.get("build"): continue
        path = (root / item.get("path", "")).resolve()
        try:
            path.relative_to(root)
            stat = path.stat()
            if path.suffix.lower() in (".mp4", ".webm") and path.is_file() and 0 < stat.st_size <= 45 * 1024 * 1024 and clip_digest(str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) == item.get("sha256"):
                return item
        except (OSError, ValueError):
            continue
    return None


def scheduling(task, state):
    started = bool(task.get("parallelFailures") or task.get("completion") or re.search(r"Status:\s*In progress", task.get("status", ""), re.I))
    started = started or any(call.get("task") == task["id"] and call.get("role") == "builder" for call in state.get("calls", []))
    return (not started, key(task["id"]))


def eligible(task):
    return task["state"] == "todo" or task.get("capturePending", False)


def parallel_failures(repo, task):
    try: return max(0, int((pathlib.Path(repo) / ".relay/lane-fails" / task).read_text().strip()))
    except (OSError, ValueError): return 0


def load(repo):
    tasks = []
    state = runtime_state(repo)
    for f in sorted((repo / "tasks").glob("T*.md"), key=lambda p: key(p.stem)):
        text = f.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        title = lines[0].lstrip("# ").strip() if lines else f.stem
        progress = task_progress(text)
        rec = ""
        for l in lines[:12]:
            m = re.match(r"(?i)^recommended ai:\s*(.*)$", l.strip())
            if m: rec = m.group(1)
        capture_pending = progress["state"] == "owner" and not review_clip(repo, f.stem, state)
        tasks.append({"id": f.stem, "file": f, "title": title, "text": text, "rec": rec, **progress,
                      "capturePending": capture_pending, "parallelFailures": parallel_failures(repo, f.stem)})
    return tasks


def waiting_lanes(repo):
    """Tasks whose parallel lane is recorded as finished or waiting for the person's decision (.relay/lanes): merged or decided first, never built a second time."""
    found = set()
    for path in (pathlib.Path(repo) / ".relay" / "lanes").glob("T*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if record.get("stage") in ("built", "integrating") or (record.get("decision") or {}).get("needed"):
            found.add(path.stem)
    return found


def parked(repo):
    q = repo / "PLAYTEST_QUEUE.md"
    ids = waiting_lanes(repo)
    if q.exists():
        for l in q.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^(T\d+[a-z]?)\b.*NEEDS OWNER", l)
            if m and not re.search(r"NEEDS OWNER:\s*(?:parallel build failed twice|still open after \d+ rounds|failed reviews?:?\s*\d)", l, re.I): ids.add(m.group(1))
    return ids


TRIED_LIMIT = 6
NOT_FAILED = ("approv", "pend", "supers", "accept")


def tried_and_failed(state, task_id):
    """What was already tried on this task and did not work, so the next builder does not walk into the same dead end: every earlier review that asked for changes
    (the newest review is listed separately under "review") and AI calls that ended in an error or a timeout. Newest last, at most TRIED_LIMIT."""
    out = []
    history = state.get("reviews", {}).get(task_id, [])
    for review in history[:-1]:
        note = " ".join(str(review.get("feedback") or review.get("toTry") or "").split())
        status = str(review.get("status", "")).lower()
        if note and not status.startswith(NOT_FAILED):
            out.append("Review %s (build %s) was not accepted: %s" % (review.get("number", "?"), str(review.get("build") or "?")[:10], note[:300]))
    counts = {}
    for call in state.get("calls", []):
        if call.get("task") == task_id and call.get("outcome") in ("error", "timeout"):
            key = (call.get("provider", "?"), call.get("role", "?"), call["outcome"])
            counts[key] = counts.get(key, 0) + 1
    for (provider, role, outcome), n in counts.items():
        out.append("%s as %s ended in %s %d time%s" % (provider, role, outcome, n, "" if n == 1 else "s"))
    return out[-TRIED_LIMIT:]


BRIEF_VERSION = 2
CONSTRAINT_HEADING = re.compile(r"^#{2,4}\s*(constraints?|rules|out of scope|non-goals?|do not|must not)\b", re.I)


def relative(repo, value):
    """A path as the brief stores it: relative to the project with forward slashes, so another checkout can use it. A path outside the project keeps only its name."""
    if not value: return None
    text = str(value).replace("\\", "/")
    for base in {str(pathlib.Path(repo)), str(pathlib.Path(repo).resolve())}:
        root = base.replace(chr(92), "/").rstrip("/") + "/"
        if text.lower().startswith(root.lower()): return text[len(root):]
    return text.rsplit("/", 1)[-1] if re.match(r"^([A-Za-z]:)?/", text) else text


def open_gates(text, limit=10):
    """The automatic checks still open: the work that remains."""
    out = []
    for line in text.splitlines():
        match = GATE.match(line)
        body = match[2].replace("**", "").strip() if match else ""
        if match and match[1] == " " and not HUMAN.match(body): out.append(body[:160])
    return out[:limit]


def constraints(text, limit=8):
    """The bullet lines under a Constraints / Rules / Out of scope heading of the task file."""
    out, inside = [], False
    for line in text.splitlines():
        if line.startswith("#"): inside = bool(CONSTRAINT_HEADING.match(line)); continue
        if inside and re.match(r"^\s*[-*]\s+\S", line) and not GATE.match(line): out.append(re.sub(r"^\s*[-*]\s+", "", line).strip()[:200])
    return out[:limit]


def head_commit(repo):
    try:
        out = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def prior_brief(repo, task_id):
    try:
        data = json.loads((pathlib.Path(repo) / ".relay/handoffs" / (task_id + ".json")).read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def evidence_state(repo, task, state, prior, commit, task_hash):
    """The tests' evidence for this task and whether it still fits: stale when the build moved on or the task file changed since it was recorded."""
    mine = state.get("evidence", {}) if state.get("task") == task["id"] else {}
    old = prior.get("evidence") if isinstance(prior.get("evidence"), dict) else {}
    build = mine.get("head") or old.get("build")
    log = relative(repo, mine.get("log")) if mine.get("log") else old.get("log")
    why = ""
    if build and commit and build != commit: why = "the project has changed since these tests ran"
    elif prior.get("taskHash") and prior["taskHash"] != task_hash: why = "the task file changed since this brief was written"
    return {"build": build, "log": log, "stale": bool(why), "why": why} if (build or log) else {"build": None, "log": None, "stale": False, "why": ""}


def task_snapshot(repo, task):
    state = runtime_state(repo)
    prior = prior_brief(repo, task["id"])
    all_calls = [call for call in state.get("calls", []) if call.get("task") == task["id"]]
    calls = all_calls[-3:]
    history = state.get("reviews", {}).get(task["id"], [])
    review = history[-1] if history else {}
    evidence = state.get("evidence", {}) if state.get("task") == task["id"] else {}
    commit, task_hash = head_commit(repo), hashlib.sha256(task["text"].encode("utf-8")).hexdigest()[:16]
    carried = not all_calls and not history and bool(prior.get("attempts") or prior.get("review") or prior.get("doNotRepeat"))   # another checkout or a restart: the saved brief is all there is
    changed = []
    for call in all_calls:
        for name in call.get("changedFiles") or []:
            if name not in changed: changed.append(name)
    handoff = {
        "version": BRIEF_VERSION, "task": task["id"], "goal": task["title"], "taskFile": "tasks/%s.md" % task["id"], "taskHash": task_hash, "completion": task["completion"],
        "constraints": constraints(task["text"]), "openGates": open_gates(task["text"]), "commit": commit, "testedBuild": evidence.get("head"),
        "evidence": evidence_state(repo, task, state, prior, commit, task_hash),
        "lastStage": ("%s %s: %s" % (all_calls[-1].get("provider"), all_calls[-1].get("role"), all_calls[-1].get("outcome"))) if all_calls else prior.get("lastStage", "not started"),
        "changedFiles": [relative(repo, n) for n in (changed if all_calls else prior.get("changedFiles", []))][-40:],
        "attempts": [{k: call.get(k) for k in ("provider", "reportedModel", "requestedModel", "role", "outcome", "afterHead")} for call in calls] if not carried else prior.get("attempts", []),
        "review": {k: review.get(k) for k in ("number", "build", "status", "feedback", "capture")} if not carried else prior.get("review", {}),
        "doNotRepeat": tried_and_failed(state, task["id"]) if not carried else prior.get("doNotRepeat", []),
        "carried": carried,
        "nextAction": "Prepare or repair the automated review clip; leave HUMAN checks to the owner." if task.get("capturePending") else "Continue the remaining AUTO checks and review feedback.",
    }
    directory = pathlib.Path(repo) / ".relay/handoffs"
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(handoff, ensure_ascii=False, indent=2)
    (directory / (task["id"] + ".json")).write_text(payload + "\n", encoding="utf-8")
    tried = handoff["doNotRepeat"]
    avoid = ("\n\n## Already tried and failed - DO NOT REPEAT" + "\n\n" + "These did not work on this task. Choose a different approach, and say why if you must come back to one." + "\n\n"
             + "".join("- %s" % line + "\n" for line in tried)) if tried else ""
    ev = handoff["evidence"]
    stale = ("\n\nThe earlier test evidence (%s) is STALE: %s. Run the checks again before relying on it." % (ev.get("log") or "no log", ev["why"])) if ev.get("stale") else ""
    head = "tasks/%s.md\n%s\nRECOMMENDED_AI: %s\n\n" % (task["id"], task["title"].replace(" - ", " — ", 1), task["rec"])
    return head + task["text"] + avoid + "\n\n## Relay handoff\n\nPrevious work, not fresh acceptance evidence. Inspect the current checkout and rerun required checks." + stale + "\n\n```json\n" + payload + "\n```\n"


def pick(repo):
    tasks = load(repo); skip = parked(repo)
    state = runtime_state(repo)
    cur = repo / "CURRENT_TASK.md"
    # the person's "do this next" list (relay-priority.txt, one task id per line): used first, and each id is taken off once it is picked or no longer open
    pf = repo / "relay-priority.txt"
    if pf.exists():
        ids = [l.strip() for l in pf.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
        by_id = {t["id"]: t for t in tasks}
        keep = [i for i in ids if i in by_id and eligible(by_id[i])]
        chosen = next((i for i in keep if i not in skip), None)
        rest = [i for i in keep if i != chosen]
        pf.write_text("\n".join(rest) + ("\n" if rest else ""), encoding="utf-8", newline="\n")
        if chosen:
            t = by_id[chosen]
            cur.write_text(task_snapshot(repo, t), encoding="utf-8", newline="\n")
            return t["id"]
    for t in sorted(tasks, key=lambda task: scheduling(task, state)):
        if eligible(t) and t["id"] not in skip:
            cur.write_text(task_snapshot(repo, t), encoding="utf-8")
            return t["id"]
        if t["state"] == "todo" and t["id"] in skip:
            continue    # parked for the person: later tasks may still go ahead only if they do not depend on it (not modelled: stop here to stay safe)
    cur.write_text("NO_TASKS\n", encoding="utf-8")
    return "NO_TASKS"


def guard(taskfile, backup):
    """A reviewer may tick AUTO gates; it may never tick a HUMAN gate. Put such a line back as it was."""
    now = pathlib.Path(taskfile).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    before = pathlib.Path(backup).read_text(encoding="utf-8", errors="replace").splitlines()
    open_human = {re.sub(r"\s+", " ", GATE.match(l).group(2)).strip() for l in before if GATE.match(l) and GATE.match(l).group(1) == " "
                  and HUMAN.match(GATE.match(l).group(2).strip())}
    restored = []
    for i, l in enumerate(now):
        m = GATE.match(l.rstrip("\r\n"))
        if m and m.group(1) != " " and re.sub(r"\s+", " ", m.group(2)).strip() in open_human:
            now[i] = re.sub(r"\[[xX]\]", "[ ]", l, count=1); restored.append(m.group(2)[:60])
    if restored: pathlib.Path(taskfile).write_text("".join(now), encoding="utf-8")
    sync_status(taskfile)
    return restored


SENSITIVE = [r"(^|/)\.env(\.[^/]*)?$", r"\.(pem|key|p12|pfx|jks|keystore|ppk)$", r"(^|/)id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$", r"(^|/)\.(npmrc|pypirc|netrc|pgpass|git-credentials)$",
             r"(^|/)(credentials|secrets?)(\.[^/]*)?$", r"(^|/)service[-_]?account[^/]*\.json$", r"\.tfstate(\.backup)?$", r"(^|/)\.aws/", r"(^|/)\.ssh/", r"(password|passwd)[^/]*$"]
SAFE_NAMES = re.compile(r"\.(example|sample|template|dist|md|txt)$", re.I)
REQ_DIR = "relay-requests"


def is_sensitive(path):
    p = path.replace(chr(92), "/")
    if SAFE_NAMES.search(p) and not p.lower().endswith((".pem", ".key")): return False
    return any(re.search(rx, p, re.I) for rx in SENSITIVE)


def _req_files(repo):
    d = pathlib.Path(repo) / REQ_DIR
    return sorted(d.glob("*.json")) if d.is_dir() else []


def _req_load(f):
    import json
    try: r = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError): return None
    if not isinstance(r, dict): return None
    r.setdefault("id", f.stem); r.setdefault("type", "other"); r.setdefault("status", "pending"); r.setdefault("executed", False)
    r["id"] = f.stem
    return r


def _req_save(repo, r):
    import json
    d = pathlib.Path(repo) / REQ_DIR; d.mkdir(exist_ok=True)
    (d / (r["id"] + ".json")).write_text(json.dumps(r, indent=1), encoding="utf-8", newline="\n")


def req_command(a, repo="."):
    import json, os, time
    sub = a[0] if a else ""
    if sub == "new":        # req new <type> <task> <action> <why> [files...]   (commit message in $REQ_MESSAGE)
        typ, task, action, why = a[1], a[2], a[3], a[4]
        rid = time.strftime("%Y%m%d-%H%M%S") + "-" + re.sub(r"[^a-z0-9]+", "-", typ.lower())
        n = 1; base = rid
        while (pathlib.Path(repo) / REQ_DIR / (rid + ".json")).exists(): n += 1; rid = "%s-%d" % (base, n)
        r = {"id": rid, "type": typ, "task": task, "action": action, "why": why, "files": a[5:], "message": os.environ.get("REQ_MESSAGE", ""), "status": "pending",
             "createdAt": time.strftime("%Y-%m-%d %H:%M:%S"), "executed": False}
        _req_save(repo, r); print(rid)
    elif sub == "pending":
        # a parked lane waits for its decision without holding up the rest of the run (the relay never waits on it)
        print(sum(1 for f in _req_files(repo) if (_req_load(f) or {}).get("status") == "pending" and (_req_load(f) or {}).get("type") != "lane-changes"))
    elif sub == "take":     # decided but not yet carried out: one JSON object per line
        for f in _req_files(repo):
            r = _req_load(f)
            if r and r["status"] in ("approved", "denied") and not r.get("executed"): print(json.dumps(r))
    elif sub == "done":     # req done <id> <result>
        for f in _req_files(repo):
            r = _req_load(f)
            if r and r["id"] == a[1]: r["executed"] = True; r["result"] = a[2] if len(a) > 2 else ""; _req_save(repo, r)
    elif sub == "prompt":   # what the person decided, for the builder's next prompt
        lines = []
        for f in _req_files(repo)[-30:]:
            r = _req_load(f)
            if not r or r["status"] == "pending": continue
            what = r.get("action") or r["type"]
            files = (" (" + ", ".join(r.get("files", [])[:6]) + ")") if r.get("files") else ""
            note = (" The person said: " + r["note"]) if r.get("note") else ""
            lines.append("- %s: %s%s.%s" % ("APPROVED" if r["status"] == "approved" else "DENIED: do not try again, find another way", what, files, note))
        if lines: print("DECISIONS BY THE PERSON (they own this project; respect them):" + chr(10) + chr(10).join(lines[-12:]))
    elif sub == "decide":   # req decide <id> <approve|deny> <by> <reason>
        for f in _req_files(repo):
            r = _req_load(f)
            if r and r["id"] == a[1] and r["status"] == "pending":
                r["status"] = "approved" if a[2] == "approve" else "denied"; r["decidedBy"] = a[3]; r["note"] = (a[4] if len(a) > 4 else "")[:300]
                r["decidedAt"] = time.strftime("%Y-%m-%d %H:%M:%S"); r["executed"] = False; _req_save(repo, r)
    elif sub == "verdict":  # reads an AI's answer on stdin, prints  decision|reason  (decision may be approve, deny or ask; nothing printed when unreadable)
        text = sys.stdin.read()
        for m in re.finditer(r"\{[^{}]*\}", text):
            try: v = json.loads(m.group(0))
            except ValueError: continue
            d = str(v.get("decision", "")).lower().strip()
            if d in ("approve", "deny", "ask"): print("%s|%s" % (d, str(v.get("reason", "")).replace(chr(10), " ")[:250])); break
    elif sub == "judge-prompt":   # req judge-prompt <id>
        for f in _req_files(repo):
            r = _req_load(f)
            if not (r and r["id"] == a[1]): continue
            rules = ""
            try: rules = "".join(open(pathlib.Path(repo) / "AGENTS.md", encoding="utf-8", errors="replace").readlines()[:40])
            except OSError: pass
            print("You are the safety judge for an automated coding relay. A coding AI asked for permission to do something it is not allowed to do on its own. Decide.\n\n"
                  "REQUEST\n  kind: %s\n  task: %s\n  action: %s\n  why: %s\n  details: %s\n  files: %s\n\nPROJECT RULES (start of AGENTS.md)\n%s\n\n"
                  "HOW TO DECIDE\n- approve only if it is clearly necessary for the named task, low risk, reversible, stays inside the project folder, sends no secret or data outside, "
                  "spends no money, makes no system-wide change and destroys nothing;\n- the explanation must be specific, not vague;\n- files that look like secrets (.env, keys, tokens, passwords) "
                  "or an upload of the work branch: approve only when it is plainly safe and wanted, otherwise deny;\n- deny when unsure;\n- answer ask when only the person can know "
                  "(for example it needs their account, their money, or their taste).\n\nAnswer with exactly one line of JSON and nothing else: "
                  "{\"decision\": \"approve\" or \"deny\" or \"ask\", \"reason\": \"one short sentence in plain words\"}"
                  % (r["type"], r.get("task", ""), r.get("action", ""), r.get("why", ""), r.get("details", ""), ", ".join(r.get("files", [])) or "(none)", rules))
    elif sub == "pending-list":
        for f in _req_files(repo):
            r = _req_load(f)
            if r and r["status"] == "pending": print("%s|%s|%s" % (r["id"], r["type"], (r.get("action") or "")[:80]))


KNOWN = ("claude", "codex", "copilot", "opencode")
EFFORT = re.compile(r"\b(none|minimal|low|medium|high|xhigh|max|ultra)\b\s+reasoning", re.I)


def recommended(taskfile, repo="."):
    """The 'Recommended AI:' line of a task as provider|model|effort (any part may be empty). Example line: Recommended AI: codex gpt-6.1-sol, high reasoning"""
    custom = set()
    try:
        import json
        for x in json.loads((pathlib.Path(repo) / "relay.providers.json").read_text(encoding="utf-8-sig")).get("providers", []): custom.add(x.get("id", ""))
    except (OSError, ValueError): pass
    raw = ""
    for l in pathlib.Path(taskfile).read_text(encoding="utf-8", errors="replace").splitlines()[:16]:
        m = re.match(r"(?i)^recommended ai:\s*(.*)$", l.strip())
        if m: raw = m.group(1); break
    words = raw.replace(",", " ").split()
    prov = words[0].lower() if words and (words[0].lower() in KNOWN or words[0].lower() in custom) else ""
    if not prov and re.search(r"gpt-[0-9.]+-\w+", raw, re.I): prov = "codex"
    eff = EFFORT.search(raw)
    skip = re.compile(r"(?i)^(reasoning|none|minimal|low|medium|high|xhigh|max|ultra|with|and|effort)$")
    rest = [w for w in (words[1:] if prov and words and words[0].lower() == prov else words) if not skip.match(w)]
    model = rest[0] if rest else ""
    if prov == "codex" and not model:
        m = re.search(r"gpt-[0-9.]+-\w+", raw, re.I); model = m.group(0).lower() if m else ""
    return "%s|%s|%s" % (prov, model, eff.group(1).lower() if eff else "")


if __name__ == "__main__":
    a = sys.argv[1:]
    cmd = a[0] if a else "list"
    if cmd == "sensitive":
        for line in sys.stdin.read().splitlines():
            if line.strip() and is_sensitive(line.strip()): print(line.strip())
        sys.exit(0)
    if cmd == "req":
        req_command(a[1:]); sys.exit(0)
    if cmd == "rec":
        print(recommended(a[1], a[2] if len(a) > 2 else ".")); sys.exit(0)
    if cmd == "guard":
        r = guard(a[1], a[2]); print("\n".join(r)); sys.exit(0)
    if cmd == "sync":
        progress = sync_status(a[1]); print(progress["status"] if not progress["gates"] else f"{progress['completion']}% ({progress['gatesDone']}/{progress['gates']} gates)"); sys.exit(0)
    repo = pathlib.Path(a[-1] if len(a) > (2 if cmd == "done" else 1) else ".").resolve()
    if cmd == "pick": print(pick(repo))
    elif cmd == "done":
        t = next((x for x in load(repo) if x["id"] == a[1]), None)
        sys.exit(0 if t and t["state"] == "done" else 1)
    elif cmd == "list":
        for t in load(repo): print("%-6s %-6s open AUTO %d / %d gates  %s" % (t["id"], t["state"], t["open_auto"], t["gates"], t["title"]))
    else: sys.exit("usage: relay-pick.py pick|done|list|guard")
