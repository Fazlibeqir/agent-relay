"""Why Relay stopped or is waiting, in plain words (#38).

diagnose(ctx) reads what the page already has (the recent log lines of this run, the checkpoint and its events, the phase, the AI usage, the task queue) and returns
one explanation, or None while the relay is simply working:

    {"kind": "quota" | "connector" | "handoff" | "tests" | "finished" | "review" | "decision" | "budget" | "stalled" | "limit" | "uncommitted" | "waiting" | "stopped",
     "title", "message",                       plain sentences, one cause each (a quota wait never reads like a test failure)
     "task": {"id", "title"},                  the task it was on
     "lastStage": {"label", "ts"},             the last thing that went well
     "tried": [str],                           what Relay already tried (skipped AIs, fix attempts, retries)
     "retryAt", "quotaResetAt", "quotaLabel",  the next time Relay will try again, and when the AI's own usage window resets: two different times
     "action": {"id", "label"} | None,         the one thing the person can do to unblock it
     "evidence": {"ts", "msg"}}                the log line behind it (the page links to the technical details)

Pure: no files, no clock (ctx["now"]), so every cause is tested with plain lists.
"""
import re

STOP_LINES = (
    ("finished", re.compile(r"^no task the agents can advance")),
    ("baseline", re.compile(r"^baseline tests FAIL")),
    ("stalled", re.compile(r"^stalled: (\d+) rounds")),
    ("limit", re.compile(r"^reached MAX_ROUNDS=(\d+)")),
    ("uncommitted", re.compile(r"^uncommitted changes under")),
    ("handoff", re.compile(r"^checkpoint (needs attention|recovery failed)")),
    ("noeligible", re.compile(r"no available independent provider|^no eligible")),
)
SKIP = re.compile(r"^(\w+) skips (\w+): (.*)$")
SUCCESS = (
    (re.compile(r"review done"), "Review finished"),
    (re.compile(r"^committed for"), "Work committed"),
    (re.compile(r"(made|merged) \d+ commit\(s\)"), "Builder made commits"),
    (re.compile(r"all builders done"), "Builders finished"),
    (re.compile(r"^baseline tests pass"), "Baseline tests passed"),
)
TRIED = re.compile(r"\bskips\b|\bfallback\b|usage limit|trying the next|\(attempt \d+ of \d+\)|\bretry\b|out of usage|\bfailed\b|waiting for its usage limit", re.I)
ROUND_START = re.compile(r"^(round \d+ — (choosing|parallel mode)|relay started)")
LIMITED = re.compile(r"^(\w+) hit a usage limit — sleeping (\d+)s")
DECISION = re.compile(r"^waiting for your decision on (\d+) request")
TESTS_BLOCKED = re.compile(r"^Tests failed for (T\d+[a-z]?)", re.I)
BLOCKED = (
    ("tests", re.compile(r"^Tests failed for ", re.I)),
    ("noeligible", re.compile(r"No eligible builder|no eligible independent provider", re.I)),
    ("review", re.compile(r"^Review failed", re.I)),
    ("handoff", re.compile(r"checkpoint|handoff|Current task is missing|task file changed", re.I)),
)
NAMES = {"claude": "Claude", "codex": "Codex", "copilot": "Copilot", "opencode": "OpenCode", "gemini": "Gemini"}


def short(text, n=160):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def name_of(provider):
    return NAMES.get(str(provider).lower(), str(provider).capitalize())


def _last(events, pattern):
    for e in reversed(events):
        if pattern.search(e["msg"]):
            return e
    return None


def _task(ctx):
    runtime = ctx.get("runtime") or {}
    task = runtime.get("task") or ""
    title = runtime.get("taskTitle") or ""
    if not task:
        m = re.match(r"(T\d+[a-z]?)\b\s*[-—:]?\s*(.*)", str(ctx.get("task") or "").strip())
        if m:
            task, title = m.group(1), m.group(2).strip(" —-")
    if title:
        title = re.sub(r"^T\d+[a-z]?\s*[-—:]?\s*", "", title).strip()
    return {"id": task, "title": short(title, 90)} if task else None


def _this_round(run):
    """The log lines since the latest round (or start) began: what was tried in the round that stopped."""
    for i in range(len(run) - 1, -1, -1):
        if ROUND_START.search(run[i]["msg"]):
            return run[i:]
    return run


def _last_stage(run):
    for e in reversed(run):
        for pattern, label in SUCCESS:
            if pattern.search(e["msg"]):
                m = re.search(r"\b(T\d+[a-z]?)\b", e["msg"])
                return {"label": label + (" for " + m.group(1) if m and m.group(1) not in label else ""), "ts": e["ts"]}
    return None


def _tried(round_lines, exclude=None):
    out, seen = [], set()
    for e in round_lines:
        if e is exclude or not TRIED.search(e["msg"]) or any(p.search(e["msg"]) for _k, p in STOP_LINES):
            continue
        text = "%s %s" % (e["ts"], short(e["msg"], 140))
        if text not in seen:
            seen.add(text)
            out.append(text)
    return out[-5:]


def _quota_reset(ctx, provider):
    """The provider's own reported reset (its usage windows), not Relay's retry guess: the earliest window still ahead, as (epoch, label)."""
    now = ctx.get("now") or 0
    best = None
    for p in ctx.get("providers") or []:
        if provider and p.get("id") != provider:
            continue
        usage = p.get("usage") or {}
        windows = [w for w in (usage.get("windows") or []) if isinstance(w.get("resetsAt"), (int, float)) and w["resetsAt"] > now]
        reset = usage.get("reset")
        if isinstance(reset, dict) and isinstance(reset.get("resetsAt"), (int, float)) and reset["resetsAt"] > now:
            windows.append(reset)
        for w in windows:
            if best is None or w["resetsAt"] < best[0]:
                best = (w["resetsAt"], str(w.get("label") or ""))
    return best


def _out(kind, title, message, ctx, evidence=None, **extra):
    run = ctx.get("run") or []
    why = {"kind": kind, "title": title, "message": message, "task": _task(ctx), "lastStage": _last_stage(run), "tried": [], "retryAt": None,
           "quotaResetAt": None, "quotaLabel": "", "action": None, "evidence": {"ts": evidence["ts"], "msg": short(evidence["msg"], 220)} if evidence else None}
    why.update(extra)
    return why


def _act(action_id, label):
    return {"id": action_id, "label": label}


def diagnose(ctx):
    alive = bool(ctx.get("alive"))
    phase = ctx.get("phase") or {}
    kind = phase.get("kind")
    run = ctx.get("run") or []
    runtime = ctx.get("runtime") or {}
    queue = ctx.get("queue") or {}
    waiting = int(queue.get("waitingCount") or 0)
    todo = int(queue.get("todoCount") or 0)
    if alive and kind not in ("LIMIT", "IDLE"):
        decision = _last(run[-3:], DECISION)
        if decision and kind in ("DISPATCH", "BUILD", "SUITE", "REVIEW", "MERGE", None):
            n = int(DECISION.search(decision["msg"]).group(1))
            return _out("decision", "Waiting for your decision", "%d request%s need an answer before the relay goes on." % (n, "s" if n != 1 else ""), ctx, decision,
                        action=_act("requests", "Answer the request" + ("s" if n != 1 else "")))
        return None
    round_lines = _this_round(run)

    if alive and kind == "LIMIT":
        limit = _last(run, LIMITED)
        provider = LIMITED.search(limit["msg"]).group(1).lower() if limit else ""
        reset = _quota_reset(ctx, provider)
        who = name_of(provider) if provider else "An AI"
        return _out("quota", "Waiting for %s to have usage again" % who, "%s has used up its allowance. Nothing is wrong: Relay tries again by itself, and skips %s until then." % (who, who), ctx, limit,
                    tried=_tried(round_lines, limit), retryAt=phase.get("retryAt"), quotaResetAt=reset[0] if reset else None, quotaLabel=reset[1] if reset else "")

    if alive and kind == "IDLE":
        idle = _last(run, re.compile(r"^no task the agents can advance"))
        if waiting:
            return _out("review", "Waiting for your review", "%d task%s need%s you. The rest cannot start until you decide." % (waiting, "s" if waiting != 1 else "", "" if waiting != 1 else "s"), ctx, idle,
                        retryAt=phase.get("retryAt"), action=_act("tab:tasks", "Open the tasks to review"))
        return _out("waiting", "Nothing can start right now", "Every open task is waiting for something else (an earlier task, or a decision). Relay checks again by itself.", ctx, idle,
                    retryAt=phase.get("retryAt"), action=_act("tab:tasks", "Open the tasks"))

    # stopped: the latest decisive line, whether it came from the log or from the checkpoint's blocked events
    stop, cause = None, None
    for e in reversed(run):
        for key, pattern in STOP_LINES:
            if pattern.search(e["msg"]):
                stop, cause = e, key
                break
        if stop:
            break
    blocked = None
    started_at = run[0]["t"] if run else 0
    for ev in reversed(runtime.get("events") or []):
        if ev.get("kind") == "blocked" and (ev.get("at") or 0) >= started_at and (stop is None or (ev.get("at") or 0) >= stop["t"]):
            blocked = ev
            break
    if blocked:
        for key, pattern in BLOCKED:
            if pattern.search(blocked.get("message", "")):
                cause = key
                break
        else:
            cause = cause or "builder"
        stop = stop if stop and stop["t"] >= (blocked.get("at") or 0) else {"t": blocked.get("at") or 0, "ts": _hhmm(blocked.get("at")), "msg": blocked.get("message", "")}
    tried = _tried(round_lines, stop)

    if cause == "finished":
        if waiting:
            return _out("review", "Waiting for your review", "%d task%s need%s you. Everything else is done or depends on them." % (waiting, "s" if waiting != 1 else "", "" if waiting != 1 else "s"), ctx, stop,
                        action=_act("tab:tasks", "Open the tasks to review"))
        if todo:
            return _out("waiting", "No task can start", "%d task%s left, but none can start now (each waits for an earlier task)." % (todo, "s are" if todo != 1 else " is"), ctx, stop,
                        action=_act("tab:tasks", "Open the tasks"))
        done = int(queue.get("doneCount") or 0)
        return _out("finished", "All the available work is finished", "Every task Relay can do is done%s." % (" (%d in all)" % done if done else ""), ctx, stop,
                    action=_act("tab:plan", "Plan the next work"))
    if cause in ("baseline", "tests"):
        text = (blocked or {}).get("message", "") if cause == "tests" else ""
        if cause == "baseline":
            return _out("tests", "The tests fail before any new work", "The baseline tests already fail on this branch, so a review of new work would mean nothing. Relay stopped until they pass.", ctx, stop,
                        tried=tried, action=_act("tab:tests", "Open the tests"))
        m = TESTS_BLOCKED.search(text)
        return _out("tests", "The tests still fail after the fix attempts", "%s could not be made to pass. The builder already tried to repair it." % (m.group(1) if m else "The task"), ctx, stop,
                    tried=tried, action=_act("tab:tests", "Open the tests"))
    if cause == "stalled":
        n = int(STOP_LINES[2][1].search(stop["msg"]).group(1))
        return _out("stalled", "No new work for %d rounds" % n, "The builders ran %d rounds in a row without adding anything, so Relay stopped instead of repeating itself." % n, ctx, stop,
                    tried=tried, action=_act("tab:tasks", "Open the task and its notes"))
    if cause == "limit":
        n = int(STOP_LINES[3][1].search(stop["msg"]).group(1))
        return _out("limit", "Stopped at the round limit", "Relay did the %d rounds you allowed and stopped on purpose." % n, ctx, stop, action=_act("start", "Start the relay again"))
    if cause == "uncommitted":
        return _out("uncommitted", "Files changed outside Relay", "Some files have edits Relay did not make, so it stopped instead of writing over them. Save or discard those edits, then start again.", ctx, stop,
                    action=_act("start", "Start the relay again"))
    if cause == "handoff":
        return _out("handoff", "The saved task does not match the work on disk", "Relay found a saved checkpoint it could not safely continue from, so it stopped instead of guessing.", ctx, stop,
                    tried=tried, action=_act("retry", "Approve a retry"))
    if cause == "noeligible":
        reasons = [SKIP.search(e["msg"]) for e in round_lines if SKIP.search(e["msg"])]
        text = " ".join(m.group(3) for m in reasons)
        wrong = [m for m in reasons if re.search(r"missing capabilit|access check|requires a passing", m.group(3))]
        if wrong:
            m = wrong[-1]
            what = re.search(r"missing capabilities: ([\w, -]+)", m.group(3))
            resource = re.search(r"cannot reach the ([\w -]+?) resource", m.group(3))
            needed = what.group(1).strip() if what else resource.group(1) if resource else "the project's access check"
            return _out("connector", "A connection the task needs is missing", "%s could not work as the %s: %s is not connected, or its check did not pass. No other AI was allowed to take its place." % (name_of(m.group(2)), m.group(1), needed),
                        ctx, stop, tried=tried, action=_act("tab:setup", "Check the connection"))
        if "budget" in text:
            return _out("budget", "The task used up its AI calls", "The task reached the number of AI calls allowed for it. Approving a retry gives it a fresh count.", ctx, stop, tried=tried, action=_act("retry", "Approve a retry"))
        return _out("stopped", "No AI was allowed to do the next step", "Every AI that could do it was skipped (not installed, out of usage, or not allowed for this role).", ctx, stop, tried=tried, action=_act("tab:setup", "Open the AI settings"))
    if cause == "review":
        return _out("stopped", "The review did not finish", "The reviewer failed, so the task was put back to be reviewed again. Nothing was lost.", ctx, stop, tried=tried, action=_act("start", "Start the relay again"))
    if cause == "builder":
        return _out("stopped", "The builder could not finish", short((blocked or {}).get("message", "")) or "The builder stopped before finishing the task.", ctx, stop, tried=tried, action=_act("retry", "Approve a retry"))
    if not alive and (run or runtime):
        last = run[-1] if run else None
        return _out("stopped", "Relay stopped", "Relay is not running." + ((" The last thing it said: " + short(last["msg"], 140)) if last else ""), ctx, last, tried=tried, action=_act("start", "Start the relay"))
    return None


def _hhmm(epoch):
    import time
    return time.strftime("%H:%M", time.localtime(epoch)) if epoch else ""
