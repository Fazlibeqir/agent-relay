"""Keep the downloaded Agent Relay app up to date from its own GitHub releases.

What it does, in order: ask GitHub for the latest release (a plain public request that carries nothing about you or your projects), and if that
version is newer, download this platform's file, check its SHA-256 against the release's SHA256SUMS.txt, and unpack it into a NEW folder next to
the older ones (the running app is never overwritten). The app then offers "Restart to update". It never restarts by itself: a relay keeps running
while the app restarts, but you decide when.

Only the downloaded app updates. A source checkout (git clone) reports that it cannot, because `git pull` is the right way there.
The three modes live in the app's own settings file: "auto" downloads in the background, "ask" waits until you press Download, "off" never checks
(Check now still works)."""
import hashlib, json, os, pathlib, re, shutil, subprocess, sys, tarfile, tempfile, threading, time, urllib.request, zipfile

import about
import appapi
import updatetrial

API = "https://api.github.com/repos/Fazlibeqir/agent-relay/releases/latest"
DOWNLOAD_PREFIX = about.REPO_URL + "/releases/download/"
ASSETS = {"win32": "AgentRelay-windows-x64.zip", "linux": "AgentRelay-linux-x86_64.tar.gz"}
SUMS = "SHA256SUMS.txt"
MAX_BYTES = 600 * 1024 * 1024
MODES = ("auto", "ask", "off")
CHECK_EVERY = 6 * 3600
UPDATES = appapi.APPDATA / "updates"
LOCK = threading.RLock()
STATE = {"state": "idle", "checkedAt": 0.0, "latest": "", "url": "", "assetUrl": "", "sumsUrl": "", "progress": 0, "error": ""}


def supported():
    """Only the packaged app on a platform that has a release file can update itself."""
    return hasattr(sys, "_MEIPASS") and sys.platform in ASSETS


def parse(version):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:$|[^\d.])", str(version or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def is_newer(latest, current):
    a, b = parse(latest), parse(current)
    return bool(a and b and a > b)          # an unreadable version ("dev", a source checkout) is never "older"


def mode():
    value = appapi.load_config().get("updateMode", "auto")
    return value if value in MODES else "auto"


def set_mode(value):
    if value not in MODES: raise ValueError("Choose automatic, ask first, or off")
    cfg = appapi.load_config(); cfg["updateMode"] = value; appapi.save_config(cfg)
    return value


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "AgentRelay-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read(2_000_000).decode("utf-8"))


def _asset_urls(release):
    """The download links for this platform, only when they really are this project's release files for that tag."""
    tag = str(release.get("tag_name", ""))
    want = ASSETS.get(sys.platform)
    found = {a.get("name"): a.get("browser_download_url", "") for a in release.get("assets", []) if isinstance(a, dict)}
    urls = (found.get(want, ""), found.get(SUMS, ""))
    prefix = DOWNLOAD_PREFIX + tag + "/"
    if not tag or not all(u.startswith(prefix) for u in urls): return None
    return urls


def check(force=False):
    """Ask GitHub whether a newer release exists. Quiet when the mode is off (unless forced) or when it asked recently."""
    with LOCK:
        if not supported(): return status()
        if (mode() == "off" and not force) or (not force and time.time() - STATE["checkedAt"] < 3600): return status()
        if STATE["state"] in ("checking", "downloading"): return status()
        STATE.update(state="checking", error="")
    try:
        release = _get_json(API)
        tag = str(release.get("tag_name", ""))
        urls = _asset_urls(release)
        with LOCK:
            STATE.update(checkedAt=time.time(), latest=tag.lstrip("v"), url=str(release.get("html_url", ""))[:300],
                         assetUrl=(urls or ("", ""))[0], sumsUrl=(urls or ("", ""))[1], state="idle")
            if _offered(STATE["latest"]) and not urls:
                STATE.update(error="The newest release has no file for this computer yet.")
    except Exception as exc:                                         # offline, rate-limited, a bad answer: say so, never crash the app
        with LOCK: STATE.update(state="idle", checkedAt=time.time(), error="Could not check for updates: " + str(exc)[:120])
    if mode() == "auto" and _offered(STATE["latest"]) and STATE["assetUrl"] and not ready_version():
        download()
    return status()


def _offered(version):
    """A newer version that did not fail its first start here (see updatetrial.py)."""
    return is_newer(version, about.version()) and str(version) not in updatetrial.bad()


def _verified():
    """Unpacked, checked updates on disk: {version: exe path}."""
    out = {}
    try: folders = [p for p in UPDATES.iterdir() if p.is_dir() and p.name.startswith("v")]
    except OSError: return out
    for folder in folders:
        try:
            meta = json.loads((folder / ".verified").read_text(encoding="utf-8"))
            exe = (folder / meta["exe"]).resolve()
            exe.relative_to(folder.resolve())
            if exe.is_file() and meta.get("version") == folder.name[1:] and parse(meta["version"]): out[meta["version"]] = str(exe)
        except (OSError, ValueError, KeyError, TypeError): continue
    return out


def ready_version():
    """The newest verified update that is newer than the running app, or ''."""
    best = ""
    for v in _verified():
        if _offered(v) and (not best or is_newer(v, best)): best = v
    return best


def status():
    with LOCK:
        ready = ready_version()
        latest = STATE["latest"]
        newer = _offered(latest) or bool(ready)
        return {"supported": supported(), "current": about.version(), "mode": mode(), "state": STATE["state"], "latest": ready or latest,
                "newer": newer, "ready": ready, "progress": STATE["progress"], "error": STATE["error"], "url": STATE["url"],
                "checkedAt": STATE["checkedAt"], "trial": updatetrial.summary(), "note": "" if supported() else "This copy runs from source. Update it with git pull."}


def _fetch_file(url, dest, limit):
    req = urllib.request.Request(url, headers={"User-Agent": "AgentRelay-updater"})
    done = 0
    with urllib.request.urlopen(req, timeout=30) as response, open(dest, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        if total > limit: raise ValueError("The download is larger than expected.")
        while True:
            chunk = response.read(1 << 20)
            if not chunk: break
            done += len(chunk)
            if done > limit: raise ValueError("The download is larger than expected.")
            out.write(chunk)
            if total:
                with LOCK: STATE["progress"] = min(99, int(done * 100 / total))


def _expected_hash(sums_text, name):
    for line in sums_text.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m and m.group(2) == name: return m.group(1).lower()
    return ""


def _safe_extract(archive, target):
    """Unpack without letting a name escape the folder, and without links."""
    target = pathlib.Path(target).resolve()
    def inside(name):
        dest = (target / name).resolve()
        dest.relative_to(target)                                      # raises ValueError for ../ and absolute paths
        return dest
    if str(archive).endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist(): inside(info.filename)
            z.extractall(target)
    else:
        with tarfile.open(archive) as t:
            for member in t.getmembers():
                if member.issym() or member.islnk() or not (member.isfile() or member.isdir()): raise ValueError("The download contains a link, which is not allowed.")
                inside(member.name)
            t.extractall(target)


def _run_download():
    try:
        with LOCK: url, sums_url, version = STATE["assetUrl"], STATE["sumsUrl"], STATE["latest"]
        name = ASSETS[sys.platform]
        UPDATES.mkdir(parents=True, exist_ok=True)
        work = pathlib.Path(tempfile.mkdtemp(prefix="dl-", dir=str(UPDATES)))
        try:
            sums = work / SUMS
            _fetch_file(sums_url, sums, 1_000_000)
            expected = _expected_hash(sums.read_text(encoding="utf-8", errors="replace"), name)
            if not expected: raise ValueError("The release has no checksum for this file, so it was not installed.")
            archive = work / name
            _fetch_file(url, archive, MAX_BYTES)
            digest = hashlib.sha256()
            with open(archive, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""): digest.update(block)
            if digest.hexdigest() != expected: raise ValueError("The download did not match its checksum, so it was thrown away.")
            unpacked = work / "x"
            unpacked.mkdir()
            _safe_extract(archive, unpacked)
            exe_rel = "AgentRelay/AgentRelay.exe" if sys.platform == "win32" else "AgentRelay/AgentRelay"
            if not (unpacked / exe_rel).is_file(): raise ValueError("The download does not contain the app.")
            (unpacked / ".verified").write_text(json.dumps({"version": version, "exe": exe_rel, "sha256": expected, "at": time.time()}), encoding="utf-8")
            final = UPDATES / ("v" + version)
            if final.exists(): shutil.rmtree(final, ignore_errors=True)
            os.replace(unpacked, final)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        _prune(keep=2)
        with LOCK: STATE.update(state="idle", progress=100, error="")
    except Exception as exc:
        with LOCK: STATE.update(state="idle", progress=0, error="The update could not be downloaded: " + str(exc)[:140])
    finally:
        _release_claim()


def download():
    """Start downloading the newest release in the background. Safe to call twice."""
    with LOCK:
        if not supported() or STATE["state"] == "downloading" or not STATE["assetUrl"] or not _offered(STATE["latest"]): return status()
        if ready_version() or not _claim(): return status()      # another open window is already downloading it
        STATE.update(state="downloading", progress=0, error="")
    threading.Thread(target=_run_download, daemon=True).start()
    return status()


def _claim():
    """One download at a time across every open Agent Relay window (a stale claim older than 20 minutes is ignored)."""
    UPDATES.mkdir(parents=True, exist_ok=True)
    flag = UPDATES / ".downloading"
    try:
        if flag.exists() and time.time() - flag.stat().st_mtime > 1200: flag.unlink()
        os.close(os.open(str(flag), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except OSError:
        return False


def _release_claim():
    try: (UPDATES / ".downloading").unlink()
    except OSError: pass


def _prune(keep):
    versions = sorted(_verified(), key=parse, reverse=True)
    for v in versions[keep:]: shutil.rmtree(UPDATES / ("v" + v), ignore_errors=True)


def relaunch(project=""):
    """Start the downloaded version (same project window), and tell the caller to quit this one. Returns (ok, message)."""
    ready = ready_version()
    if not ready: return False, "No verified update is ready."
    exe = _verified()[ready]
    args = [exe] + (["--relay", str(project)] if project else [])
    updatetrial.begin(ready, project)                                     # the old version stays until the new one has started cleanly
    try:
        flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0       # detached, so it outlives this window
        subprocess.Popen(args, cwd=str(pathlib.Path(exe).parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, start_new_session=(os.name != "nt"))
    except OSError as exc:
        updatetrial.clear()
        return False, "The new version could not be started: " + str(exc)[:120]
    return True, "Version " + ready + " is starting. The old version is removed once it has started cleanly. Other open project windows stay on the old version until you close and reopen them."


def start_background():
    """Check shortly after start and then every few hours (the packaged app only)."""
    if not supported(): return
    def loop():
        time.sleep(25)
        while True:
            try:
                if mode() != "off": check()
            except Exception: pass
            time.sleep(CHECK_EVERY)
    threading.Thread(target=loop, daemon=True).start()
