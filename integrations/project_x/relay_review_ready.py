"""Check whether a task has a current, unchanged video attached to its pending review."""
import hashlib
import importlib.util
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]


def ready(runtime, task):
    state = runtime.state()
    history = state.get("reviews", {}).get(task, [])
    review = history[-1] if history else None
    if not review or review.get("status") != "pending": return False
    try:
        runtime.require_review(state, task, review["id"])
        if not runtime.review_build_matches(review): return False
        for item in state.get("artifacts", {}).get(task, []):
            if item.get("reviewId") != review["id"] or item.get("head") != review["build"]: continue
            path = runtime.safe_path(item["path"])
            if path.suffix.lower() in (".mp4", ".webm") and path.is_file() and path.stat().st_size > 0 and hashlib.sha256(path.read_bytes()).hexdigest() == item.get("sha256"):
                return True
    except (OSError, ValueError, KeyError): pass
    return False


def main():
    if len(sys.argv) != 2 or not re.fullmatch(r"T\d+[a-z]?", sys.argv[1]): return 2
    spec = importlib.util.spec_from_file_location("project_review_runtime", ROOT / "relay-runtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return 0 if ready(module.Runtime(ROOT), sys.argv[1]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
