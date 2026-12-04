"""A short history of the owner's review decisions, kept inside the project (.relay/review-history.jsonl, one JSON line per decision).

It records what was decided and what the AIs had done for the task, so the review page can list approvals in a few quick rows instead of
keeping every approved task as a full card. Recording never blocks a decision: any problem here is ignored."""
import json
import pathlib
import re
import time
from urllib.parse import urlencode

import appapi

FILE = ".relay/review-history.jsonl"
MAX_LINES = 600


def _path(project):
    return pathlib.Path(project) / FILE


def load(project):
    """Every recorded decision, oldest first. Lines that are not valid JSON are skipped."""
    try:
        lines = _path(project).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-MAX_LINES:]:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("task") and item.get("action") in ("approved", "rejected"):
            out.append(item)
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
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > MAX_LINES * 2:
            path.write_text("\n".join(lines[-MAX_LINES:]) + "\n", encoding="utf-8")
        return entry
    except Exception:
        return None
