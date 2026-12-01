"""Live speech to text for the Talk button, without the browser's own speech service.

The app's window (Edge WebView2) has no speech service, so the browser's SpeechRecognition always fails there with "network". Instead this module
listens to the computer's default microphone itself, with the recognizer Windows already has (System.Speech: offline, no download, no key), and
streams what it hears to the page as it happens:

    hyp    the words so far, while the person is still talking (shown live in the box)
    final  a finished sentence (the person paused): the page sends it
    ready / end / error   the engine's state

The page starts it once, polls /api/speech/live/events a few times a second, and stops it when the person turns Talk off. A watchdog stops it (and
closes the microphone) when the page stops polling. Nothing is recorded or kept. Windows' recognizer only understands the languages Windows has a
recognizer for; the page is told which.

Other languages (Albanian, Macedonian, ...) use an optional add-on the person sets up once: whisper.cpp (a small program) and one Whisper model, downloaded
to the app's own folder, checked against the checksums pinned below, and run on this computer. The page records the microphone, cuts the recording at the
pauses and sends each sentence here as a small WAV file."""
import atexit, hashlib, http.client, json, os, pathlib, re, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.request, uuid, zipfile

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
IDLE_STOP_SECONDS = 30           # no page asking for events: close the microphone
MAX_EVENTS = 400
END_SILENCE_MS = 800             # how long a pause ends a sentence
_cache = {"at": 0.0, "langs": None}
_CACHE_SECONDS = 600
_RETRY_SECONDS = 15
_lock = threading.Lock()

LIST_PS = r"""
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Speech
$names = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | ForEach-Object { $_.Culture.Name }
[Console]::Out.WriteLine((ConvertTo-Json -Compress -InputObject @($names)))
"""

LIVE_PS = r"""
param([string]$Culture, [string]$Wav = "", [int]$EndSilenceMs = 800, [int]$ParentPid = 0)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
function Emit($o) { [Console]::Out.WriteLine((ConvertTo-Json -Compress -InputObject $o)); [Console]::Out.Flush() }
$engine = $null
try {
  Add-Type -AssemblyName System.Speech
  $all = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()
  $info = $all | Where-Object { $_.Culture.Name -eq $Culture } | Select-Object -First 1
  if (-not $info) {
    $lang = $Culture.Split('-')[0]
    $info = $all | Where-Object { $_.Culture.TwoLetterISOLanguageName -eq $lang } | Select-Object -First 1
  }
  if (-not $info) { Emit @{ t = 'error'; code = 'no-recognizer'; message = 'no recognizer' }; exit 0 }
  $engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine($info)
  $engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
  $engine.EndSilenceTimeout = [TimeSpan]::FromMilliseconds($EndSilenceMs)
  $engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds($EndSilenceMs + 500)
  Register-ObjectEvent -InputObject $engine -EventName SpeechHypothesized -SourceIdentifier hyp | Out-Null
  Register-ObjectEvent -InputObject $engine -EventName SpeechRecognized -SourceIdentifier fin | Out-Null
  Register-ObjectEvent -InputObject $engine -EventName RecognizeCompleted -SourceIdentifier done | Out-Null
  if ($Wav) { $engine.SetInputToWaveFile($Wav) } else { $engine.SetInputToDefaultAudioDevice() }
  $engine.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
  Emit @{ t = 'ready'; culture = $info.Culture.Name }
  $running = $true
  while ($running) {
    $ev = Wait-Event -Timeout 2
    # the app that started this is gone (closed or killed): close the microphone too
    if ($ParentPid -gt 0 -and -not (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue)) { $running = $false; continue }
    if ($null -eq $ev) { continue }
    switch ($ev.SourceIdentifier) {
      'hyp'  { Emit @{ t = 'hyp'; text = $ev.SourceEventArgs.Result.Text } }
      'fin'  { Emit @{ t = 'final'; text = $ev.SourceEventArgs.Result.Text; confidence = [math]::Round($ev.SourceEventArgs.Result.Confidence, 2) } }
      'done' { Emit @{ t = 'end' }; $running = $false }
    }
    Remove-Event -EventIdentifier $ev.EventIdentifier -ErrorAction SilentlyContinue
  }
} catch {
  Emit @{ t = 'error'; code = 'failed'; message = $_.Exception.Message }
} finally {
  if ($engine) { try { $engine.RecognizeAsyncCancel() } catch {} ; $engine.Dispose() }
}
"""


def _powershell_file(script):
    fd, name = tempfile.mkstemp(suffix=".ps1", prefix="relay-speech-"); os.close(fd)
    path = pathlib.Path(name)
    path.write_text("﻿" + script, encoding="utf-8")
    return path


def languages(refresh=False):
    """The language codes Windows can recognise (for example ["en-US"]); [] when it cannot (other systems, or the speech component is missing)."""
    if sys.platform != "win32": return []
    with _lock:
        if not refresh and _cache["langs"] is not None and time.time() - _cache["at"] < _CACHE_SECONDS: return list(_cache["langs"])
    path = None; failed = False
    try:
        path = _powershell_file(LIST_PS)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(path)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30, creationflags=NO_WINDOW)
        if r.returncode != 0: raise ValueError("discovery failed")
        langs = [x for x in json.loads((r.stdout or "").strip() or "[]") if isinstance(x, str)]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        langs = []; failed = True
    finally:
        if path:
            try: path.unlink()
            except OSError: pass
    with _lock:
        # a real answer (even "none installed") is kept for ten minutes; a failed attempt is retried within seconds
        _cache.update(at=time.time() - (_CACHE_SECONDS - _RETRY_SECONDS if failed else 0), langs=langs)
    return list(langs)


def supports(lang, langs=None):
    langs = languages() if langs is None else langs
    lang = (lang or "").strip()
    return lang in langs or any(x.split("-")[0].lower() == lang.split("-")[0].lower() for x in langs)


def status(lang=""):
    langs = languages()
    windows = bool(langs) and (not lang or supports(lang, langs))
    whisper = whisper_installed() and (not lang or whisper_supports(lang))
    return {"ok": True, "engine": "windows" if windows else "whisper" if whisper else "", "languages": langs, "ready": windows or whisper, "live": LIVE.running(),
            "whisper": whisper_info(), "whisperCanServe": bool(not lang or whisper_supports(lang))}


# ---------------------------------------------------------------- the Whisper add-on (languages Windows cannot recognise)
WHISPER = {
    "binary": {"name": "whisper-bin-x64.zip", "bytes": 9168428,
               "url": "https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip",
               "sha256": "ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b"},
    "model": {"name": "ggml-small-q5_1.bin", "bytes": 190085487,
              "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin",
              "sha256": "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb"},
}
WHISPER_LANGS = ("sq", "mk", "en", "de", "tr", "fr", "it", "es", "sr", "bg", "hr", "bs", "el", "ru", "uk", "pt", "nl", "pl", "ro", "hu", "cs", "sl", "sk", "ar")
MAX_WAV_BYTES = 16000 * 2 * 60 + 4096              # one sentence, 16 kHz, 16 bit, mono, at most a minute
WHISPER_TIMEOUT = 180
_install = {"state": "idle", "step": "", "done": 0, "total": 0, "error": ""}
_install_lock = threading.Lock()


def whisper_dir():
    import appapi
    return pathlib.Path(appapi.APPDATA) / "speech" / "whisper"


def whisper_paths():
    """(whisper-cli, model) when the add-on is set up, else (None, None)."""
    d = whisper_dir()
    cli = next((p for p in d.rglob("whisper-cli.exe")), None) if d.is_dir() else None
    model = d / WHISPER["model"]["name"]
    return (cli, model) if cli and model.is_file() and model.stat().st_size == WHISPER["model"]["bytes"] else (None, None)


def whisper_installed():
    return whisper_paths()[0] is not None


def whisper_supports(lang):
    code = (lang or "").split("-")[0].lower()
    return code == "auto" or code in WHISPER_LANGS


def whisper_info():
    total = WHISPER["binary"]["bytes"] + WHISPER["model"]["bytes"]
    with _install_lock:
        inst = dict(_install)
    return {"installed": whisper_installed(), "downloadBytes": total, "files": [
        {"name": WHISPER[k]["name"], "bytes": WHISPER[k]["bytes"], "url": WHISPER[k]["url"], "sha256": WHISPER[k]["sha256"]} for k in ("binary", "model")], "install": inst}


def _set(**kw):
    with _install_lock:
        _install.update(kw)


def _download(item, dest, step):
    """Stream one pinned file to dest, checking its checksum as it arrives. Raises ValueError when it is not exactly the file that was pinned."""
    if not item["url"].startswith("https://"): raise ValueError("refusing a download that is not https")
    h = hashlib.sha256(); got = 0
    req = urllib.request.Request(item["url"], headers={"User-Agent": "AgentRelay-speech-setup"})
    part = dest.with_suffix(dest.suffix + ".part")
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk: break
                f.write(chunk); h.update(chunk); got += len(chunk)
                _set(step=step, done=got, total=item["bytes"])
                if got > item["bytes"] * 1.05: raise ValueError("%s is larger than expected" % item["name"])
        if got != item["bytes"] or h.hexdigest() != item["sha256"]:
            raise ValueError("%s does not match the file this version of Agent Relay expects (got %d bytes). Nothing was installed." % (item["name"], got))
        os.replace(str(part), str(dest))
    finally:
        try: part.unlink()
        except OSError: pass


def _unzip(archive, folder):
    root = folder.resolve()
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            target = (folder / info.filename).resolve()
            if root != target and root not in target.parents: raise ValueError("the archive tries to write outside its folder")
        z.extractall(folder)


def _install_worker():
    d = whisper_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        zip_path = d / WHISPER["binary"]["name"]
        _download(WHISPER["binary"], zip_path, "Downloading the speech program (whisper.cpp)")
        _set(step="Unpacking the speech program", done=0, total=0)
        _unzip(zip_path, d / "bin")
        try: zip_path.unlink()
        except OSError: pass
        _download(WHISPER["model"], d / WHISPER["model"]["name"], "Downloading the Albanian/Macedonian/multilingual speech model")
        if not whisper_installed(): raise ValueError("the speech program was not found after unpacking")
        _set(state="done", step="Ready", error="")
    except (ValueError, OSError, zipfile.BadZipFile) as ex:
        _set(state="error", step="", error=str(ex))
    except Exception as ex:                                   # a network error of any kind must end in a message, not a stuck page
        _set(state="error", step="", error="Download failed: %s" % ex)


def whisper_install():
    """Start the one-time download (in the background). Returns at once; the page polls whisper_info()["install"]."""
    if sys.platform != "win32": return {"ok": False, "error": "The Whisper add-on is set up for Windows only for now."}
    if whisper_installed(): return {"ok": True, "state": "done"}
    with _install_lock:
        if _install["state"] == "downloading": return {"ok": True, "state": "downloading"}
        _install.update(state="downloading", step="Starting", done=0, total=0, error="")
    threading.Thread(target=_install_worker, daemon=True).start()
    return {"ok": True, "state": "downloading"}


class WhisperServer:
    """whisper.cpp's own small web server, kept running on this computer only (127.0.0.1, a free port) so the model is loaded once instead of for every sentence.
    It starts on the first sentence, stops after ten idle minutes and when the app closes. If it cannot start, each sentence is done with the command line program."""
    IDLE_SECONDS = 600

    def __init__(self):
        self.proc = None; self.port = 0; self.last_used = 0.0; self.lock = threading.Lock(); self.watch = None

    def running(self):
        return bool(self.proc and self.proc.poll() is None)

    def _free_port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

    def ensure(self):
        """Start it if needed. Returns the port, or 0 when it could not be started."""
        with self.lock:
            if self.running(): return self.port
            cli, model = whisper_paths()
            server = cli.with_name("whisper-server.exe") if cli else None
            if not server or not server.is_file(): return 0
            port = self._free_port()
            args = [str(server), "-m", str(model), "--host", "127.0.0.1", "--port", str(port), "-t", str(max(2, (os.cpu_count() or 4) // 2)), "-nt", "-l", "auto"]
            try:
                self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, cwd=str(server.parent))
            except OSError:
                self.proc = None; return 0
            self.port = port
            for _ in range(120):                                    # the model takes a few seconds to load
                if self.proc.poll() is not None: self.proc = None; return 0
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5): break
                except OSError: time.sleep(0.5)
            else:
                self.stop_locked(); return 0
            self.last_used = time.time()
            if not self.watch or not self.watch.is_alive():
                self.watch = threading.Thread(target=self._watch, daemon=True); self.watch.start()
            return port

    def _watch(self):
        while self.running():
            if time.time() - self.last_used > self.IDLE_SECONDS: self.stop(); return
            time.sleep(10)

    def transcribe(self, wav_bytes, code):
        """{text, logprob, nospeech, detected, detectedProb} for one sentence, or None when the server could not do it."""
        port = self.ensure()
        if not port: return None
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in (("temperature", "0.0"), ("response_format", "verbose_json"), ("language", code)):
            parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, k, v)).encode())
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"speech.wav\"\r\nContent-Type: audio/wav\r\n\r\n" % boundary).encode() + wav_bytes + b"\r\n")
        parts.append(("--%s--\r\n" % boundary).encode())
        body = b"".join(parts)
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WHISPER_TIMEOUT)
            conn.request("POST", "/inference", body, {"Content-Type": "multipart/form-data; boundary=" + boundary})
            r = conn.getresponse(); data = r.read(); conn.close()
            if r.status != 200: return None
            self.last_used = time.time()
            doc = json.loads(data.decode("utf-8", "replace"))
            segs = [s for s in (doc.get("segments") or []) if isinstance(s, dict)]
            lp = [float(s["avg_logprob"]) for s in segs if isinstance(s.get("avg_logprob"), (int, float))]
            ns = [float(s["no_speech_prob"]) for s in segs if isinstance(s.get("no_speech_prob"), (int, float))]
            return {"text": str(doc.get("text", "")), "logprob": (sum(lp) / len(lp)) if lp else None, "nospeech": max(ns) if ns else 0.0,
                    "detected": doc.get("detected_language") or "", "detectedProb": doc.get("detected_language_probability")}
        except (OSError, ValueError, http.client.HTTPException):
            return None

    def stop_locked(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            try: p.terminate(); p.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try: p.kill()
                except OSError: pass

    def stop(self):
        with self.lock: self.stop_locked()


WHISPER_SERVER = WhisperServer()
atexit.register(WHISPER_SERVER.stop)


_NOISE = re.compile(r"^[\s\[\]\(\)\*\u266a\u266b.,!?-]*$|^\[?(blank_audio|silence|music|applause|noise)\]?$|^\((silence|music|noise|applause)\)$", re.I)


def _loudness(data):
    """Root-mean-square level of a 16 bit WAV, 0 to 1. Whisper invents words for silence, so silent recordings never reach it."""
    import array, io, wave
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            if w.getsampwidth() != 2: return 1.0
            frames = w.readframes(w.getnframes())
    except (wave.Error, EOFError):
        return 1.0                                                          # not ours to judge: let the program say what is wrong
    samples = array.array("h"); samples.frombytes(frames[: len(frames) - len(frames) % 2])
    if not samples: return 0.0
    step = samples[::4] if len(samples) > 8000 else samples
    return (sum(x * x for x in step) / len(step)) ** 0.5 / 32768.0


MIN_LOUDNESS = 0.003
LOW_LOGPROB = -1.0           # Whisper's average log-probability per token; clear speech is around -0.1 to -0.4, noise and wrong-language guesses fall below -1
NO_SPEECH_PROB = 0.6


CODES = {"english": "en", "albanian": "sq", "macedonian": "mk", "german": "de", "turkish": "tr", "french": "fr", "italian": "it", "spanish": "es", "serbian": "sr"}


def wrong_language(code, served):
    """The name of the language Whisper clearly heard when it is not the one the person set (forcing the wrong language gives confident-looking nonsense). '' otherwise, and never in auto mode."""
    if code == "auto": return ""
    heard = CODES.get(str(served.get("detected") or "").lower(), "")
    prob = served.get("detectedProb")
    return str(served.get("detected")).capitalize() if heard and heard != code and isinstance(prob, (int, float)) and prob >= 0.7 else ""


def math_exp(x):
    import math
    return math.exp(max(-20.0, min(0.0, x)))


def is_unsure(served):
    """True when Whisper itself says it is not sure what it heard (so the app says so instead of guessing)."""
    lp = served.get("logprob")
    if lp is not None and lp < LOW_LOGPROB: return True
    return float(served.get("nospeech") or 0.0) > NO_SPEECH_PROB and len(served.get("text", "").split()) < 4


def whisper_transcribe(data, lang):
    """Understand one recorded sentence (a 16 kHz mono WAV) with the add-on. Returns {ok, text, engine, lang} or {ok: False, error, code}."""
    if not data or len(data) > MAX_WAV_BYTES or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return {"ok": False, "code": "bad-audio", "error": "The recording is empty, too long or not a WAV file."}
    code = (lang or "en").split("-")[0].lower()
    if code != "auto" and code not in WHISPER_LANGS: return {"ok": False, "code": "language", "error": "The speech add-on does not know %s." % lang}
    cli, model = whisper_paths()
    if not cli: return {"ok": False, "code": "not-installed", "error": "The speech add-on is not set up yet."}
    if _loudness(data) < MIN_LOUDNESS: return {"ok": False, "code": "no-speech", "error": "I could not make out any words."}
    served = WHISPER_SERVER.transcribe(data, code)
    if isinstance(served, str): served = {"text": served, "logprob": None, "nospeech": 0.0}        # (an older caller)
    if served is not None:
        text = re.sub(r"\s+", " ", served["text"]).strip()
        if not text or _NOISE.match(text): return {"ok": False, "code": "no-speech", "error": "I could not make out any words."}
        lang_out = {"english": "en", "albanian": "sq", "macedonian": "mk"}.get(str(served.get("detected", "")).lower(), served.get("detected") or code)
        info = {"engine": "whisper", "lang": lang_out, "confidence": round(math_exp(served["logprob"]), 2) if served.get("logprob") is not None else None}
        wrong = wrong_language(code, served)
        if wrong or is_unsure(served):
            return {"ok": False, "code": "low-confidence", "heard": text, "error": ("That sounded like %s, but the language is set to something else. " % wrong + "Change the language (or use Auto) and say it again.") if wrong else "I did not catch that.", **info}
        return {"ok": True, "text": text, **info}
    fd, name = tempfile.mkstemp(suffix=".wav", prefix="relay-whisper-"); os.close(fd)
    wav = pathlib.Path(name)
    try:
        wav.write_bytes(data)
        args = [str(cli), "-m", str(model), "-f", str(wav), "-l", code, "-nt", "-np", "-t", str(max(2, (os.cpu_count() or 4) // 2))]
        try:
            r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=WHISPER_TIMEOUT, creationflags=NO_WINDOW, cwd=str(cli.parent))
        except subprocess.TimeoutExpired:
            return {"ok": False, "code": "timeout", "error": "Understanding the recording took too long."}
        except OSError as ex:
            return {"ok": False, "code": "failed", "error": "Could not start the speech program: %s" % ex}
        if r.returncode != 0:
            return {"ok": False, "code": "failed", "error": "The speech program failed: " + ((r.stderr or r.stdout or "").strip()[-200:] or "no message")}
        text = re.sub(r"\s+", " ", r.stdout or "").strip()
        if not text or _NOISE.match(text): return {"ok": False, "code": "no-speech", "error": "I could not make out any words."}
        return {"ok": True, "text": text, "engine": "whisper", "lang": code}
    finally:
        try: wav.unlink()
        except OSError: pass


class Live:
    """One live listening session at a time (there is one microphone and one person)."""

    def __init__(self):
        self.proc = None; self.script = None; self.events = []; self.next = 0; self.last_poll = 0.0; self.lang = ""
        self.muted = False; self.drop_until = 0.0
        self.lock = threading.Lock(); self.watchdog = None

    def running(self):
        p = self.proc
        return bool(p and p.poll() is None)

    def _add(self, ev, proc=None):
        with self.lock:
            if proc is not None and self.proc is not proc: return              # a replaced session's reader
            if ev.get("t") in ("hyp", "final") and (self.muted or time.time() < self.drop_until): return     # the AI's own voice, still being understood
            self.next += 1
            ev["n"] = self.next
            self.events.append(ev)
            del self.events[:-MAX_EVENTS]

    def _read(self, proc):
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line: continue
                try: ev = json.loads(line)
                except ValueError: continue
                if isinstance(ev, dict) and ev.get("t") in ("ready", "hyp", "final", "end", "error"): self._add(ev, proc)
        except (OSError, ValueError):
            pass
        if self.proc is proc and not any(e.get("t") in ("end", "error") for e in self.events[-3:]):
            self._add({"t": "end"}, proc)

    def start(self, lang, wav=""):
        """Begin listening (to the default microphone, or to a WAV file for tests). Returns {ok} or {ok: False, error}."""
        lang = lang if re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?", lang or "") else "en-US"
        if sys.platform != "win32":
            return {"ok": False, "code": "unsupported", "error": "Live listening works on Windows. Type here, or use the dictation your system has."}
        langs = languages()
        if not langs:
            return {"ok": False, "code": "no-recognizer", "error": "Windows has no speech recognizer installed. Add one in Settings > Time & language > Speech."}
        if not supports(lang, langs):
            return {"ok": False, "code": "language", "languages": langs, "error": "Windows can understand %s here, not %s. Pick that language, or type." % (", ".join(langs), lang)}
        self.stop()
        self.script = _powershell_file(LIVE_PS)
        args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(self.script), "-Culture", lang, "-EndSilenceMs", str(END_SILENCE_MS), "-ParentPid", str(os.getpid())]
        if wav: args += ["-Wav", str(wav)]
        try:
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        except OSError as ex:
            self._cleanup()
            return {"ok": False, "code": "failed", "error": "Could not start Windows speech recognition: %s" % ex}
        with self.lock:
            self.events = []; self.next = 0; self.muted = False; self.drop_until = 0.0
            self.proc = proc
        self.proc = proc; self.lang = lang; self.last_poll = time.time()
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()
        if not wav:
            self.watchdog = threading.Thread(target=self._watch, args=(proc,), daemon=True); self.watchdog.start()
        return {"ok": True, "lang": lang}

    def _watch(self, proc):
        while self.proc is proc and proc.poll() is None:
            if time.time() - self.last_poll > IDLE_STOP_SECONDS:
                self.stop(); return
            time.sleep(2)

    def mute(self, on):
        """While the AI's reply is read aloud the recognizer would hear it: drop what it makes of it. After the voice ends, wait out the pause the
        recognizer needs to finish its last phrase (it only reports a phrase after a pause), so the end of the reply is not taken as the person's words."""
        with self.lock:
            self.muted = bool(on)
            if not on: self.drop_until = time.time() + (END_SILENCE_MS + 700) / 1000.0
        return {"ok": True}

    def poll(self, since):
        self.last_poll = time.time()
        with self.lock:
            events = [e for e in self.events if e["n"] > since]
            return {"ok": True, "events": events, "next": self.next, "running": self.running()}

    def _cleanup(self):
        if self.script:
            try: self.script.unlink()
            except OSError: pass
            self.script = None

    def stop(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            try: p.terminate()
            except OSError: pass
            try: p.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                try: p.kill()
                except OSError: pass
        if p and p.stdout:
            try: p.stdout.close()
            except (OSError, ValueError): pass
        self._cleanup()
        return {"ok": True}


LIVE = Live()
atexit.register(LIVE.stop)                  # never leave the microphone open when the app closes
