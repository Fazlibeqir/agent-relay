"""Run a task's automated review capture and attach footage to its tested revision."""
import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import sys
import time
import uuid

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def probe(path):
    binary = shutil.which("ffprobe")
    if not binary: raise ValueError("ffprobe is missing; the AI needs to configure video validation")
    result = subprocess.run([binary, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
    data = json.loads(result.stdout)
    if not isinstance(data, dict) or not isinstance(data.get("streams"), list) or not all(isinstance(stream, dict) for stream in data["streams"]):
        raise ValueError("ffprobe returned invalid video metadata")
    duration = float(data.get("format", {}).get("duration", 0))
    if not math.isfinite(duration) or not 0 < duration <= 180:
        raise ValueError("Capture must be a playable clip between 0 and 180 seconds")
    if not any(s.get("codec_type") == "video" and s.get("width", 0) > 0 and s.get("height", 0) > 0 for s in data.get("streams", [])):
        raise ValueError("Capture has no playable video stream")
    return {"durationSeconds": duration, "hasAudio": any(s.get("codec_type") == "audio" for s in data["streams"])}


def run_command(command, root, env, stream):
    process = subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                               start_new_session=os.name != "nt", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        code = process.wait(timeout=180)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=15)
        raise
    if code: raise subprocess.CalledProcessError(code, command)


def capture(runtime, task):
    reader = load("relay-pick")
    root = runtime.root
    with runtime.lock():
        state = runtime.state()
        history = state.get("reviews", {}).get(task, [])
        review = history[-1] if history else None
        if not review or review.get("status") != "pending": return {"status": "not_needed"}
        runtime.require_review(state, task, review["id"])
        if reader.review_clip(root, task, state): return {"status": "ready"}
        snapshot = dict(review)
        review["capture"] = {"status": "running", "attempts": review.get("capture", {}).get("attempts", 0) + 1, "startedAt": time.time()}
        runtime.save(state)
    try:
        if not runtime.review_build_matches(snapshot): raise ValueError("Checkout differs from the reviewed build; the AI must retest before capturing")
        text = (root / "tasks" / (task + ".md")).read_text(encoding="utf-8-sig")
        match = re.search(r"^Review capture:\s*(\[.*\])\s*$", text, re.M | re.I)
        if not match: raise ValueError("The AI must add a Review capture command and a task-specific workflow recording")
        command = json.loads(match[1])
        if not isinstance(command, list) or not command or not all(isinstance(arg, str) and arg and "\0" not in arg for arg in command):
            raise ValueError("Review capture must be a JSON array of command arguments")
        output = root / ".relay/captures" / task / uuid.uuid4().hex
        output.mkdir(parents=True)
        env = dict(os.environ, RELAY_REVIEW_TASK=task, RELAY_REVIEW_BUILD=snapshot["build"],
                   RELAY_REVIEW_REVISION=snapshot["id"], RELAY_REVIEW_OUTPUT=str(output.resolve()))
        log = output / "capture.log"
        with log.open("wb") as stream:
            run_command(command, root, env, stream)
        manifest_path = output / "capture.json"
        if manifest_path.stat().st_size > 64 * 1024: raise ValueError("Capture manifest is too large")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if not isinstance(manifest, dict): raise ValueError("Capture manifest must be a JSON object")
        if (manifest.get("task"), manifest.get("build"), manifest.get("revision")) != (task, snapshot["build"], snapshot["id"]):
            raise ValueError("Capture manifest does not match this task, build and review revision")
        path = (output / manifest["path"]).resolve()
        path.relative_to(output.resolve())
        if path.suffix.lower() not in (".mp4", ".webm") or not 0 < path.stat().st_size <= 45 * 1024 * 1024:
            raise ValueError("Capture must be a WebM or MP4 under 45 MB")
        media = probe(path)
        if not runtime.review_build_matches(snapshot): raise ValueError("Build changed during capture; the AI must produce fresh footage")
        note = str(manifest.get("note") or snapshot["toTry"])[:300]
        runtime.add_artifact(task, path.relative_to(root).as_posix(), note, revision=snapshot["id"], build=snapshot["build"],
                             media={**media, "source": "ai-capture", "projectCommitAtStart": snapshot["build"],
                                    "taskHashAtStart": snapshot["taskHash"], "taskChangedDuringCapture": False})
        result = {"status": "ready", **media}
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: capture failed; inspect .relay/captures/{task} logs"
        result = {"status": "failed", "reason": reason[:500]}
    with runtime.lock():
        state = runtime.state()
        latest = state.get("reviews", {}).get(task, [])
        if latest and latest[-1]["id"] == snapshot["id"] and latest[-1]["status"] == "pending":
            latest[-1].setdefault("capture", {}).update(result, finishedAt=time.time())
            runtime.event(state, "review_clip" if result["status"] == "ready" else "capture_failed",
                          "AI review clip attached" if result["status"] == "ready" else result["reason"])
            runtime.save(state)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task")
    parser.add_argument("--repo", default=".")
    args = parser.parse_args()
    if not re.fullmatch(r"T\d+[a-z]?", args.task): parser.error("Invalid task ID")
    result = capture(load("relay-runtime").Runtime(Path(args.repo).resolve()), args.task)
    print(json.dumps(result))
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
