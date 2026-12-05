"""Azure AI Speech voices for Talk, on the person's own Azure resource (#53).

The person creates a Speech resource (the free F0 tier has 500,000 neural characters a month), pastes its key and region here, and Agent Relay sends the sentences it reads aloud straight to
that resource. There is no shared key and no shared budget: every character counts against the person's own allowance, and Agent Relay also keeps its own monthly count and stops at a limit
the person sets (default 400,000, below the free allowance).

- Several resources ("profiles") can be connected; each has its own key, region, limit, count and pause. One is the active one. A limit or error on one never touches another.
- The key is stored only on this computer, outside any project: encrypted for the signed-in Windows user (DPAPI) on Windows, in a file only the user can read elsewhere. It is never written to
  a project file, a log, an error message or an export, and never sent anywhere but the person's own Azure endpoint.
- Nothing is read aloud by Azure unless the person turned it on. If Azure is unavailable or says a limit was reached, the reply stays on the screen as text, the reason is shown, and the person
  can retry. Nothing falls back to another voice or to a paid tier by itself.
"""
import base64
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from xml.sax.saxutils import escape

import appapi

DEFAULT_LIMIT = 400_000                 # characters a month: under the 500,000 the free F0 tier gives
MAX_TEXT = 3000                         # characters in one request
PAUSE_SECONDS = 300                     # how long a "too many requests / limit" answer from Azure pauses that resource when it names no time
TIMEOUT = 20
NAME_MAX = 40
FORMAT = "audio-24khz-48kbitrate-mono-mp3"
USER_AGENT = "AgentRelay-Talk"
# voices Microsoft lists for the languages Talk is checked in; used only when the person's resource really offers them (the list is read from the resource)
PREFERRED = {"en": ["en-US-EmmaMultilingualNeural", "en-US-AvaMultilingualNeural", "en-US-JennyNeural"], "sq": ["sq-AL-AnilaNeural", "sq-AL-IlirNeural"], "mk": ["mk-MK-MarijaNeural", "mk-MK-AleksandarNeural"]}
LOCALES = {"en": "en-US", "sq": "sq-AL", "mk": "mk-MK"}
SETUP_URL = "https://learn.microsoft.com/en-us/azure/ai-services/speech-service/get-started-text-to-speech"
LOCK = threading.RLock()


# ---------------------------------------------------------------- where things are kept
def _dir():
    p = appapi.APPDATA
    p.mkdir(parents=True, exist_ok=True)
    return p


def _read(name, default):
    try:
        return json.loads((_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(name, data, private=False):
    path = _dir() / name
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    if private and os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(str(tmp), str(path))


def _config():
    cfg = _read("azure-speech.json", {})
    cfg.setdefault("profiles", [])
    cfg.setdefault("active", "")
    return cfg


# ---------------------------------------------------------------- the key: never in the settings file
def _dpapi(data, protect):
    """Windows' own per-user encryption (DPAPI): only the signed-in Windows user on this computer can undo it."""
    import ctypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]
    src = ctypes.create_string_buffer(data, len(data))
    inb = Blob(len(data), ctypes.cast(src, ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inb), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("the key could not be %s" % ("protected" if protect else "read"))
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def storage_kind():
    return "windows" if os.name == "nt" else "file"


def _seal(key):
    raw = key.encode("utf-8")
    return base64.b64encode(_dpapi(raw, True) if os.name == "nt" else raw).decode("ascii")


def _unseal(blob):
    raw = base64.b64decode(blob)
    return (_dpapi(raw, False) if os.name == "nt" else raw).decode("utf-8")


def _keys():
    return _read("azure-speech.keys", {})


def get_key(pid):
    blob = _keys().get(pid)
    if not blob:
        return ""
    try:
        return _unseal(blob)
    except (OSError, ValueError):
        return ""


def _put_key(pid, key):
    keys = _keys()
    if key:
        keys[pid] = _seal(key)
    else:
        keys.pop(pid, None)
    _write("azure-speech.keys", keys, private=True)


def redact(text, key=""):
    """Anything that may be shown or logged, with the key (and anything shaped like one) taken out."""
    text = str(text or "")
    if key:
        text = text.replace(key, "***")
    return re.sub(r"\b[0-9A-Za-z]{32,}\b", "***", text)


# ---------------------------------------------------------------- how much was used
def month():
    return time.strftime("%Y-%m")


def used(pid, when=None):
    return int(((_read("azure-speech-usage.json", {}).get(pid) or {}).get(when or month())) or 0)


def _add_usage(pid, chars):
    with LOCK:
        data = _read("azure-speech-usage.json", {})
        row = data.setdefault(pid, {})
        row[month()] = int(row.get(month(), 0)) + int(chars)
        for old in sorted(row)[:-12]:
            row.pop(old, None)
        _write("azure-speech-usage.json", data)


# ---------------------------------------------------------------- talking to Azure (the one place that touches the network)
def _http(method, url, headers, body=None, timeout=TIMEOUT):
    """(status, response headers, body bytes). Tests replace this."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()


def _host(region):
    return "https://%s.tts.speech.microsoft.com" % region


def _check_region(region):
    region = (region or "").strip().lower()
    return region if re.fullmatch(r"[a-z0-9]{3,30}", region) else ""


# ---------------------------------------------------------------- the connected resources
def _find(cfg, pid):
    return next((p for p in cfg["profiles"] if p["id"] == pid), None)


def _public(p, active):
    pid = p["id"]
    limit = int(p.get("monthlyLimit") or DEFAULT_LIMIT)
    count = used(pid)
    pause = p.get("pausedUntil") or 0
    return {"id": pid, "name": p["name"], "region": p["region"], "hasKey": bool(get_key(pid)), "monthlyLimit": limit, "used": count, "remaining": max(0, limit - count), "month": month(),
            "active": pid == active, "paused": {"reason": p.get("pausedReason", ""), "until": pause} if pause > time.time() or p.get("pausedReason") == "key" else None,
            "voices": p.get("voices") or {}, "voiceCount": p.get("voiceCount", 0), "tested": p.get("tested", 0)}


def status():
    cfg = _config()
    return {"ok": True, "storage": storage_kind(), "defaultLimit": DEFAULT_LIMIT, "setupUrl": SETUP_URL, "free": 500_000, "active": cfg["active"],
            "profiles": [_public(p, cfg["active"]) for p in cfg["profiles"]]}


def save(name, region, key="", limit=None, pid=""):
    """Connect a resource (or change one: leave the key empty to keep the stored one). The key is checked for shape only; test() asks Azure."""
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:NAME_MAX]
    region = _check_region(region)
    key = str(key or "").strip()
    if not name:
        return {"ok": False, "error": "Give this resource a name, for example Personal."}
    if not region:
        return {"ok": False, "error": "The region is a short name such as westeurope or eastus (it is on the resource's Keys and Endpoint page)."}
    if key and not re.fullmatch(r"[0-9A-Za-z]{20,120}", key):
        return {"ok": False, "error": "That does not look like an Azure key (letters and numbers only, 32 characters for most resources). Copy KEY 1 from the Keys and Endpoint page."}
    try:
        limit = DEFAULT_LIMIT if limit in (None, "") else int(limit)
    except (TypeError, ValueError):
        return {"ok": False, "error": "The monthly limit is a whole number of characters."}
    if not 1000 <= limit <= 50_000_000:
        return {"ok": False, "error": "The monthly limit is between 1,000 and 50,000,000 characters."}
    with LOCK:
        cfg = _config()
        existing = _find(cfg, pid) if pid else None
        if pid and not existing:
            return {"ok": False, "error": "unknown resource"}
        if not existing and not key:
            return {"ok": False, "error": "Paste the key of the Speech resource."}
        if any(p["name"].lower() == name.lower() and p is not existing for p in cfg["profiles"]):
            return {"ok": False, "error": "There is already a resource called %s." % name}
        if existing:
            changed = (existing["region"] != region) or bool(key)
            existing.update(name=name, region=region, monthlyLimit=limit)
            if changed:
                existing.update(pausedUntil=0, pausedReason="", voices={}, voiceCount=0, tested=0)
            profile = existing
        else:
            profile = {"id": "az" + uuid.uuid4().hex[:8], "name": name, "region": region, "monthlyLimit": limit, "created": time.time()}
            cfg["profiles"].append(profile)
            if not cfg["active"]:
                cfg["active"] = profile["id"]
        if key:
            _put_key(profile["id"], key)
        _write("azure-speech.json", cfg)
        return {"ok": True, "id": profile["id"]}


def disconnect(pid):
    """Forget the resource: its key and its profile are deleted from this computer (nothing is changed at Azure)."""
    with LOCK:
        cfg = _config()
        if not _find(cfg, pid):
            return {"ok": False, "error": "unknown resource"}
        cfg["profiles"] = [p for p in cfg["profiles"] if p["id"] != pid]
        if cfg["active"] == pid:
            cfg["active"] = cfg["profiles"][0]["id"] if cfg["profiles"] else ""
        _put_key(pid, "")
        usage = _read("azure-speech-usage.json", {})
        usage.pop(pid, None)
        _write("azure-speech-usage.json", usage)
        _write("azure-speech.json", cfg)
        return {"ok": True}


def set_active(pid):
    with LOCK:
        cfg = _config()
        if not _find(cfg, pid):
            return {"ok": False, "error": "unknown resource"}
        cfg["active"] = pid
        _write("azure-speech.json", cfg)
        return {"ok": True}


def set_limit(pid, limit):
    with LOCK:
        cfg = _config()
        p = _find(cfg, pid)
        if not p:
            return {"ok": False, "error": "unknown resource"}
    return save(p["name"], p["region"], "", limit, pid)


def _pause(pid, reason, seconds):
    with LOCK:
        cfg = _config()
        p = _find(cfg, pid)
        if p:
            p.update(pausedReason=reason, pausedUntil=time.time() + seconds if seconds else 0)
            _write("azure-speech.json", cfg)


def retry(pid):
    """The person says try again: the pause is lifted; the next sentence asks Azure."""
    with LOCK:
        cfg = _config()
        p = _find(cfg, pid)
        if not p:
            return {"ok": False, "error": "unknown resource"}
        p.update(pausedReason="", pausedUntil=0)
        _write("azure-speech.json", cfg)
        return {"ok": True}


# ---------------------------------------------------------------- what Azure said, in plain words
def _explain(status, body, region, retry_after=0):
    """(code, sentence) for an answer that is not a success. The words never contain the key."""
    if status in (401, 403):
        return "key", "Azure did not accept the key for %s. Check that the key and the region belong to the same Speech resource, or paste the key again." % region
    if status == 429:
        wait = "Try again in about %d minutes." % max(1, round((retry_after or PAUSE_SECONDS) / 60)) if (retry_after or PAUSE_SECONDS) < 3600 else "Try again later."
        return "quota", "Azure says this resource reached its limit (the free tier's monthly allowance or too many requests at once). Replies stay as text. " + wait
    if status == 400:
        return "request", "Azure could not use that voice or text (%s)." % redact(body[:160].decode("utf-8", "replace") if isinstance(body, bytes) else body)
    if status in (404, 410):
        return "region", "Azure did not find a Speech service in %s. Check the region name." % region
    return "down", "Azure Speech is not answering right now (error %s). Replies stay as text; try again in a moment." % status


def _headers(key):
    return {"Ocp-Apim-Subscription-Key": key, "User-Agent": USER_AGENT}


def test(pid):
    """Asks the resource for its voice list (free): proves the key and region work and tells which voices it offers. Counts no characters."""
    cfg = _config()
    p = _find(cfg, pid)
    key = get_key(pid) if p else ""
    if not p or not key:
        return {"ok": False, "code": "key", "error": "Paste the key first."}
    try:
        status_code, headers, body = _http("GET", _host(p["region"]) + "/cognitiveservices/voices/list", _headers(key))
    except (OSError, ValueError) as ex:
        return {"ok": False, "code": "offline", "error": "Could not reach Azure: %s" % redact(ex, key)}
    if status_code != 200:
        code, text = _explain(status_code, body, p["region"], _retry_after(headers))
        return {"ok": False, "code": code, "error": text}
    try:
        voices = json.loads(body.decode("utf-8"))
    except ValueError:
        return {"ok": False, "code": "down", "error": "Azure answered, but not with a voice list."}
    mine = {}
    for lang, locale in LOCALES.items():
        names = [v.get("ShortName") for v in voices if str(v.get("Locale", "")).lower().startswith(lang + "-")]
        pick = next((n for n in PREFERRED[lang] if n in names), None) or (names[0] if names else None)
        mine[lang] = {"voice": pick, "offered": names[:12], "locale": next((v.get("Locale") for v in voices if v.get("ShortName") == pick), locale)}
    with LOCK:
        cfg = _config()
        q = _find(cfg, pid)
        if q:
            q.update(voices=mine, voiceCount=len(voices), tested=time.time(), pausedReason="" if q.get("pausedReason") == "key" else q.get("pausedReason", ""))
            if q.get("pausedReason") == "":
                q["pausedUntil"] = 0
            _write("azure-speech.json", cfg)
    return {"ok": True, "voiceCount": len(voices), "voices": mine, "region": p["region"]}


def _retry_after(headers):
    for k, v in (headers or {}).items():
        if k.lower() == "retry-after":
            try:
                return max(1, min(3600, int(float(v))))
            except ValueError:
                return 0
    return 0


def pick_voice(profile, lang):
    mine = (profile.get("voices") or {}).get(lang) or {}
    if mine.get("voice"):
        return mine["voice"], mine.get("locale") or LOCALES.get(lang, "en-US")
    return (PREFERRED.get(lang) or PREFERRED["en"])[0], LOCALES.get(lang, "en-US")


def ssml(text, voice, locale):
    return ("<speak version='1.0' xml:lang='%s' xmlns='http://www.w3.org/2001/10/synthesis'><voice name='%s'>%s</voice></speak>"
            % (escape(locale, {"'": "&apos;"}), escape(voice, {"'": "&apos;"}), escape(text)))


def speak(text, lang="en", pid=""):
    """One sentence to audio on the chosen resource. Returns (info, audio bytes or None). info["ok"] is False with a plain-words error and a code (key, quota, limit, paused, offline,
    down, region, request, off); the characters are counted only for a sentence that was really spoken. A resource that is paused or over its limit is not asked."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()[:MAX_TEXT]
    lang = lang if lang in LOCALES else "en"
    if not text:
        return {"ok": False, "code": "empty", "error": "Nothing to read."}, None
    cfg = _config()
    p = _find(cfg, pid or cfg["active"])
    if not p:
        return {"ok": False, "code": "off", "error": "No Azure Speech resource is connected."}, None
    key = get_key(p["id"])
    if not key:
        return {"ok": False, "code": "key", "error": "The key for %s is missing: paste it again." % p["name"], "resource": p["id"]}, None
    pause = p.get("pausedUntil") or 0
    if pause > time.time() or p.get("pausedReason") == "key":
        return {"ok": False, "code": "paused", "reason": p.get("pausedReason", ""), "until": pause, "resource": p["id"],
                "error": "Speech from %s is paused (%s). Replies stay as text. Use Try again when you are ready." % (p["name"], {"quota": "Azure reported a limit", "key": "the key was refused", "down": "Azure was not answering"}.get(p.get("pausedReason"), "paused"))}, None
    limit = int(p.get("monthlyLimit") or DEFAULT_LIMIT)
    if used(p["id"]) + len(text) > limit:
        return {"ok": False, "code": "limit", "resource": p["id"], "used": used(p["id"]), "limit": limit,
                "error": "%s reached the monthly limit you set (%s of %s characters). Replies stay as text. Raise the limit in the settings to read more aloud." % (p["name"], format(used(p["id"]), ","), format(limit, ","))}, None
    voice, locale = pick_voice(p, lang)
    headers = {**_headers(key), "Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": FORMAT}
    started = time.time()
    try:
        status_code, answer_headers, body = _http("POST", _host(p["region"]) + "/cognitiveservices/v1", headers, ssml(text, voice, locale).encode("utf-8"))
    except (OSError, ValueError) as ex:
        return {"ok": False, "code": "offline", "resource": p["id"], "error": "Could not reach Azure (%s). Replies stay as text; try again in a moment." % redact(ex, key)}, None
    if status_code != 200 or not body:
        code, why = _explain(status_code, body, p["region"], _retry_after(answer_headers))
        if code in ("key", "quota"):
            _pause(p["id"], code, 0 if code == "key" else (_retry_after(answer_headers) or PAUSE_SECONDS))
        elif code == "down":
            _pause(p["id"], "down", 30)                                  # a short rest, so a broken connection is not asked for every sentence
        return {"ok": False, "code": code, "resource": p["id"], "error": why}, None
    _add_usage(p["id"], len(text))
    return {"ok": True, "resource": p["id"], "voice": voice, "chars": len(text), "used": used(p["id"]), "limit": limit, "ms": int((time.time() - started) * 1000)}, body
