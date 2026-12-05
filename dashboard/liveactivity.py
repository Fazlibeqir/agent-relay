"""What is going on in the open project besides the AIs' own calls, for the Overview's live view: the relay's current step, an AI plan being written, and a
test run started from the Tests tab. Each item is {"kind", "title", "what", "since", "on", "outcome", "detail"}; items that ended stay for RECENT seconds so a
result is seen, then go away. Nothing here changes anything."""
import pathlib
import time

RECENT = 300


def _last_line(text):
    lines = [x.strip() for x in (text or "").splitlines() if x.strip() and not x.startswith("$ ")]
    return lines[-1][:140] if lines else ""


def relay_item(state):
    phase = state.get("phase")
    if not state.get("alive") or not phase or phase.get("kind") == "STOPPED":
        return None
    checks = phase.get("checks") or {}
    detail = ""
    if checks.get("label"):
        total = checks.get("total")
        detail = "%s%s" % (checks["label"], " (%d of %d checks)" % (checks["done"], total) if total else " (check %d)" % checks.get("done", 0) if checks.get("done") else "")
    elif phase.get("quiet"):
        detail = "quiet for %d min" % (phase["quiet"] // 60)
    waiting = phase.get("kind") in ("LIMIT", "IDLE")
    return {"kind": "relay", "title": "Relay", "what": phase.get("label", ""), "since": phase.get("since"), "on": not waiting, "outcome": "waiting" if waiting else "",
            "detail": detail}


def plan_items(relay, runs, now, runs_root):
    """AI plans (and design reviews) of this project from the app's in-memory runs."""
    items = []
    for run in runs:
        if pathlib.Path(runs_root) not in pathlib.Path(run.get("dir", "")).parents:
            continue
        running = run.get("state") == "running"
        ended = run.get("ended") or run.get("updated") or 0
        if not running and now - ended > RECENT:
            continue
        what = "Reviewing the app's design" if run.get("kind") == "ux" else "Planning with the AIs"
        items.append({"kind": "plan", "title": "Plan", "what": what, "since": run.get("started"), "on": running,
                      "outcome": "" if running else {"done": "done", "failed": "failed", "stopped": "stopped"}.get(run.get("state"), "done"),
                      "detail": str(run.get("step") or "")[:140] if running else str(run.get("outcome") or run.get("error") or "")[:140]})
    return items


def tests_item(status, now):
    state = status.get("state")
    if state in (None, "none"):
        return None
    running = state == "running"
    if not running and now - (status.get("endedAt") or 0) > RECENT:
        return None
    return {"kind": "tests", "title": "Tests", "what": status.get("label") or "Tests", "since": status.get("startedAt"), "on": running,
            "outcome": "" if running else state, "detail": _last_line(status.get("output"))}


def storage_item(info, now):
    """The Storage tab looking for old files or cleaning up (by a button or by an AI calling the same thing); a finished one stays for RECENT seconds."""
    if not info:
        return None
    on = bool(info.get("on"))
    if not on and now - (info.get("endedAt") or 0) > RECENT:
        return None
    return {"kind": "storage", "title": "Storage", "what": info.get("what") or "Storage", "since": info.get("since"), "on": on, "outcome": "" if on else info.get("outcome") or "done",
            "detail": str(info.get("detail") or "")[:140]}


def activity(relay, state, now=None, runs=None, runs_root=None, tests_status=None, storage=None):
    """The items for one project. `runs`, `runs_root` and `tests_status` default to the live app's own; tests pass their own."""
    now = time.time() if now is None else now
    if runs is None or runs_root is None or tests_status is None:
        import council
        import testruns
        runs = list(council.RUNS.values()) if runs is None else runs
        runs_root = council._runs_root(relay) if runs_root is None else runs_root
        tests_status = testruns.status(relay, tail=2000) if tests_status is None else tests_status
    if storage is None:
        import storageinfo
        storage = storageinfo.activity(relay)
    items = [relay_item(state)] + plan_items(relay, runs, now, pathlib.Path(runs_root)) + [tests_item(tests_status, now), storage_item(storage, now)]
    return [x for x in items if x]
