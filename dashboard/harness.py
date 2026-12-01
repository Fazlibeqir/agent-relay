"""Compare a Relay handoff with a candidate repair using the same input."""
import codecs
import hashlib
import json
import os
import re
import time
from pathlib import Path

import appapi


SNAPSHOT = "CURRENT_TASK.md"
LIMIT = 1024 * 1024
URL = re.compile(r"https://(?:(?:app|www)\.)?notion\.(?:com|so)/[^\s]+")
TASK = re.compile(r"(T[0-9]+[a-z]?)[ \t]+\S")
LESSON = "Check for a UTF-8 marker before validating a Windows-written task handoff."


def snapshot_task(data, project, script):
    try:
        lines = data.decode("utf-8").split("\n", 2)
    except UnicodeDecodeError:
        return None
    match = TASK.match(lines[1]) if len(lines) >= 2 else None
    if not match:
        return None
    task = match[1]
    location = lines[0].removesuffix("\r")
    if script == "relay.sh":
        return task if URL.fullmatch(location) else None
    expected = f"tasks/{task}.md"
    source = project / expected
    if location == expected and source.is_file() and source.resolve() == source:
        return task
    return None


def sha(data):
    return hashlib.sha256(data).hexdigest()


def lesson_file(project):
    key = sha(os.fsencode(os.path.normcase(str(project))))
    return appapi.APPDATA / "harness" / (key + ".json")


def saved_lesson(project):
    try:
        data = json.loads(lesson_file(project).read_text(encoding="utf-8"))
        if data.get("version") == 1 and data.get("rule") == "notion-utf8-marker":
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return None


def compare_snapshot(project, script):
    path = project / SNAPSHOT
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("The saved task must be a regular project file.")
    if not path.is_file():
        return None, {"status": "no-task"}
    with path.open("rb") as stream:
        original = stream.read(LIMIT + 1)
    if len(original) > LIMIT:
        raise ValueError("The saved task is too large to compare.")
    if original.rstrip(b"\r\n") == b"NO_TASKS":
        return None, {"status": "no-task"}

    candidate = original.removeprefix(codecs.BOM_UTF8)
    before = snapshot_task(original, project, script)
    after = snapshot_task(candidate, project, script)
    report = {
        "status": "repair-available" if after and not before else "valid" if before else "unresolved",
        "task": before or after,
        "baselinePassed": bool(before),
        "candidatePassed": bool(after),
        "beforeSha256": sha(original),
        "afterSha256": sha(candidate),
    }
    return candidate, report


def compare(project):
    project = Path(project).resolve()
    script = appapi.relay_script(project)
    if not script:
        return {"status": "unsupported"}
    _, report = compare_snapshot(project, script)
    return {**report, "lesson": saved_lesson(project)}


def repair(project, expected):
    project = Path(project).resolve()
    script = appapi.relay_script(project)
    if not script:
        raise ValueError("Set up this project's Relay runner first.")
    if appapi.relay_running(project) or appapi.relay_tree(project)[1]:
        raise ValueError("Stop Relay before repairing the saved task.")

    runtime = appapi.runtime_for(project)
    runtime.claim(os.getpid())
    lock = project / ".relay.lock"
    try:
        if runtime.state().get("phase") != "idle":
            raise ValueError("Resolve the in-progress checkpoint before repairing the saved task.")
        candidate, report = compare_snapshot(project, script)
        if report["status"] != "repair-available" or report["beforeSha256"] != expected:
            raise ValueError("The saved task changed. Run the comparison again.")
        record = {
            "version": 1, "rule": "notion-utf8-marker", "at": time.time(), "lesson": LESSON,
            "task": report["task"], "beforeSha256": report["beforeSha256"], "afterSha256": report["afterSha256"],
        }
        destination = lesson_file(project)
        destination.parent.mkdir(parents=True, exist_ok=True)
        appapi._replace_bytes(project / SNAPSHOT, candidate)
        try:
            appapi._replace_bytes(destination, json.dumps(record, indent=2).encode("utf-8"))
        except OSError:
            return {"ok": True, "message": "Saved task repaired. Relay could not save the lesson to local history."}
        return {"ok": True, "message": "Saved task repaired. The verified comparison is saved in this project's history."}
    finally:
        (lock / "owner.json").unlink()
        lock.rmdir()
