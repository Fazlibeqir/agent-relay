"""Does a long task run out of context? Reads a project's .relay/state.json (nothing is written, no AI is called) and counts, for every call, why it ended, keeping
a full context apart from quota, timeouts and ordinary failures, and what the provider reported apart from what Relay only inferred. It also counts repeated work
and how reviews went on the long tasks, and says plainly whether the numbers justify trying compression.

  python contextreport.py <project folder> [--json]

The call's "contextLimit" field ("provider" or "inferred") is written by relay-runtime.py when a call ends. Calls recorded before that existed are counted by
their outcome only, so a baseline taken from an older state file cannot show context limits that were never recorded: the report says so."""
import json
import pathlib
import sys
from collections import Counter

LONG_CALLS = 7             # a task with this many calls or more counts as long
TRIAL_MIN_PROVIDER = 3     # provider-reported context limits needed before a compression trial is worth setting up
APPROVED = ("approv", "accept")


def _state(relay):
    try:
        data = json.loads((pathlib.Path(relay) / ".relay" / "state.json").read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def bucket(call):
    """The one reason a call ended: context (provider), context (inferred), or its outcome."""
    limit = call.get("contextLimit")
    if limit in ("provider", "inferred"):
        return "context (%s)" % limit
    return str(call.get("outcome") or "unknown")


def repeated_steps(calls):
    """Calls that redid work: a later call of the same AI and role that ended with exactly the same output, and builder calls that succeeded without changing anything."""
    seen, same_output, no_change = set(), 0, 0
    for call in calls:
        key = (call.get("provider"), call.get("role"), call.get("outputHash"))
        if call.get("outputHash") and key in seen:
            same_output += 1
        seen.add(key)
        if call.get("role") == "builder" and call.get("outcome") == "success" and not call.get("changedFiles") and call.get("afterHead") == call.get("beforeHead"):
            no_change += 1
    return {"sameOutput": same_output, "builderChangedNothing": no_change}


def report(relay):
    state = _state(relay)
    if state is None:
        return {"ok": False, "error": "No .relay/state.json in that folder."}
    calls = [c for c in state.get("calls", []) if isinstance(c, dict)]
    by_task = {}
    for call in calls:
        if call.get("task"):
            by_task.setdefault(call["task"], []).append(call)
    reviews = state.get("reviews", {}) if isinstance(state.get("reviews"), dict) else {}
    overall = Counter(bucket(c) for c in calls)
    recorded = any("contextLimit" in c for c in calls)
    long_tasks = []
    for task, group in sorted(by_task.items(), key=lambda kv: -len(kv[1])):
        if len(group) < LONG_CALLS:
            continue
        status = Counter(str(r.get("status", "?")) for r in reviews.get(task, []) if isinstance(r, dict))
        long_tasks.append({"task": task, "calls": len(group), "ended": dict(Counter(bucket(c) for c in group)), "repeated": repeated_steps(group),
                           "reviews": dict(status), "approved": sum(n for k, n in status.items() if k.lower().startswith(APPROVED)),
                           "changesRequested": status.get("changes requested", 0)})
    provider_hits = overall.get("context (provider)", 0)
    inferred_hits = overall.get("context (inferred)", 0)
    if provider_hits >= TRIAL_MIN_PROVIDER:
        verdict = "Context limits were reported %d times: a compression trial is worth setting up, isolated and opt-in." % provider_hits
    elif provider_hits or inferred_hits:
        verdict = ("Context limits were seen only %d time(s) reported and %d inferred: not enough yet to justify a compression trial. Keep measuring."
                   % (provider_hits, inferred_hits))
    elif recorded:
        verdict = "No call ended on a full context in %d calls: a compression trial is not justified by this data." % len(calls)
    else:
        verdict = ("No context limit was ever recorded, but these calls were made before Relay recorded them, so this says nothing yet. Keep the data and measure again "
                   "once new calls are recorded.")
    return {"ok": True, "calls": len(calls), "contextRecorded": recorded, "ended": dict(overall), "longTasks": long_tasks, "longTaskCalls": LONG_CALLS,
            "repeated": repeated_steps(calls), "verdict": verdict}


def markdown(data):
    if not data.get("ok"):
        return data.get("error", "No data.")
    lines = ["# Context measurement", "", "%d calls. A task with %d or more calls counts as long." % (data["calls"], data["longTaskCalls"]), "", "## How calls ended", ""]
    lines += ["- %s: %d" % (k, n) for k, n in sorted(data["ended"].items(), key=lambda kv: -kv[1])]
    lines += ["", "Repeated work over all calls: %d ended with exactly the same output as an earlier call of the same AI and role; %d builder calls succeeded without changing anything."
              % (data["repeated"]["sameOutput"], data["repeated"]["builderChangedNothing"]), "", "## Long tasks", ""]
    if not data["longTasks"]:
        lines.append("None.")
    for t in data["longTasks"]:
        lines.append("- %s: %d calls (%s); repeated: %d same output, %d changed nothing; reviews: %s"
                     % (t["task"], t["calls"], ", ".join("%s %d" % kv for kv in sorted(t["ended"].items(), key=lambda kv: -kv[1])), t["repeated"]["sameOutput"],
                        t["repeated"]["builderChangedNothing"], ", ".join("%s %d" % kv for kv in sorted(t["reviews"].items())) or "none"))
    return "\n".join(lines + ["", "## Verdict", "", data["verdict"], ""])


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    result = report(args[0])
    print(json.dumps(result, indent=1) if "--json" in sys.argv else markdown(result))
