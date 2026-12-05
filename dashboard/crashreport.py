"""Problem reports: when the app hits an error it keeps a small, cleaned note about it on this computer, so the person can choose to send it.

Nothing is ever sent from here. A report is a file in the app's own folder (reports/<fingerprint>.json). The person sees exactly what it says and chooses what to
do: open a prefilled GitHub issue, copy it, or remove it. The same error twice is one report with a count (its fingerprint ignores numbers, paths and names).

What is cleaned out before it is stored: the user's folder and name, every full path (only the file name is kept), e-mail addresses, and anything that looks like a
token or a key. Project names and file contents are never read."""
import hashlib
import json
import os
import pathlib
import platform
import re
import sys
import threading
import time
import traceback
import urllib.parse

import about
import appapi

MAX_REPORTS = 50
MAX_TEXT = 3000
LOCK = threading.RLock()
KINDS = ("crash", "server", "update", "startup")

SECRET = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})\b")
LONG_HEX = re.compile(r"\b[A-Fa-f0-9]{32,}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
WIN_PATH = re.compile(r"[A-Za-z]:\\(?:[^\\\"'<>|:*?\r\n]+\\)*([^\\\s\"'<>|:*?]*)")      # folders may hold spaces ("Jane Doe"); the last name may not
NIX_PATH = re.compile(r"(?<![\w:/.])/(?:home|Users|mnt|opt|var|tmp|srv|root|usr)/(?:[^/\s\"'<>:]+/)*([^/\s\"'<>:]*)")


def _reports():
    return appapi.APPDATA / "reports"


def clean(text):
    """The text with the person's folders, name, e-mail and secrets taken out."""
    text = str(text or "")
    try:
        home = str(pathlib.Path.home())
        for form in {home, home.replace("\\", "/")}:
            if len(form) > 3:
                text = text.replace(form, "~")
    except (RuntimeError, OSError):
        pass
    text = SECRET.sub("<secret>", text)
    text = EMAIL.sub("<email>", text)
    text = WIN_PATH.sub(lambda m: "<path>\\" + m.group(1) if m.group(1) else "<path>", text)
    text = NIX_PATH.sub(lambda m: "<path>/" + m.group(1) if m.group(1) else "<path>", text)
    text = LONG_HEX.sub("<hex>", text)
    return text


def fingerprint(kind, text):
    """The same mistake from different people gives the same short id: numbers, paths and quoted names do not count."""
    lines = [x.strip() for x in str(text or "").splitlines() if x.strip()]
    frames = [re.sub(r"^.*in ", "", x) for x in lines if x.startswith("File ")]
    last = lines[-1] if lines else ""
    base = re.sub(r"\d+|0x[0-9a-fA-F]+|'[^']*'|\"[^\"]*\"|<[^>]*>", "#", last)
    return hashlib.sha1((kind + "|" + base + "|" + "|".join(frames[-3:])).encode("utf-8")).hexdigest()[:10]


def _title(kind, text):
    lines = [x.strip() for x in str(text or "").splitlines() if x.strip()]
    last = lines[-1] if lines else "an error"
    return ({"crash": "The app hit an error", "server": "A page of the app failed", "update": "An update had a problem", "startup": "The app could not start"}.get(kind, "A problem")
            + ": " + last)[:120]


def record(kind, text, extra=None):
    """Keep a cleaned note about an error. Returns the report, or None when it could not be kept (a problem here must never cause another one)."""
    try:
        kind = kind if kind in KINDS else "crash"
        body = clean(text)[-MAX_TEXT:]
        fp = fingerprint(kind, body)
        now = time.time()
        with LOCK:
            folder = _reports()
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / (fp + ".json")
            old = _read(path)
            report = {"id": fp, "kind": kind, "title": _title(kind, body), "error": body, "version": about.version(), "system": platform.platform(),
                      "packaged": hasattr(sys, "_MEIPASS"), "count": (old.get("count", 0) if old else 0) + 1, "firstSeen": old.get("firstSeen", now) if old else now,
                      "lastSeen": now, "sent": bool(old and old.get("sent")), "extra": clean(json.dumps(extra))[:500] if extra else ""}
            temp = path.with_name(path.name + ".tmp")
            temp.write_text(json.dumps(report), encoding="utf-8")
            os.replace(temp, path)                      # a reader never sees half a report
            _trim(folder)
        return report
    except Exception:
        return None


def _trim(folder):
    files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[MAX_REPORTS:]:
        try:
            old.unlink()
        except OSError:
            pass


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("id"), str) else None
    except (OSError, ValueError):
        return None


def _valid_id(rid):
    return bool(re.fullmatch(r"[0-9a-f]{10}", str(rid or "")))


def get(rid):
    return _read(_reports() / (str(rid) + ".json")) if _valid_id(rid) else None


def listing():
    out = []
    try:
        for path in _reports().glob("*.json"):
            report = _read(path)
            if report:
                report["text"] = text(report)
                out.append(report)
    except OSError:
        pass
    return sorted(out, key=lambda r: -r.get("lastSeen", 0))


def remove(rid):
    if not _valid_id(rid):
        return False
    try:
        (_reports() / (str(rid) + ".json")).unlink()
        return True
    except OSError:
        return False


def text(report):
    """The report as the person sees it and as it would be sent."""
    return ("Agent Relay problem report\n\nWhat happened: %s\nVersion: %s%s\nSystem: %s\nTimes seen: %d\nfingerprint: %s\n\nError:\n%s\n%s"
            % (report.get("title", ""), report.get("version", ""), "" if report.get("packaged") else " (run from source)", report.get("system", ""), report.get("count", 1),
               report.get("id", ""), report.get("error", ""), ("\nDetails: " + report["extra"] + "\n") if report.get("extra") else ""))


def issue_url(report):
    """A GitHub 'new issue' page already filled in. The person reads it and presses Submit; nothing is sent from here. Kept short enough for a link."""
    body = text(report)
    while True:
        query = urllib.parse.urlencode({"title": "[from app] " + report.get("title", "A problem")[:100], "body": body, "labels": "from-app"}, quote_via=urllib.parse.quote)
        if len(query) < 6500 or len(body) < 400:
            break
        body = body[: int(len(body) * 0.8)] + "\n(shortened)"
    return about.REPO_URL.rstrip("/") + "/issues/new?" + query


def mark_sent(rid):
    report = get(rid)
    if report:
        report["sent"] = True
        try:
            (_reports() / (rid + ".json")).write_text(json.dumps(report), encoding="utf-8")
        except OSError:
            pass


def install_hooks():
    """Keep a note of every error that nothing else caught (the main thread and every other thread). The usual error output still happens."""
    before = sys.excepthook

    def seen(kind, value, tb):
        record("crash", "".join(traceback.format_exception(kind, value, tb)))
        before(kind, value, tb)
    sys.excepthook = seen
    if hasattr(threading, "excepthook"):
        thread_before = threading.excepthook

        def thread_seen(args):
            record("crash", "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
            thread_before(args)
        threading.excepthook = thread_seen
