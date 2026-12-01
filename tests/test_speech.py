"""Live voice input without the browser's speech service: the app listens to the microphone itself with Windows' recognizer and streams the words."""
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import speech  # noqa: E402

JS = (ROOT / "dashboard" / "council.js").read_text(encoding="utf-8")
WINDOWS_ENGLISH = sys.platform == "win32" and "en-US" in speech.languages()


def spoken_wav(text):
    """A 16 kHz mono WAV of Windows' own voice saying text (stands in for a person at the microphone)."""
    wav = Path(tempfile.gettempdir()) / ("relay-test-%d.wav" % abs(hash(text)))
    script = ("Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono); "
              "$s.SetOutputToWaveFile('%s',$f); $s.Speak('%s'); $s.Dispose()" % (str(wav).replace("'", "''"), text.replace("'", "''")))
    subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], check=True, timeout=60)
    return wav


class Languages(unittest.TestCase):
    def test_the_same_language_in_another_region_counts(self):
        self.assertTrue(speech.supports("en-GB", ["en-US"]))
        self.assertFalse(speech.supports("mk-MK", ["en-US"]))
        self.assertFalse(speech.supports("sq-AL", []))

    def test_status_says_whether_the_chosen_language_is_ready(self):
        with mock.patch.object(speech, "languages", return_value=["en-US"]):
            self.assertTrue(speech.status("en-US")["ready"])
            self.assertFalse(speech.status("sq-AL")["ready"])
            self.assertEqual(speech.status("")["languages"], ["en-US"])
        with mock.patch.object(speech, "languages", return_value=[]):
            self.assertFalse(speech.status("en-US")["ready"])


class Starting(unittest.TestCase):
    def test_other_systems_say_so_and_start_nothing(self):
        live = speech.Live()
        with mock.patch.object(speech.sys, "platform", "linux"):
            r = live.start("en-US")
        self.assertEqual((r["ok"], r["code"]), (False, "unsupported"))
        self.assertFalse(live.running())

    def test_a_language_windows_cannot_understand_is_named_not_guessed(self):
        live = speech.Live()
        with mock.patch.object(speech.sys, "platform", "win32"), mock.patch.object(speech, "languages", return_value=["en-US"]):
            r = live.start("sq-AL")
        self.assertEqual((r["ok"], r["code"], r["languages"]), (False, "language", ["en-US"]))
        self.assertIn("en-US", r["error"])
        self.assertFalse(live.running())

    def test_no_recognizer_at_all_says_what_to_install(self):
        live = speech.Live()
        with mock.patch.object(speech.sys, "platform", "win32"), mock.patch.object(speech, "languages", return_value=[]):
            r = live.start("en-US")
        self.assertEqual(r["code"], "no-recognizer")
        self.assertIn("Settings", r["error"])


@unittest.skipUnless(WINDOWS_ENGLISH, "needs Windows with the English speech recognizer")
class Engine(unittest.TestCase):
    def listen(self, wav, seconds=45):
        live = speech.Live()
        self.addCleanup(live.stop)
        self.assertTrue(live.start("en-US", wav=wav)["ok"])
        seen, events, t0 = 0, [], time.time()
        while time.time() - t0 < seconds:
            r = live.poll(seen)
            events += r["events"]; seen = r["next"]
            if any(e["t"] in ("end", "error") for e in r["events"]) or not r["running"]: break
            time.sleep(0.2)
        return live, events

    def test_words_stream_while_speaking_then_a_final_sentence_arrives(self):
        _live, events = self.listen(spoken_wav("I want to add voice to the plan tab"))
        kinds = [e["t"] for e in events]
        self.assertEqual(kinds[0], "ready")
        self.assertIn("hyp", kinds)                                    # partial words, shown live in the box
        self.assertLess(kinds.index("hyp"), kinds.index("final"))      # and they come before the finished sentence
        final = " ".join(e["text"] for e in events if e["t"] == "final").lower()
        self.assertIn("voice", final)
        self.assertIn("plan", final)
        self.assertEqual(kinds[-1], "end")
        self.assertEqual([e["n"] for e in events], sorted(e["n"] for e in events))

    def test_polling_only_returns_what_is_new(self):
        live, events = self.listen(spoken_wav("hello there my friend"))
        self.assertEqual(live.poll(events[-1]["n"])["events"], [])
        self.assertEqual(len(live.poll(0)["events"]), len(events))

    def test_stopping_ends_the_process_and_removes_the_script(self):
        live, _ = self.listen(spoken_wav("one two three"))
        live.stop()
        self.assertFalse(live.running())
        self.assertIsNone(live.script)


class Watchdog(unittest.TestCase):
    def test_the_microphone_is_closed_when_the_page_stops_asking(self):
        live = speech.Live()
        proc = mock.Mock()
        proc.poll.return_value = None
        live.proc = proc
        live.last_poll = time.time() - speech.IDLE_STOP_SECONDS - 1
        with mock.patch.object(speech.time, "sleep"):
            live._watch(proc)
        self.assertIsNone(live.proc)
        proc.terminate.assert_called()


class Safety(unittest.TestCase):
    def test_what_the_recognizer_hears_while_the_ai_speaks_is_dropped_and_the_tail_is_waited_out(self):
        live = speech.Live(); proc = mock.Mock(); live.proc = proc
        live.mute(True)
        live._add({"t": "hyp", "text": "the AI talking"}, proc)
        live._add({"t": "final", "text": "the AI talking"}, proc)
        live._add({"t": "error", "message": "x"}, proc)                        # state events still get through
        self.assertEqual([e["t"] for e in live.events], ["error"])
        live.mute(False)
        live._add({"t": "final", "text": "last phrase of the reply, reported after the pause"}, proc)
        self.assertEqual([e["t"] for e in live.events], ["error"])             # still inside the wait
        live.drop_until = time.time() - 1
        live._add({"t": "final", "text": "the person"}, proc)
        self.assertEqual([e["t"] for e in live.events], ["error", "final"])

    def test_a_replaced_sessions_reader_cannot_add_events(self):
        live = speech.Live(); old, new = mock.Mock(), mock.Mock(); live.proc = new
        live._add({"t": "final", "text": "from the old session"}, old)
        self.assertEqual(live.events, [])
        live._add({"t": "final", "text": "from the new one"}, new)
        self.assertEqual(len(live.events), 1)

    def test_a_failed_discovery_is_retried_soon_but_a_real_answer_is_kept(self):
        calls = []
        def fake_run(*a, **k):
            calls.append(1)
            return mock.Mock(returncode=1 if len(calls) == 1 else 0, stdout='["en-US"]', stderr="")
        with mock.patch.object(speech.sys, "platform", "win32"), mock.patch.object(speech.subprocess, "run", side_effect=fake_run):
            speech._cache.update(at=0.0, langs=None)
            self.assertEqual(speech.languages(), [])                        # PowerShell failed
            speech._cache["at"] -= speech._CACHE_SECONDS - speech._RETRY_SECONDS - 1     # the retry interval passes (not ten minutes)
            self.assertEqual(speech.languages(), ["en-US"])                 # the next attempt works
            self.assertEqual(speech.languages(), ["en-US"])                 # and is kept
        self.assertEqual(len(calls), 2)
        speech._cache.update(at=0.0, langs=None)

    def test_stopping_and_muting_do_not_need_an_open_project(self):
        server = (ROOT / "dashboard/server.py").read_text(encoding="utf-8")
        guard = server.index('if need_project(): return\n            if path == "/api/relay/start"')
        for route in ("/api/speech/live/stop", "/api/speech/live/mute", "/api/speech/live/start"):
            self.assertLess(server.index('path == "%s"' % route), guard, route)

    def test_the_page_drops_old_sessions_restarts_on_a_language_change_and_retries_a_failed_status(self):
        self.assertIn("if(TK.live!==live)return;", JS)
        self.assertIn("const wasLive=TK.mode===\"live\";if(wasLive)tkStop();", JS)
        self.assertIn("TK.stt=r&&r.ok?r:undefined", JS)
        self.assertIn('post("/api/speech/live/mute",{on:true})', JS)


class Page(unittest.TestCase):
    def test_listening_is_live_and_never_needs_a_send_button(self):
        for piece in ("/api/speech/live/start", "/api/speech/live/events", "/api/speech/live/stop", "ev.t===\"hyp\"", "ev.t===\"final\"", "tkSend()"):
            self.assertIn(piece, JS)
        self.assertNotIn("tk-hands", JS)                         # no 'keep listening' switch: it keeps listening while Talk is on
        self.assertNotIn("/api/speech/transcribe", JS)           # no record-then-upload step

    def test_the_microphone_is_not_left_open(self):
        self.assertIn("never leave the microphone open on another tab", JS)
        self.assertIn("pagehide", JS)
        self.assertIn('navigator.sendBeacon("/api/speech/live/stop"', JS)

    def test_the_ai_is_not_heard_and_speech_said_meanwhile_is_kept(self):
        self.assertIn("the AI is talking: do not hear it", JS)
        self.assertIn("TK.pending.push(t)", JS)
        self.assertIn("tkFlushPending", JS)

    def test_the_browser_service_is_only_the_fallback_and_its_failure_is_remembered(self):
        self.assertIn("TK.webBroken=true", JS)
        self.assertIn("if(tkSupported()&&!TK.webBroken)", JS)

    def test_failures_say_what_to_do(self):
        self.assertIn("Let desktop apps access your microphone", JS)
        self.assertIn("Windows+H", JS)


class Wiring(unittest.TestCase):
    def test_routes_and_packaging(self):
        server = (ROOT / "dashboard/server.py").read_text(encoding="utf-8")
        for route in ("/api/speech/status", "/api/speech/live/events", "/api/speech/live/start", "/api/speech/live/stop"):
            self.assertIn(route, server)
        self.assertNotIn("/api/speech/transcribe", server)
        for name in ("build-app.ps1", "build-app.sh"):
            self.assertIn("--hidden-import speech", (ROOT / name).read_text(encoding="utf-8"), name)

    def test_the_listener_closes_the_microphone_when_the_app_is_gone(self):
        src = (ROOT / "dashboard/speech.py").read_text(encoding="utf-8")
        self.assertIn("-ParentPid", src)
        self.assertIn("Get-Process -Id $ParentPid", src)

    def test_the_module_closes_the_microphone_on_exit(self):
        self.assertRegex((ROOT / "dashboard/speech.py").read_text(encoding="utf-8"), r"atexit\.register\(LIVE\.stop\)")


if __name__ == "__main__":
    unittest.main()
