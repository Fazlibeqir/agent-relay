"""Files the person adds to a plan: each upload is converted to Markdown (docconvert.py) and kept in the app's own folder for this project until the plan that uses
it has started (then the plan holds its own copy) or the person removes it. Nothing is written into the project itself.

  <app data>/plan-uploads/<project>/<id>.md     the converted text
  <app data>/plan-uploads/<project>/<id>.json   {"id", "name", "mdName", "kind", "chars", "clipped", "at"}"""
import json
import pathlib
import re
import time
import uuid

import appapi
import docconvert

MAX_FILES = 20
ID = re.compile(r"^[0-9a-f]{12}$")


def _folder(relay):
    slug = re.sub(r"[^A-Za-z0-9._-]", "_", pathlib.Path(str(relay)).name)[:40] or "project"
    return appapi.APPDATA / "plan-uploads" / slug


def safe_name(filename):
    base = re.split(r"[\\/]", str(filename or ""))[-1].strip()
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", base)
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", stem).strip(" ._") or "file"
    return stem[:70]


def _meta(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and ID.match(str(data.get("id", ""))) else None
    except (OSError, ValueError):
        return None


def listing(relay):
    out = []
    try:
        for p in _folder(relay).glob("*.json"):
            m = _meta(p)
            if m and (p.with_suffix(".md")).is_file():
                out.append(m)
    except OSError:
        pass
    return sorted(out, key=lambda m: m.get("at", 0))


def add(relay, filename, data):
    """Convert and keep one upload. {"ok", "file"} or {"ok": False, "error"}."""
    if len(listing(relay)) >= MAX_FILES:
        return {"ok": False, "error": "At most %d files can be added to one plan. Remove one first." % MAX_FILES}
    result = docconvert.convert(filename, data)
    if not result["ok"]:
        return {"ok": False, "error": "%s: %s" % (safe_name(filename), result["error"])}
    fid = uuid.uuid4().hex[:12]
    meta = {"id": fid, "name": str(filename)[-120:], "mdName": safe_name(filename) + ".md", "kind": result["kind"], "chars": result["chars"],
            "clipped": result["clipped"], "at": time.time()}
    try:
        folder = _folder(relay)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (fid + ".md")).write_text(result["md"], encoding="utf-8")
        (folder / (fid + ".json")).write_text(json.dumps(meta), encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": "Could not keep the file: %s" % str(exc)[:100]}
    return {"ok": True, "file": meta}


def text(relay, fid):
    if not ID.match(str(fid or "")):
        return None
    try:
        return (_folder(relay) / (fid + ".md")).read_text(encoding="utf-8")
    except OSError:
        return None


def remove(relay, fid):
    if not ID.match(str(fid or "")):
        return False
    gone = False
    for ext in (".md", ".json"):
        try:
            (_folder(relay) / (fid + ext)).unlink()
            gone = True
        except OSError:
            pass
    return gone


def paths(relay, ids):
    """The converted files for the ids a plan was started with, named after the original file (council.build_pack numbers and copies them)."""
    folder, out = _folder(relay), []
    for fid in [str(i) for i in (ids or [])][:MAX_FILES]:
        meta = _meta(folder / (fid + ".json")) if ID.match(fid) else None
        md = folder / (fid + ".md")
        if meta and md.is_file():
            named = folder / "named" / fid
            named.mkdir(parents=True, exist_ok=True)
            target = named / meta["mdName"]
            target.write_text(md.read_text(encoding="utf-8"), encoding="utf-8")
            out.append(target)
    return out


def consume(relay, ids):
    """The plan started, so its context pack holds copies: drop the staged files."""
    import shutil
    for fid in [str(i) for i in (ids or [])][:MAX_FILES]:
        if ID.match(fid):
            remove(relay, fid)
            shutil.rmtree(str(_folder(relay) / "named" / fid), ignore_errors=True)
