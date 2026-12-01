"""Live speech to text for the Talk button, without the browser's own speech service.

The app's window (Edge WebView2) has no speech service, so the browser's SpeechRecognition always fails there with "network". Instead this module
listens to the computer's default microphone itself, with the recognizer Windows already has (System.Speech: offline, no download, no key), and
streams what it hears to the page as it happens:

    hyp    the words so far, while the person is still talking (shown live in the box)
    final  a finished sentence (the person paused): the page sends it
    ready / end / error   the engine's state

The page starts it once, polls /api/speech/live/events a few times a second, and stops it when the person turns Talk off. A watchdog stops it (and
closes the microphone) when the page stops polling. Nothing is recorded or kept. Windows' recognizer only understands the languages Windows has a
recognizer for; the page is told which."""
import atexit, json, os, pathlib, re, subprocess, sys, tempfile, threading, time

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
    return {"ok": True, "engine": "windows" if langs else "", "languages": langs, "ready": bool(langs) and (not lang or supports(lang, langs)), "live": LIVE.running()}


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
