"""Store explicitly supplied review clips locally. A clip never approves a task."""
import json
import math
import mimetypes
import pathlib
import re
import time
import uuid

import appapi

MAX_CLIP_BYTES = 45 * 1024 * 1024
MAX_CAPTURE_SECONDS = 180
MIME_EXTENSIONS = {"video/webm": ".webm", "video/mp4": ".mp4"}
MAX_PREVIEW_BYTES = 50 * 1024 * 1024
RECORDINGS_DIR = "work/review-videos"            # where the project's recorder writes its clips (and a small .json describing each)
CLIP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\.(?:mp4|webm)$")
SIDECAR_MAX = 64 * 1024


def _recordings_root(project):
    root = (pathlib.Path(project) / RECORDINGS_DIR)
    return root if root.is_dir() else None


def recordings(project, task, limit=6):
    """Clips the project already recorded for a task, whether or not they are attached to a review: [{name, camera, seconds, commit, scenario}].
    A clip belongs to a task when the task is named in the clip's own .json (for example "T80/T82"). Only direct children of the recordings folder count."""
    root = _recordings_root(project)
    if root is None or not re.fullmatch(r"T\d+[a-z]?", task or ""): return []
    found = []
    for meta in sorted(root.glob("*.json")):
        try:
            if meta.stat().st_size > SIDECAR_MAX: continue
            data = json.loads(meta.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError): continue          # a bad or hostile file is skipped, never a failed page
        if not isinstance(data, dict): continue
        names = {t.upper() for t in re.split(r"[/,\s]+", str(data.get("task", ""))[:200]) if t}
        clip = meta.with_suffix(".mp4")
        if task.upper() not in names or not clip.is_file(): continue
        seconds = data.get("duration_seconds")
        try: seconds = float(seconds) if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) else None
        except (OverflowError, ValueError): seconds = None
        if seconds is not None and not math.isfinite(seconds): seconds = None
        found.append({"name": clip.name, "camera": str(data.get("camera") or "")[:20], "scenario": str(data.get("scenario") or clip.stem)[:120],
                      "seconds": seconds, "commit": str(data.get("commit") or "")[:40]})
    found.sort(key=lambda c: (c["scenario"], 0 if c["camera"] == "chase" else 1, c["camera"]))
    return found[:limit]


def recording_file(project, name):
    """The clip file for /api/clip, or ValueError. Only a plain file name inside the recordings folder is accepted."""
    root = _recordings_root(project)
    if root is None or not CLIP_NAME.match(name or ""): raise ValueError("Choose a recorded clip from the list")
    file = (root / name).resolve()
    try: file.relative_to(root.resolve())
    except ValueError: raise ValueError("Choose a recorded clip from the list")
    if not file.is_file(): raise ValueError("That clip is not there any more")
    return file


def recordings_signature(project):
    """Changes when a recorded clip appears, changes or goes: the review page reloads itself on it."""
    root = _recordings_root(project)
    if root is None: return []
    out = []
    for p in sorted(root.glob("*.mp4")):
        try: st = p.stat()
        except OSError: continue
        out.append((p.name, st.st_mtime_ns, st.st_size))
    return out


def serve(file, range_header, send, error):
    """Send one file with HTTP byte ranges (so a video can seek). send(status, body, type, headers) and error(payload, status) are the handler's."""
    size = file.stat().st_size
    if size > MAX_PREVIEW_BYTES: return error({"error": "This file is over the 50 MB preview limit; open it locally."}, 413)
    try: start, end, partial = byte_range(range_header, size)
    except ValueError as exc: return send(416, str(exc), "text/plain", {"Content-Range": f"bytes */{size}"})
    with file.open("rb") as stream:
        stream.seek(start)
        data = stream.read(max(0, end - start + 1))
    headers = {"Accept-Ranges": "bytes"}
    if partial: headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return send(206 if partial else 200, data, mimetypes.guess_type(file.name)[0] or "application/octet-stream", headers)


def context(project, task):
    if not re.fullmatch(r"T\d+[a-z]?", task):
        raise ValueError("Choose a valid task")
    runtime = appapi.runtime_for(project)
    task_file = runtime.safe_path("tasks/" + task + ".md", extensions=False)
    if not task_file.is_file(): raise ValueError("Task does not exist")
    import hashlib
    head = appapi._git(project, "rev-parse", "HEAD").stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", head): raise ValueError("Commit this project's initial files before attaching review clips")
    return {"task": task, "projectId": hashlib.sha256(str(runtime.root).encode()).hexdigest(), "head": head,
            "taskHash": hashlib.sha256(task_file.read_bytes()).hexdigest()}


def save(project, task, stream, length, content_type, note="", duration=None, capture_head="", task_hash="", source="upload", project_id="", *, revision="", build=""):
    if not isinstance(length, int) or not 0 < length <= MAX_CLIP_BYTES:
        raise ValueError("Choose a nonempty clip of 45 MB or less")
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime not in MIME_EXTENSIONS: raise ValueError("Use a WebM or MP4 video")
    current = context(project, task)
    if project_id != current["projectId"]: raise ValueError("Project changed or recording context is missing; reopen its review page")
    if not re.fullmatch(r"[0-9a-f]{40,64}", current["head"]): raise ValueError("This project needs a git commit before clips can be attached")
    if capture_head:
        if not re.fullmatch(r"[0-9a-f]{40,64}", capture_head) or appapi._git(project, "cat-file", "-e", capture_head + "^{commit}").returncode:
            raise ValueError("Recording's project commit is not in this repository")
    if task_hash and not re.fullmatch(r"[0-9a-f]{64}", task_hash): raise ValueError("Invalid recording task context")
    if duration is not None:
        duration = float(duration)
        if not math.isfinite(duration) or not 0 <= duration <= 86400: raise ValueError("Invalid recording duration")
    if source not in ("screen-recording", "upload"): raise ValueError("Invalid clip source")
    prefix = stream.read(min(16, length))
    if (mime == "video/webm" and not prefix.startswith(b"\x1a\x45\xdf\xa3")) or (mime == "video/mp4" and prefix[4:8] != b"ftyp"):
        raise ValueError("The clip does not have the selected video container")
    runtime = appapi.runtime_for(project)
    relative = ".relay/recordings/" + task + "/" + time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:10] + MIME_EXTENSIONS[mime]
    destination = runtime.safe_path(relative)
    destination.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with destination.open("xb") as output:
            created = True
            output.write(prefix)
            remaining = length - len(prefix)
            while remaining:
                chunk = stream.read(min(1024 * 1024, remaining))
                if not chunk: raise ValueError("Clip upload was interrupted; retry the saved clip")
                output.write(chunk)
                remaining -= len(chunk)
        metadata = {"source": source, "savedAt": time.time(), "durationSeconds": duration,
                    "projectCommitAtStart": capture_head or None, "taskHashAtStart": task_hash or None,
                    "taskChangedDuringCapture": bool(task_hash and task_hash != current["taskHash"])}
        return runtime.add_artifact(task, relative, note[:300], media=metadata, revision=revision, build=build)
    except Exception:
        if created: destination.unlink(missing_ok=True)
        raise


def byte_range(header, size):
    """One HTTP byte range, inclusive; reject multipart and unsatisfiable ranges."""
    if not header: return 0, size - 1, False
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not match or not any(match.groups()) or size == 0: raise ValueError("Invalid byte range")
    if not match[1]:
        count = int(match[2])
        if count <= 0: raise ValueError("Invalid byte range")
        return max(0, size - count), size - 1, True
    start = int(match[1])
    end = min(size - 1, int(match[2])) if match[2] else size - 1
    if start >= size or start > end: raise ValueError("Byte range is outside the clip")
    return start, end, True
