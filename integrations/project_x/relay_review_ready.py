"""Check whether a task has a current, unchanged video attached to its pending review."""
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def current_review(runtime, task, state=None):
    """Validate the custom runner's persisted review without requiring template-only APIs."""
    state = runtime.state() if state is None else state
    history = state.get("reviews", {}).get(task, [])
    review = history[-1] if history else None
    if not review or review.get("status") != "pending":
        raise ValueError("No pending review")
    path = runtime.safe_path(f"tasks/{task}.md", extensions=False)
    if hashlib.sha256(path.read_bytes()).hexdigest() != review["taskHash"]:
        raise ValueError("Task changed after review")
    if runtime.code_fingerprint() != review["codeHash"]:
        raise ValueError("Code changed after review")
    result = subprocess.run(["git", "-C", str(runtime.root), "diff", "--name-only", review["build"], "HEAD", "--", ".",
                             ":(exclude)tasks", ":(exclude)CURRENT_TASK.md", ":(exclude)REVIEW.md", ":(exclude)PLAYTEST_QUEUE.md"],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode or result.stdout.strip():
        raise ValueError("Review build differs from checkout")
    return review


def probe_video(path):
    result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration", 0))
    streams = data.get("streams", [])
    if not math.isfinite(duration) or not 0 < duration <= 180:
        raise ValueError("Review clip duration must be between 0 and 180 seconds")
    if not any(s.get("codec_type") == "video" and s.get("width", 0) > 0 and s.get("height", 0) > 0 for s in streams):
        raise ValueError("Review clip has no playable video stream")
    return {"durationSeconds": duration, "hasAudio": any(s.get("codec_type") == "audio" for s in streams)}


def ready(runtime, task):
    state = runtime.state()
    history = state.get("reviews", {}).get(task, [])
    review = history[-1] if history else None
    if not review or review.get("status") != "pending": return False
    try:
        current_review(runtime, task, state)
        for item in state.get("artifacts", {}).get(task, []):
            if item.get("reviewId") != review["id"] or item.get("head") != review["build"]: continue
            path = runtime.safe_path(item["path"])
            if path.suffix.lower() in (".mp4", ".webm") and path.is_file() and 0 < path.stat().st_size <= 45 * 1024 * 1024 and hashlib.sha256(path.read_bytes()).hexdigest() == item.get("sha256"):
                try:
                    probe_video(path)
                    return True
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                    continue
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError): pass
    return False


def main():
    if len(sys.argv) != 2 or not re.fullmatch(r"T\d+[a-z]?", sys.argv[1]): return 2
    spec = importlib.util.spec_from_file_location("project_review_runtime", ROOT / "relay-runtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return 0 if ready(module.Runtime(ROOT), sys.argv[1]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
