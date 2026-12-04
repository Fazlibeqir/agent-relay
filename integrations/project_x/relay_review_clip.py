"""Capture a queued Project X playthrough and attach it to a local review revision."""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

from record_review_video import ROOT, SCRIPT_ROOT, load_scenario, record_one, resolve_binary
from relay_review_ready import current_review, probe_video, ready


def load_runtime():
    spec = importlib.util.spec_from_file_location("review_runtime", ROOT / "relay-runtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pending_note(root, task):
    queue = (root / "PLAYTEST_QUEUE.md").read_text(encoding="utf-8-sig", errors="replace")
    line = next((line for line in queue.splitlines() if line.startswith(task + " ")), "")
    if not line or "NEEDS OWNER" in line:
        raise ValueError("Task must be queued for human review")
    parts = line.split(" — ", 2)
    if len(parts) != 3 or not parts[-1].strip():
        raise ValueError("Review needs playthrough instructions")
    request_path = root / "OWNER-REQUESTS.json"
    if request_path.is_file():
        requests = json.loads(request_path.read_text(encoding="utf-8-sig"))
        if any(r["task"] == task and r["kind"] == "approved" for r in requests):
            raise ValueError("Owner already approved this task")
    return parts[-1].strip()


def narrate(clip, text):
    config_path = ROOT / ".relay" / "review-voice.json"
    if not config_path.is_file():
        return clip
    config = json.loads(config_path.read_text(encoding="utf-8"))
    speech = clip.with_suffix(".wav")
    narrated = clip.with_name(clip.stem + "-narrated.mp4")
    try:
        subprocess.run([str(Path(config["piper"])), "--model", str(Path(config["model"])),
                        "--output_file", str(speech)], input=text, text=True, encoding="utf-8",
                       capture_output=True, timeout=60, check=True)
        subprocess.run([resolve_binary(None, "ffmpeg"), "-v", "error", "-i", str(clip), "-i", str(speech),
                        "-filter_complex", "[0:a]volume=0.65[game];[game][1:a]amix=inputs=2:duration=first:normalize=0[a]",
                        "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart",
                        str(narrated)], stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True)
    finally:
        speech.unlink(missing_ok=True)
    return narrated


def publish(task, godot, runtime_module):
    if not re.fullmatch(r"T\d+[a-z]?", task):
        raise ValueError("Invalid task ID")
    runtime = runtime_module.Runtime(ROOT)
    task_path = runtime.safe_path(f"tasks/{task}.md", extensions=False)
    note = pending_note(ROOT, task)
    build = runtime_module.git(ROOT, "rev-parse", "HEAD")
    code_hash = runtime.code_fingerprint()
    task_hash = runtime_module.digest(task_path)
    with runtime.lock():
        state = runtime.state()
        history = state.get("reviews", {}).get(task, [])
        try:
            retry = current_review(runtime, task, state)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            retry = None
        if retry and retry["build"] != build:
            retry = None
        if retry:
            if ready(runtime, task):
                print(f"{task}: Review {retry['number']} already has validated video")
                return
        if history and history[-1]["status"] == "changes requested":
            if not runtime_module.git(ROOT, "diff", "--name-only", history[-1]["build"], build, "--", "game", "backend", "ops"):
                raise ValueError("Rejected review needs a changed implementation or checks before a new revision")

    capture_id = uuid.uuid4().hex
    review_id = retry["id"] if retry else capture_id
    output = ROOT / ".relay" / "review-artifacts" / task / review_id / capture_id
    artifact = None
    reason = "No scripted capture exists for this task."
    extra = SCRIPT_ROOT.with_name("relay_review_scripts")
    scenarios = sorted(SCRIPT_ROOT.glob("*.json")) + sorted(extra.glob("*.json"))
    scenarios += sorted((ROOT / ".relay/review-scenarios").glob("*.json"))
    for scenario in scenarios:
        document = load_scenario(scenario)
        if document["task"] != task:
            continue
        try:
            frames = int((float(document["events"][-1]["at"]) + 2.5) * 30)
            clip = record_one(scenario, "chase", output, resolve_binary(godot, "godot"),
                              resolve_binary(None, "ffmpeg"), resolve_binary(None, "ffprobe"),
                              frames, build, capture_output=True)
            original = clip
            try:
                clip = narrate(original, document["question"])
            except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
                print(f"{task}: Narration unavailable ({type(error).__name__}); keeping recorded audio.", file=sys.stderr)
            media = probe_video(clip)
            artifact = {"path": clip.relative_to(ROOT).as_posix(),
                        "sha256": runtime_module.digest(clip), "reviewId": review_id,
                        "head": build, "note": document["question"][:300],
                        "media": {**media, "projectCommitAtStart": build, "taskHashAtStart": task_hash,
                                  "source": "narrated-godot-review" if clip != original else "scripted-godot",
                                  "taskChangedDuringCapture": False}}
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as error:
            reason = f"Scripted capture failed ({type(error).__name__})."
            print(f"{task}: {reason}", file=sys.stderr)
        break

    with runtime.lock():
        if (runtime_module.git(ROOT, "rev-parse", "HEAD") != build
                or runtime.code_fingerprint() != code_hash
                or runtime_module.digest(task_path) != task_hash
                or pending_note(ROOT, task) != note):
            raise ValueError("Build or review changed during capture")
        state = runtime.state()
        revisions = state.setdefault("reviews", {}).setdefault(task, [])
        if revisions != history:
            raise ValueError("Review history changed during capture")
        to_try = note if artifact else f"{reason} {note}"
        if retry:
            attempts = retry["number"]
            revisions[-1]["toTry"] = to_try
        else:
            for revision in revisions:
                if revision["status"] == "pending":
                    revision["status"] = "superseded"
            attempts = len(revisions) + 1
            revisions.append({"id": review_id, "number": attempts, "build": build, "codeHash": code_hash,
                              "taskHash": task_hash, "status": "pending", "createdAt": time.time(), "toTry": to_try})
        if artifact:
            state.setdefault("artifacts", {}).setdefault(task, []).append(artifact)
        revisions[-1]["capture"] = {"status": "ready" if artifact else "failed", "finishedAt": time.time(),
                                    **({} if artifact else {"reason": reason})}
        runtime.save(state)
    print(f"{task}: Review {attempts} ({build[:12]}) — {'clip attached' if artifact else 'AI capture repair needed'}")
    return artifact is not None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", nargs="?")
    parser.add_argument("--godot")
    parser.add_argument("--retry-pending", action="store_true")
    args = parser.parse_args()
    if bool(args.task) == args.retry_pending:
        parser.error("Select one task or --retry-pending")
    try:
        module = load_runtime()
        if args.task:
            return 0 if publish(args.task, args.godot, module) is not False else 1
        else:
            runtime = module.Runtime(ROOT)
            state = runtime.state()
            failures = 0
            for task, revisions in state.get("reviews", {}).items():
                if not revisions or revisions[-1]["status"] != "pending":
                    continue
                try:
                    if publish(task, args.godot, module) is False: failures += 1
                except (OSError, ValueError, KeyError) as error:
                    failures += 1
                    print(f"{task}: {error}", file=sys.stderr)
            return 1 if failures else 0
    except (OSError, ValueError, KeyError) as error:
        print(f"{args.task or 'Review captures'}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
