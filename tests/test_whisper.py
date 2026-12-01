"""The Whisper add-on: languages Windows cannot recognise (Albanian, Macedonian, ...) are understood by whisper.cpp running on this computer."""
import base64
import hashlib
import http.server
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import wave
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import speech  # noqa: E402

JS = (ROOT / "dashboard" / "council.js").read_text(encoding="utf-8")
PURE = re.search(r"/\* SPEECH-PURE-BEGIN \*/(.*?)/\* SPEECH-PURE-END \*/", JS, re.S).group(1)


def node(code):
    if not shutil.which("node"): raise unittest.SkipTest("node is not installed")
    r = subprocess.run(["node", "-e", PURE + "\n" + code], capture_output=True, text=True, timeout=30)
    if r.returncode: raise AssertionError(r.stderr)
    return r.stdout.strip()


def wav_bytes(seconds=0.5, rate=16000, loud=False):
    """Silence, or (loud) a steady tone that is clearly not silence."""
    import math
    import struct
    buf = io.BytesIO()
    n = int(rate * seconds)
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 300 * i / rate))) for i in range(n)) if loud else b"\x00\x00" * n)
    return buf.getvalue()


class Serve:
    """A tiny local web server that hands out one file, standing in for GitHub or Hugging Face."""
    def __init__(self, payload):
        outer = self
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.send_header("Content-Length", str(len(payload))); self.end_headers(); self.wfile.write(payload)
            def log_message(self, *a): pass
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d/file" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
    def close(self): self.httpd.shutdown(); self.httpd.server_close()


class Pinned(unittest.TestCase):
    def test_the_pinned_files_are_https_with_full_checksums(self):
        for k in ("binary", "model"):
            item = speech.WHISPER[k]
            self.assertTrue(item["url"].startswith("https://"), k)
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(item["bytes"], 1_000_000)
        self.assertLess(sum(speech.WHISPER[k]["bytes"] for k in ("binary", "model")), 250 * 1024 * 1024)

    def test_albanian_and_macedonian_are_served(self):
        self.assertTrue(speech.whisper_supports("sq-AL"))
        self.assertTrue(speech.whisper_supports("mk-MK"))
        self.assertFalse(speech.whisper_supports("xx-XX"))


class Download(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def item(self, payload, url="https://example.invalid/x", **over):
        return {"name": "f.bin", "url": url, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest(), **over}

    def serving(self, payload):
        """Make the pinned https address answer from a local stand-in server."""
        srv = Serve(payload); self.addCleanup(srv.close)
        real = urllib.request.urlopen
        return mock.patch.object(speech.urllib.request, "urlopen", side_effect=lambda req, timeout=0: real(srv.url, timeout=5))

    def fetch(self, item):
        dest = self.dir / "f.bin"
        speech._download(item, dest, "test")
        return dest

    def test_an_exact_file_is_kept(self):
        payload = b"abc" * 1000
        with self.serving(payload):
            dest = self.fetch(self.item(payload))
        self.assertEqual(dest.read_bytes(), payload)
        self.assertFalse((self.dir / "f.bin.part").exists())

    def test_a_file_that_does_not_match_is_rejected_and_nothing_is_left(self):
        payload = b"abc" * 1000
        with self.serving(payload):
            with self.assertRaisesRegex(ValueError, "does not match"):
                self.fetch(self.item(payload, sha256="0" * 64))
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_a_download_that_is_not_https_is_refused(self):
        with self.assertRaisesRegex(ValueError, "https"):
            self.fetch(self.item(b"x" * 10, url="http://example.com/x"))

    def test_an_oversized_download_is_stopped(self):
        payload = b"a" * 5000
        with self.serving(payload):
            with self.assertRaisesRegex(ValueError, "larger than expected"):
                self.fetch(self.item(payload, bytes=1000))

    def test_an_archive_cannot_write_outside_its_folder(self):
        evil = self.dir / "evil.zip"
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../../escaped.txt", "x")
        with self.assertRaisesRegex(ValueError, "outside"):
            speech._unzip(evil, self.dir / "out")
        self.assertFalse((self.dir.parent / "escaped.txt").exists())

    def test_a_good_archive_unpacks(self):
        good = self.dir / "good.zip"
        with zipfile.ZipFile(good, "w") as z:
            z.writestr("Release/whisper-cli.exe", "x")
        speech._unzip(good, self.dir / "out")
        self.assertTrue((self.dir / "out" / "Release" / "whisper-cli.exe").is_file())


class Transcribing(unittest.TestCase):
    def installed(self):
        return mock.patch.object(speech, "whisper_paths", return_value=(Path("C:/x/whisper-cli.exe"), Path("C:/x/model.bin")))

    def test_bad_audio_and_unknown_languages_are_refused_first(self):
        self.assertEqual(speech.whisper_transcribe(b"hello", "sq-AL")["code"], "bad-audio")
        with self.installed():
            self.assertEqual(speech.whisper_transcribe(wav_bytes(), "xx-XX")["code"], "language")

    def test_silence_is_never_sent_to_the_model(self):
        with self.installed(), mock.patch.object(speech.WHISPER_SERVER, "transcribe", return_value="Thank you for watching") as server:
            r = speech.whisper_transcribe(wav_bytes(1.0), "sq-AL")
        self.assertEqual(r["code"], "no-speech")
        server.assert_not_called()
        self.assertLess(speech._loudness(wav_bytes(1.0)), speech.MIN_LOUDNESS)

    def test_not_set_up_says_so(self):
        with mock.patch.object(speech, "whisper_paths", return_value=(None, None)):
            self.assertEqual(speech.whisper_transcribe(wav_bytes(), "sq-AL")["code"], "not-installed")

    def test_the_server_answer_is_tidied_and_the_language_passed(self):
        with self.installed(), mock.patch.object(speech.WHISPER_SERVER, "transcribe", return_value=' "Mir\u00ebdita   bot\u00eb" ') as t:
            r = speech.whisper_transcribe(wav_bytes(loud=True), "sq-AL")
        self.assertEqual((r["ok"], r["text"], r["lang"]), (True, '"Mir\u00ebdita bot\u00eb"', "sq"))
        self.assertEqual(t.call_args[0][1], "sq")

    def test_silence_hallucinations_are_not_sentences(self):
        for noise in ("[BLANK_AUDIO]", "(silence)", " . ", "[Music]", "\u266a"):
            with self.installed(), mock.patch.object(speech.WHISPER_SERVER, "transcribe", return_value=noise):
                self.assertEqual(speech.whisper_transcribe(wav_bytes(loud=True), "en-US")["code"], "no-speech", noise)

    def test_the_command_line_is_the_fallback_when_the_server_cannot_run(self):
        done = mock.Mock(returncode=0, stdout=" ok  then\n", stderr="")
        with self.installed(), mock.patch.object(speech.WHISPER_SERVER, "transcribe", return_value=None), mock.patch.object(speech.subprocess, "run", return_value=done) as run:
            r = speech.whisper_transcribe(wav_bytes(loud=True), "mk-MK")
        self.assertEqual((r["ok"], r["text"]), (True, "ok then"))
        args = run.call_args[0][0]
        self.assertIn("-l", args); self.assertEqual(args[args.index("-l") + 1], "mk")

    def test_status_picks_windows_when_it_knows_the_language_else_whisper(self):
        with mock.patch.object(speech, "languages", return_value=["en-US"]), mock.patch.object(speech, "whisper_installed", return_value=True):
            self.assertEqual(speech.status("en-US")["engine"], "windows")
            self.assertEqual(speech.status("sq-AL")["engine"], "whisper")
        with mock.patch.object(speech, "languages", return_value=["en-US"]), mock.patch.object(speech, "whisper_installed", return_value=False):
            st = speech.status("sq-AL")
            self.assertEqual((st["ready"], st["whisperCanServe"], st["whisper"]["installed"]), (False, True, False))

    @unittest.skipUnless(sys.platform == "win32" and speech.whisper_installed(), "needs Windows with the Whisper add-on set up")
    def test_whisper_understands_a_spoken_sentence_end_to_end(self):
        wav = Path(tempfile.gettempdir()) / "relay-whisper-e2e.wav"
        script = ("Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono); "
                  "$s.SetOutputToWaveFile('%s',$f); $s.Speak('I want to add voice to the plan tab'); $s.Dispose()" % str(wav).replace("'", "''"))
        subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], check=True, timeout=60)
        self.addCleanup(lambda: wav.unlink() if wav.exists() else None)
        self.addCleanup(speech.WHISPER_SERVER.stop)
        r = speech.whisper_transcribe(wav.read_bytes(), "en-US")
        self.assertTrue(r["ok"], r)
        self.assertIn("voice", r["text"].lower())
        self.assertEqual(speech.whisper_transcribe(wav_bytes(1.0), "sq-AL").get("code"), "no-speech")      # silence in Albanian mode


class Page(unittest.TestCase):
    def test_the_wav_the_page_makes_is_a_valid_16_bit_mono_file(self):
        out = node("const s=new Float32Array(8000);for(let i=0;i<s.length;i++)s[i]=0.5*Math.sin(2*Math.PI*440*i/16000);process.stdout.write(Buffer.from(tkWavBytes(s,16000)).toString('base64'))")
        with wave.open(io.BytesIO(base64.b64decode(out)), "rb") as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()), (1, 2, 16000, 8000))
        self.assertTrue(speech.MAX_WAV_BYTES > len(base64.b64decode(out)))

    def test_downsampling_keeps_the_length_in_proportion(self):
        self.assertEqual(node("console.log(tkDownsample(new Float32Array(48000),48000,16000).length)"), "16000")
        self.assertEqual(node("console.log(tkDownsample(new Float32Array(100),8000,16000).length)"), "100")

    def test_a_sentence_ends_at_the_pause_and_the_room_noise_level_carries_over(self):
        out = node("""
const st=tkVadNew();for(let i=0;i<5;i++)tkVadStep(st,0.002,0.1);
for(let i=0;i<10;i++)tkVadStep(st,0.2,0.1);
let r="wait",n=0;while(r==="wait"&&n<30){r=tkVadStep(st,0.002,0.1);n++}
const next=tkVadNew(st.floor);const first=tkVadStep(next,0.2,0.1);
console.log(JSON.stringify([r,n,st.speech>0.9,first,next.started]))""")
        got = json.loads(out)
        self.assertEqual((got[0], got[2], got[3], got[4]), ("end", True, "wait", True))      # the next sentence is heard from its first moment
        self.assertIn(got[1], (9, 10))                                                        # a 0.9 second pause (float rounding decides which step)

    def test_nobody_speaking_never_sends_anything_and_a_monologue_is_cut(self):
        self.assertEqual(node("const st=tkVadNew();let r='wait',n=0;while(r==='wait'&&n<200){r=tkVadStep(st,0.002,0.1);n++}console.log(r)"), "nospeech")
        self.assertEqual(node("const st=tkVadNew();let r='wait',n=0;for(let i=0;i<5;i++)tkVadStep(st,0.002,0.1);while(r==='wait'&&n<400){r=tkVadStep(st,0.2,0.1);n++}console.log(r)"), "max")

    def test_the_setup_offer_names_the_files_the_sources_and_the_size(self):
        for piece in ("tkOfferWhisper", "Download and set up", "checked against a fixed checksum", "new URL(f.url).hostname", "/api/speech/whisper/install", "/api/speech/whisper\""):
            self.assertIn(piece, JS)

    def test_whisper_listening_ignores_the_ais_voice_and_keeps_what_was_said_meanwhile(self):
        for piece in ("the AI is talking: do not hear it", "TK.pending.push(t)", "/api/speech/transcribe?lang=", "tkVadNew(st.floor)"):
            self.assertIn(piece, JS)

    def test_it_chooses_whisper_only_when_windows_cannot(self):
        self.assertIn('st.ready&&st.engine==="whisper"', JS)
        self.assertIn("if(!st.ready&&st.whisperCanServe&&st.whisper&&!st.whisper.installed)return tkOfferWhisper()", JS)


class Wiring(unittest.TestCase):
    def test_routes(self):
        server = (ROOT / "dashboard/server.py").read_text(encoding="utf-8")
        for route in ("/api/speech/transcribe", "/api/speech/whisper/install", '"/api/speech/whisper"'):
            self.assertIn(route, server)

    def test_the_server_process_is_stopped_when_the_app_closes_and_never_listens_beyond_this_computer(self):
        src = (ROOT / "dashboard/speech.py").read_text(encoding="utf-8")
        self.assertIn("atexit.register(WHISPER_SERVER.stop)", src)
        self.assertIn('"--host", "127.0.0.1"', src)


if __name__ == "__main__":
    unittest.main()
