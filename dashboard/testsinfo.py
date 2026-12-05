"""What the Tests tab shows: how the project's checks have been doing, read from the files the relay and the check scripts already leave behind.

Nothing here runs a test or changes anything. Every file is optional (a project that never ran its checks just shows an empty page), and a file that is
half written or damaged is skipped, never an error.

  .relay/baseline.json            the last full pass: when, and the content key it was for
  .relay/full-suite-needed        present when an error or an unexpected stop means the next pass must be the whole suite
  work/check-timings.jsonl        one line per check or test run: {"check"|"test": name, "seconds": n, "skipped": bool, "at": "YYYY-MM-DD HH:MM:SS"}
  work/test-runs.json             the summary of the last Godot test run (how many ran, how many were remembered, the slowest)
  work/check-cache/*.json         what a runner remembers as already passed
  relay-tests.log                 the output of the last pass (only its end is read)
"""
import json
import pathlib
import time

TAIL_BYTES = 400_000
SLOW_SECONDS = 10.0


def _json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _tail_lines(path, limit):
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - TAIL_BYTES))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    lines = text.splitlines()
    return lines[-limit:] if limit else lines


def _epoch(stamp):
    try:
        return time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
    except (TypeError, ValueError):
        return None


def timings(directory, keep=20000):
    """The recorded runs, newest last. Damaged lines are skipped."""
    rows = []
    for line in _tail_lines(directory / "work" / "check-timings.jsonl", keep):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        name = row.get("test") or row.get("check")
        at = _epoch(row.get("at"))
        if not isinstance(name, str) or at is None or not isinstance(row.get("seconds"), (int, float)):
            continue
        rows.append({"name": name, "kind": "test" if "test" in row else "check", "seconds": float(row["seconds"]), "skipped": bool(row.get("skipped")), "at": at})
    return rows


def latest_run(rows, gap=1800):
    """The rows of the most recent run: a run is every row not separated from the next one by more than `gap` seconds."""
    if not rows:
        return []
    start = len(rows) - 1
    while start > 0 and rows[start]["at"] - rows[start - 1]["at"] <= gap:
        start -= 1
    return rows[start:]


def known_tests(relay):
    """Names of the tests the project's own timings have seen (newest runs last)."""
    return sorted({r["name"] for r in timings(pathlib.Path(relay)) if r["kind"] == "test"})[:1000]


def tests_state(relay, now=None):
    now = time.time() if now is None else now
    if not relay:
        return {"project": False}
    directory = pathlib.Path(relay)
    rows = timings(directory)
    run = latest_run(rows)
    ran = [r for r in run if not r["skipped"]]
    baseline = _json(directory / ".relay" / "baseline.json")
    summary = _json(directory / "work" / "test-runs.json")
    cache_entries = 0
    cache_dir = directory / "work" / "check-cache"
    if cache_dir.is_dir():
        for file in cache_dir.glob("*.json"):
            data = _json(file)
            if data:
                cache_entries += sum(1 for value in data.values() if isinstance(value, dict))
    slowest, kinds = {}, {}
    for row in ran:
        slowest[row["name"]] = max(slowest.get(row["name"], 0.0), row["seconds"])
        kinds[row["name"]] = row["kind"]
    flag = directory / ".relay" / "full-suite-needed"
    if not flag.exists():
        flag = directory / "full-suite-needed"
    log = [line for line in _tail_lines(directory / "relay-tests.log", 400) if line.strip()]
    result = next((line for line in reversed(log) if "checks: PASS" in line or "checks: FAIL" in line or "FAILED" in line), "")
    state = {
        "project": True,
        "path": str(directory),
        "name": directory.resolve().name,
        "hasData": bool(rows or baseline or summary or log),
        "lastPass": {"at": baseline["at"], "ago": max(0, now - baseline["at"])} if baseline and isinstance(baseline.get("at"), (int, float)) else None,
        "fullSuiteNeeded": flag.exists(),
        "fullSuiteReason": flag.read_text(encoding="utf-8", errors="replace").strip()[:200] if flag.exists() else "",
        "latestRun": {
            "at": run[-1]["at"] if run else None,
            "seconds": round(sum(r["seconds"] for r in ran), 1),
            "wallSeconds": round(run[-1]["at"] - run[0]["at"], 1) if run else 0,
            "count": len(run), "ran": len(ran), "remembered": len(run) - len(ran),
        },
        "slowest": [{"name": n, "seconds": round(s, 1), "slow": s > SLOW_SECONDS, "test": kinds.get(n) == "test"} for n, s in sorted(slowest.items(), key=lambda x: -x[1])[:10]],
        "godot": summary,
        "remembered": cache_entries,
        "result": result.strip()[:300],
        "logTail": log[-12:],
    }
    history = {}
    for row in rows:
        day = time.strftime("%Y-%m-%d", time.localtime(row["at"]))
        entry = history.setdefault(day, {"day": day, "seconds": 0.0, "ran": 0, "remembered": 0})
        if row["skipped"]:
            entry["remembered"] += 1
        else:
            entry["ran"] += 1
            entry["seconds"] += row["seconds"]
    state["days"] = [dict(v, seconds=round(v["seconds"], 1)) for _, v in sorted(history.items())[-14:]]
    return state
