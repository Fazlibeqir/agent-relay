"""Closing the app closes the programs the app itself started and is still running: a test run (with everything it started) and a game launched from the Launch
button. Nothing else: the relay keeps running when the app closes (the Quit button says so), the AI tools and helper services the person started stay, and the speech
engine and microphone already close themselves. Runs once when the app ends, on any normal exit (window closed, Quit app, the update restart).

Test runs and games are remembered by testruns.LIVE and launcher.PROCESS; this module only stops what is still alive there."""
import atexit
import threading

import launcher
import osops
import testruns

_DONE = threading.Event()


def _tree(rows, pid):
    """pid and everything it started."""
    doomed, frontier = {pid}, [pid]
    while frontier:
        current = frontier.pop()
        for row in rows.values():
            if row["ppid"] == current and row["pid"] not in doomed:
                doomed.add(row["pid"])
                frontier.append(row["pid"])
    return doomed


def _alive(proc):
    return proc is not None and proc.poll() is None


def shutdown(rows=None, kill=None):
    """Stop every test run and game this app started that is still going. Returns [(what, pid)] of what was stopped. Safe to call twice and when nothing is running."""
    kill = kill or osops.kill_pid
    with testruns.LOCK:
        runs = [("test run", p) for p in testruns.LIVE.values() if _alive(p)]
    games = [("game", p) for p in launcher.PROCESS.values() if _alive(p)]
    if not runs and not games:
        return []
    try:
        table = rows if rows is not None else osops.process_table()
    except Exception:
        table = {}
    stopped = []
    for what, proc in runs + games:
        for pid in sorted(_tree(table, proc.pid), reverse=True):      # the newest first, so a parent cannot start another
            kill(pid)
        stopped.append((what, proc.pid))
    return stopped


def _at_exit():
    if _DONE.is_set():
        return
    _DONE.set()
    try:
        shutdown()
    except Exception:
        pass                                  # closing must never fail because of this


atexit.register(_at_exit)
