"""Talk it through: the owner speaks or types, the primary AI answers (and asks questions back), and the conversation can become a plan."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import council  # noqa: E402

REPLY = "I understood.\n\n1. Who is it for?\n2. What comes first?"


def fake_ai(out):
    def run(provider, found, model, effort, prompt, cwd, timeout=0):
        run.prompts.append(prompt)
        return 0, out
    run.prompts = []
    return run


class Talk(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "proj"
        self.project.mkdir()
        (self.project / "README.md").write_text("# Demo\nA small game.\n", encoding="utf-8")
        data = Path(self.tmp.name) / "appdata"
        patches = [mock.patch.object(appapi, "APPDATA", data), mock.patch.object(council, "usable_ais", return_value=[("claude", "/bin/claude"), ("codex", "/bin/codex")])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def send(self, text, tid="", out="<<<REPLY\n" + REPLY + "\nREPLY>>>", settings=None):
        with mock.patch.object(council, "run_ai", fake_ai(out)) as run:
            result = council.talk_send(self.project, tid, text, settings=settings)
            return result, run

    def test_a_turn_is_answered_saved_and_continued(self):
        first, run = self.send("I want voice in the Plan tab")
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["reply"], REPLY)
        self.assertEqual((first["ai"], first["turns"]), ("claude", 2))
        second, run = self.send("For me, in Albanian", tid=first["id"])
        self.assertEqual(second["turns"], 4)
        self.assertIn("OWNER: I want voice in the Plan tab", run.prompts[0])     # the AI sees the earlier turns
        self.assertIn("YOU: I understood.", run.prompts[0])
        self.assertEqual([m["role"] for m in council.talk_load(self.project, first["id"])["messages"]], ["owner", "ai", "owner", "ai"])

    def test_the_prompt_asks_for_questions_the_language_and_the_project(self):
        _, run = self.send("hello")
        prompt = run.prompts[0]
        self.assertIn("ALWAYS ask one to three short questions", prompt)
        self.assertIn("in the language they used last", prompt)
        self.assertIn("A small game.", prompt)
        self.assertIn("OWNER: hello", prompt)

    def test_the_dispatcher_in_the_settings_answers_when_it_is_installed(self):
        result, _ = self.send("hi", settings={"roles": {"dispatcher": {"provider": "codex", "model": "x"}}})
        self.assertEqual(result["ai"], "codex")

    def test_a_reply_without_markers_is_still_used(self):
        result, _ = self.send("hi", out="Plain answer\n1. A question?")
        self.assertEqual(result["reply"], "Plain answer\n1. A question?")

    def test_a_failed_or_empty_call_is_reported_and_nothing_is_saved(self):
        with mock.patch.object(council, "run_ai", return_value=(1, "boom")):
            result = council.talk_send(self.project, "", "hi")
        self.assertFalse(result["ok"])
        self.assertEqual(council.talk_list(self.project)["talks"], [])

    def test_a_usage_limit_says_so(self):
        with mock.patch.object(council, "run_ai", return_value=(1, "usage limit reached")):
            result = council.talk_send(self.project, "", "hi")
        self.assertIn("usage limit", result["error"])

    def test_nothing_to_say_and_unknown_ids_are_refused(self):
        self.assertFalse(council.talk_send(self.project, "", "   ")["ok"])
        self.assertFalse(council.talk_send(self.project, "t20260101-000000-abcd", "hi")["ok"])
        self.assertIsNone(council.talk_load(self.project, "../../etc/passwd"))

    def test_the_transcript_is_markdown_for_the_plan_and_a_plan_can_be_linked(self):
        first, _ = self.send("Build voice")
        md = council.talk_transcript(council.talk_load(self.project, first["id"]))
        self.assertIn("**Owner:** Build voice", md)
        self.assertIn("**AI:** I understood.", md)
        self.assertTrue(council.talk_link(self.project, first["id"], "20261201-144115-6526")["ok"])
        self.assertEqual(council.talk_list(self.project)["talks"][0]["plans"], ["20261201-144115-6526"])
        self.assertFalse(council.talk_link(self.project, first["id"], "not-a-run")["ok"])

    def test_without_an_ai_it_says_what_to_do(self):
        with mock.patch.object(council, "usable_ais", return_value=[]):
            self.assertIn("AIs & settings", council.talk_send(self.project, "", "hi")["error"])


class Wiring(unittest.TestCase):
    def test_the_routes_and_the_page_are_wired(self):
        server = (ROOT / "dashboard/server.py").read_text(encoding="utf-8")
        for route in ("/api/council/talk\"", "/api/council/talk/link", "/api/council/talks"):
            self.assertIn(route, server)
        js = (ROOT / "dashboard/council.js").read_text(encoding="utf-8")
        for piece in ("data-pk=\"talk\"", "SpeechRecognition", "speechSynthesis", "startTalkPlan", "/api/council/talk"):
            self.assertIn(piece, js)

    def test_the_voice_errors_tell_the_person_what_to_do_instead(self):
        js = (ROOT / "dashboard/council.js").read_text(encoding="utf-8")
        self.assertIn("Windows+H", js)
        for code in ("not-allowed", "audio-capture", "network", "no-speech"):
            self.assertIn(code, js)


if __name__ == "__main__":
    unittest.main()
