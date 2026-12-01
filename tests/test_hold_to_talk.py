"""Hold Space to talk, 'I did not catch that' instead of guessing, Auto language (Shqip + English), and replies spoken in the right voice."""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import council  # noqa: E402
import speech  # noqa: E402

JS = (ROOT / "dashboard" / "council.js").read_text(encoding="utf-8")
PURE = re.search(r"/\* SPEECH-PURE-BEGIN \*/(.*?)/\* SPEECH-PURE-END \*/", JS, re.S).group(1)


def node(code):
    if not shutil.which("node"): raise unittest.SkipTest("node is not installed")
    r = subprocess.run(["node", "-e", PURE + "\n" + code], capture_output=True, text=True, timeout=30)
    if r.returncode: raise AssertionError(r.stderr)
    return r.stdout.strip()


def loud_wav():
    import io, math, struct, wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 300 * i / 16000))) for i in range(8000)))
    return buf.getvalue()


def served(text="ok then", logprob=-0.2, nospeech=0.0, detected="english", prob=0.99):
    return {"text": text, "logprob": logprob, "nospeech": nospeech, "detected": detected, "detectedProb": prob}


class Confidence(unittest.TestCase):
    def run_with(self, result, lang="en-US"):
        cli = (Path("C:/x/whisper-cli.exe"), Path("C:/x/model.bin"))
        with mock.patch.object(speech, "whisper_paths", return_value=cli), mock.patch.object(speech.WHISPER_SERVER, "transcribe", return_value=result):
            return speech.whisper_transcribe(loud_wav(), lang)

    def test_clear_speech_is_returned_with_its_confidence_and_language(self):
        r = self.run_with(served("I want a plan", -0.15))
        self.assertTrue(r["ok"])
        self.assertEqual((r["text"], r["lang"]), ("I want a plan", "en"))
        self.assertGreater(r["confidence"], 0.8)

    def test_unsure_speech_is_not_sent_it_is_reported_with_what_was_heard(self):
        r = self.run_with(served("random words here", -1.6))
        self.assertEqual((r["ok"], r["code"], r["heard"]), (False, "low-confidence", "random words here"))
        self.assertIn("did not catch", r["error"])

    def test_a_short_mumble_that_is_probably_not_speech_is_unsure(self):
        self.assertEqual(self.run_with(served("hmm", -0.3, nospeech=0.9))["code"], "low-confidence")
        self.assertTrue(self.run_with(served("this is a long enough real sentence", -0.3, nospeech=0.9))["ok"])

    def test_forcing_the_wrong_language_is_named_not_returned_as_confident_nonsense(self):
        r = self.run_with(served("Nj\u00eb m\u00eb p\u00ebr\u00ebj\u00ebt\u00eb", -0.5, detected="english"), "sq-AL")
        self.assertEqual(r["code"], "low-confidence")
        self.assertIn("sounded like English", r["error"])
        self.assertEqual(self.run_with(served("Mir\u00ebdita", -0.3, detected="albanian"), "sq-AL")["ok"], True)

    def test_auto_accepts_any_detected_language_and_reports_it(self):
        r = self.run_with(served("Mir\u00ebdita, jam mir\u00eb", -0.3, detected="albanian"), "auto")
        self.assertEqual((r["ok"], r["lang"]), (True, "sq"))
        self.assertTrue(speech.whisper_supports("auto"))

    def test_the_status_lets_auto_use_whisper(self):
        with mock.patch.object(speech, "languages", return_value=["en-US"]), mock.patch.object(speech, "whisper_installed", return_value=True):
            self.assertEqual(speech.status("auto")["engine"], "whisper")


class AiPrompt(unittest.TestCase):
    def test_the_ai_is_told_not_to_guess_at_garbled_speech(self):
        self.assertIn("do NOT guess", council.TALK)
        self.assertIn("did not catch it", council.TALK)
        self.assertIn("do NOT ask a list of questions", council.TALK)


class Voices(unittest.TestCase):
    def test_sentences_are_split_so_the_first_one_starts_at_once(self):
        out = node("console.log(JSON.stringify(tkSplitSentences('I did not catch that. Say it again? Fine!  Okay')))")
        self.assertEqual(json.loads(out), ["I did not catch that.", "Say it again?", "Fine!", "Okay"])

    def test_the_voice_follows_the_language_of_the_reply(self):
        self.assertEqual(node("console.log(tkReplyLang('Mir\\u00ebdita, \\u00ebsht\\u00eb mir\\u00eb','en-US'))"), "sq")
        self.assertEqual(node("console.log(tkReplyLang('\\u0417\\u0434\\u0440\\u0430\\u0432\\u043e','en-US'))"), "mk")
        self.assertEqual(node("console.log(tkReplyLang('Hello there','sq-AL'))"), "sq")
        self.assertEqual(node("console.log(tkReplyLang('Hello there','auto'))"), "en")

    def test_a_voice_is_chosen_by_language_and_none_means_no_guessing(self):
        out = node("const v=[{lang:'en-US',name:'David'},{lang:'sq-AL',name:'Anila'}];console.log(JSON.stringify([tkPickVoice(v,'sq').name,tkPickVoice(v,'mk')]))")
        self.assertEqual(json.loads(out), ["Anila", None])

    def test_without_a_voice_for_the_language_an_english_one_reads_it_and_the_owner_is_told_once(self):
        out = node("const v=[{lang:'en-US',name:'David'}];console.log(JSON.stringify([tkVoicePick(v,'sq'),tkVoicePick(v,'en')]))")
        self.assertEqual(json.loads(out), [{"voice": {"lang": "en-US", "name": "David"}, "exact": False}, {"voice": {"lang": "en-US", "name": "David"}, "exact": True}])
        self.assertIn("No \"+name+\" voice is installed in Windows, so replies are read with an English voice", JS)
        self.assertIn("Windows reports no voices at all", JS)

    def test_replies_are_read_aloud_unless_the_owner_turned_it_off_and_voices_are_loaded_early(self):
        self.assertIn('TK.speak=tkStore("speak")!=="0"', JS)
        self.assertIn("speechSynthesis.getVoices();", JS)


class HoldSpace(unittest.TestCase):
    def test_space_only_talks_outside_text_boxes_and_buttons(self):
        for piece in ('e.code!=="Space"||!tkPttActive()', "/^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(t.tagName)", "t.isContentEditable", "if(!e.repeat)tkPttDown()"):
            self.assertIn(piece, JS)

    def test_pressing_interrupts_the_ai_and_letting_go_sends_or_says_it_did_not_catch_it(self):
        for piece in ("tkStopSpeaking();", "// interrupts the AI's voice at once", 'r.code==="low-confidence"', "Hold Space to try again, or fix the text and press Send.", "tkSend();return}"):
            self.assertIn(piece, JS)

    def test_live_text_shows_while_held_and_the_final_pass_replaces_it(self):
        for piece in ("PTT.timer=setInterval", "w.seconds<0.8", 'box.value=tkClean(r.text||r.heard)+" \\u2026"'.replace("\\u2026", "…"), "Hold Space a little longer while you speak."):
            self.assertIn(piece, JS)

    def test_it_is_safe_around_the_microphone(self):
        for piece in ("// Space was released while the microphone was starting", "function tkPttCancel()", "window.addEventListener(\"blur\"", "stream.getTracks().forEach(t=>t.stop())"):
            self.assertIn(piece, JS)
        self.assertIn("tkPttCancel();TK.loop=false", JS)         # leaving the view or pressing Talk again closes the microphone

    def test_auto_language_is_offered_and_needs_the_add_on(self):
        self.assertIn('["auto","Auto: Shqip + English (Whisper)"]', JS)
        self.assertIn("Hold Space needs the speech add-on (Whisper). Press Talk once to set it up.", JS)


if __name__ == "__main__":
    unittest.main()
