"""A short history of the owner's review decisions, kept inside the project (.relay/review-history.jsonl, one JSON line per decision).

It records what was decided and what the AIs had done for the task, so the review page can list approvals in a few quick rows instead of
keeping every approved task as a full card. Recording never blocks a decision: any problem here is ignored. The file can be edited by hand,
so a line with a wrong kind of value is skipped, never trusted."""
import json
import os
import pathlib
import re
import tempfile
import threading
import time
from urllib.parse import urlencode

import appapi

FILE = ".relay/review-history.jsonl"
MAX_LINES = 600
LOCK = threading.Lock()          # one decision is appended (and the file trimmed) at a time, so none is lost
TASK_ID = re.compile(r"^T\d+[a-z]?$")


def _path(project):
    return pathlib.Path(project) / FILE


def _text(value, limit):
    return value[:limit] if isinstance(value, str) else None


def _clean(item):
    """The line as the page can safely use it, or None when a field has the wrong kind of value."""
    if not isinstance(item, dict): return None
    task, action = item.get("task"), item.get("action")
    if not isinstance(task, str) or not TASK_ID.match(task) or action not in ("approved", "rejected"): return None
    at = item.get("at", 0)
    if isinstance(at, bool) or not isinstance(at, (int, float)) or at != at or at in (float("inf"), float("-inf")): return None
    out = {"task": task, "action": action, "at": float(at)}
    for key, limit in (("when", 32), ("title", 200), ("reason", 400), ("did", 300), ("build", 40), ("clip", 600)):
        value = item.get(key, "")
        if value is None: value = ""
        text = _text(value, limit)
        if text is None: return None
        out[key] = text
    return out


def load(project):
    """Every recorded decision, oldest first. Lines that are not valid JSON, or whose fields have the wrong type, are skipped."""
    try:
        lines = _path(project).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-MAX_LINES:]:
        try:
            item = _clean(json.loads(line))
        except (ValueError, RecursionError):
            continue
        if item: out.append(item)
    return out


def record(project, task, action, note="", revision=""):
    """Add one line for an approval or a rejection. What the AIs did comes from the task's own commits; the clip is the one attached to the reviewed build."""
    try:
        import digest
        info = next((t for t in appapi.list_tasks(project) if t["id"] == task), {})
        title = re.sub(r"^T\d+[a-z]?\s*[-—]\s*", "", info.get("title", "")) or task
        did = "; ".join(c[2] for c in digest._commits(project, task))[:300]
        build = clip = ""
        state = appapi.runtime_for(project).state()
        review = next((r for r in state.get("reviews", {}).get(task, []) if r.get("id") == revision), None) if revision else None
        if review:
            build = str(review.get("build", ""))[:40]
            for item in state.get("artifacts", {}).get(task, []):
                if item.get("reviewId") == review["id"] and pathlib.Path(item["path"]).suffix.lower() in (".mp4", ".webm"):
                    clip = "/api/artifact?" + urlencode({"task": task, "path": item["path"]})
                    break
        entry = {"at": time.time(), "when": time.strftime("%Y-%m-%d %H:%M"), "task": task, "title": title, "action": action,
                 "reason": " ".join((note or "").split())[:400], "did": did, "build": build, "clip": clip}
        path = _path(project)
        path.parent.mkdir(parents=True, exist_ok=True)
        with LOCK:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            if len(lines) > MAX_LINES * 2:
                _replace(path, "\n".join(lines[-MAX_LINES:]) + "\n")
        return entry
    except Exception:
        return None


def _replace(path, text):
    """Write the trimmed file next to the old one and swap it in, so a page being drawn never reads a half-written file."""
    handle, temporary = tempfile.mkstemp(prefix=".review-history-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(temporary, path)
    except Exception:
        try: os.unlink(temporary)
        except OSError: pass
        raise
