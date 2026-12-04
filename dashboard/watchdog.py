"""A test run that has gone silent: end it, say why, and let the builder fix the cause.

A hung test (a script that never quits, a client waiting for a port) stops all output, and the relay would wait for its one-hour limit. Once the run has
printed nothing for the set time (default 20 minutes, `stuckMinutes` in the app's settings, 0 turns it off), the app does what a person would:

  1. investigates: writes .relay/unstick/<time>.md with the quiet time, the check that was running and the last lines of the log;
  2. ends only that test run (the same process search "Skip baseline" uses, never the relay itself);
  3. for the full suite, writes the reason at the end of relay-tests.log first, so the relay's own repair round (it hands the last lines of that log to the
     builder) tells the builder which check hung and that the run was ended, and the builder fixes the cause. A hung baseline is skipped the same way
     "Skip baseline" does it, and the note says it was the watchdog.
Each test run is acted on once. It only runs while this app window is open for the project."""
import json, pathlib, threading, time

import appapi

DEFAULT_MINUTES = 20
POLL = 60
ACTED = {}                    # (project, when the run started) -> True


def minutes():
    value = appapi.load_config().get("stuckMinutes", DEFAULT_MINUTES)
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 240 else DEFAULT_MINUTES


def set_minutes(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 240: raise ValueError("Choose 0 (off) to 240 minutes.")
    cfg = appapi.load_config(); cfg["stuckMinutes"] = value; appapi.save_config(cfg)
    return value


def _tail(path, lines=25):
    try: return "\n".join(pathlib.Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError: return ""


def last_action(relay):
    try: return json.loads((pathlib.Path(relay) / ".relay" / "unstick" / "last.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return None


def act(relay, phase, automatic=True):
    """End the stuck test run that `phase` describes. Returns the result dict ({ok, killed|error}). Never raises."""
    r = pathlib.Path(relay)
    kind = phase.get("kind")
    quiet = int(phase.get("quiet") or 0)
    label = ((phase.get("checks") or {}).get("label")) or "an unknown check"
    who = "The Agent Relay app" if automatic else "You, from the app,"
    note = ("RELAY NOTE: %s ended this test run because it printed nothing for %d minutes. The check that was running: %s. "
            "Find out why it hangs (a script that never quits, a client waiting for something that never comes, a busy port) and fix the cause; "
            "do not just rerun it.") % (who, round(quiet / 60), label)
    if kind == "BASELINE": result = appapi.skip_baseline(r)
    elif kind == "SUITE": result = appapi.end_test_run(r, note)
    else: return {"ok": False, "error": "There is no test run to end right now."}
    when = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        d = r / ".relay" / "unstick"; d.mkdir(parents=True, exist_ok=True)
        report = ("# Test run ended: %s\n\n- Phase: %s\n- Silent for: %d minutes\n- Check running: %s\n- Ended by: %s\n- Result: %s\n\n"
                  "## Last lines of relay-tests.log\n\n```\n%s\n```\n") % (when, "baseline" if kind == "BASELINE" else "full suite", round(quiet / 60), label,
                                                                           "the watchdog" if automatic else "the owner", "ended" if result.get("ok") else result.get("error", "failed"),
                                                                           _tail(r / "relay-tests.log"))
        (d / (time.strftime("%Y%m%d-%H%M%S") + ".md")).write_text(report, encoding="utf-8")
        if result.get("ok"):
            (d / "last.json").write_text(json.dumps({"at": when, "phase": kind, "quietMinutes": round(quiet / 60), "check": label, "automatic": automatic}), encoding="utf-8")
    except OSError: pass
    return result


def check(relay, build_state):
    """One look at the project. Returns the result when the watchdog acted, else None."""
    limit = minutes() * 60
    if not relay or not limit: return None
    try: state = build_state(relay, [])
    except Exception: return None
    phase = state.get("phase") if state.get("alive") else None
    if not phase or phase.get("kind") not in ("BASELINE", "SUITE") or phase.get("quiet", 0) < limit: return None
    key = (str(relay), int(phase.get("since", 0)))
    if ACTED.get(key): return None
    ACTED[key] = True
    return act(relay, phase)


def start(get_relay, build_state):
    """A background thread that looks every minute. Returns the thread (a daemon: it dies with the app)."""
    def loop():
        while True:
            time.sleep(POLL)
            try: check(get_relay(), build_state)
            except Exception: pass
    t = threading.Thread(target=loop, daemon=True, name="stuck-test-watchdog"); t.start()
    return t
