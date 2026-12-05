"""Streamed replies: the AI's answer grows on screen and its finished sentences are spoken while the rest is still being written."""
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import council  # noqa: E402

JS = (ROOT / "dashboard" / "council.js").read_text(encoding="utf-8")


def event(text):
    return json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}}) + "\n"


class FakeProc:
    def __init__(self, lines, code=0):
        self.stdout = iter(lines); self.returncode = code
        self.stdin = mock.Mock()
    def wait(self, timeout=None): return self.returncode
    def kill(self): pass


class Partial(unittest.TestCase):
    def test_nothing_until_the_opening_marker_then_the_text_so_far(self):
        self.assertEqual(council.partial_reply("thinking out loud"), "")
        self.assertEqual(council.partial_reply("<<<REPLY\nHello"), "Hello")
        self.assertEqual(council.partial_reply("x <<<REPLY\nHello there. How are"), "Hello there. How are")

    def test_the_closing_marker_is_never_shown_even_while_it_arrives_in_pieces(self):
        for tail in ("\nRE", "\nREPLY", "\nREPLY>", "\nREPLY>>"):
            self.assertEqual(council.partial_reply("<<<REPLY\nHello." + tail), "Hello.")
        self.assertEqual(council.partial_reply("<<<REPLY\nHello.\nREPLY>>>\nnoise after"), "Hello.")


class Job(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "proj"; self.project.mkdir()
        (self.project / "README.md").write_text("# Demo\n", encoding="utf-8")
        for p in (mock.patch.object(appapi, "APPDATA", Path(self.tmp.name) / "appdata"),
                  mock.patch.object(council, "usable_ais", return_value=[("claude", "/bin/claude"), ("codex", "/bin/codex")]),
                  mock.patch.object(council.planner, "_provider_cmd", return_value=(["claude", "-p"], {}))):
            p.start(); self.addCleanup(p.stop)

    def wait(self, jid):
        for _ in range(100):
            p = council.talk_poll(jid)
            if p["done"]: return p
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_the_reply_grows_and_the_turn_is_saved_when_it_is_complete(self):
        lines = [event("<<<REPLY\nI understood. "), event("Which engine"), event(" do you prefer?\nREPLY>>>"), json.dumps({"type": "result", "result": "<<<REPLY\nI understood. Which engine do you prefer?\nREPLY>>>"}) + "\n"]
        with mock.patch.object(council.subprocess, "Popen", return_value=FakeProc(lines)):
            r = council.talk_start(self.project, "", "hello", settings={}, ai="claude")
            self.assertTrue(r["ok"])
            done = self.wait(r["job"])
        self.assertEqual((done["ok"], done["text"], done["turns"], done["complete"]), (True, "I understood. Which engine do you prefer?", 2, True))
        conv = council.talk_load(self.project, r["id"])
        self.assertEqual([m["role"] for m in conv["messages"]], ["owner", "ai"])

    def test_the_first_words_are_available_before_the_reply_is_finished(self):
        seen = []
        class Slow(FakeProc):
            def __init__(self):
                super().__init__([])
                def gen():
                    yield event("<<<REPLY\nFirst sentence. ")
                    deadline = time.time() + 5
                    while not seen and time.time() < deadline: time.sleep(0.02)       # the page has looked: the reply is still being written
                    yield event("Second sentence.\nREPLY>>>")
                self.stdout = gen()
        with mock.patch.object(council.subprocess, "Popen", return_value=Slow()):
            r = council.talk_start(self.project, "", "hello", settings={}, ai="claude")
            for _ in range(100):
                p = council.talk_poll(r["job"])
                if p["text"]: seen.append(p); break
                time.sleep(0.05)
            self.assertFalse(seen[0]["done"])
            self.assertTrue(seen[0]["text"].startswith("First sentence."))
            self.assertTrue(self.wait(r["job"])["ok"])

    def test_other_ais_answer_through_their_own_streaming_output_and_keep_their_session(self):
        lines = [json.dumps({"type": "thread.started", "thread_id": "th-1"}) + "\n",
                 json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "<<<REPLY\nFrom codex.\nREPLY>>>"}}) + "\n",
                 json.dumps({"type": "turn.completed"}) + "\n"]
        with mock.patch.object(council.subprocess, "Popen", return_value=FakeProc(lines)):
            r = council.talk_start(self.project, "", "hello", settings={}, ai="codex")
            done = self.wait(r["job"])
        self.assertEqual((done["ok"], done["text"], done["ai"]), (True, "From codex.", "codex"))
        self.assertEqual(council.talk_load(self.project, r["id"])["sessions"]["codex"], {"id": "th-1", "seen": 2})

    def test_a_failure_is_reported_and_nothing_is_saved(self):
        with mock.patch.object(council.subprocess, "Popen", return_value=FakeProc([event("no markers at all")], code=1)):
            r = council.talk_start(self.project, "", "hello", settings={}, ai="claude")
            done = self.wait(r["job"])
        self.assertEqual(done["ok"], False)
        self.assertIn("did not answer", done["error"])
        self.assertEqual(council.talk_list(self.project)["talks"], [])

    def test_nothing_to_say_or_an_unknown_job_is_refused(self):
        self.assertFalse(council.talk_start(self.project, "", "  ")["ok"])
        gone = council.talk_poll("nope")
        self.assertEqual((gone["ok"], gone["done"]), (False, True))       # final: the page must stop polling

    def test_a_running_job_is_never_forgotten_and_too_many_are_refused(self):
        council.TALK_JOBS.clear()
        for i in range(20): council.TALK_JOBS["run%d" % i] = {"done": False, "started": i}
        council.TALK_JOBS["old"] = {"done": True, "started": -1}
        r = council.talk_start(self.project, "", "hello", settings={}, ai="claude")
        self.assertFalse(r["ok"])
        self.assertIn("Too many", r["error"])
        self.assertTrue(all("run%d" % i in council.TALK_JOBS for i in range(20)))
        council.TALK_JOBS.clear()

    def test_a_usage_limit_from_claude_is_explained(self):
        lines = [json.dumps({"type": "result", "result": "Claude usage limit reached"}) + "\n"]
        with mock.patch.object(council.subprocess, "Popen", return_value=FakeProc(lines, code=1)):
            r = council.talk_start(self.project, "", "hello", settings={}, ai="claude")
            done = self.wait(r["job"])
        self.assertIn("usage limit", done["error"])
        self.assertNotIn("did not answer", done["error"])

    def test_a_silent_ai_is_stopped_at_the_deadline(self):
        killed = []
        class Silent(FakeProc):
            def __init__(self):
                super().__init__([], code=-9)
                def gen():
                    deadline = time.time() + 5
                    while not killed and time.time() < deadline: time.sleep(0.02)       # stdout stays open and quiet until the timer kills the process
                    return
                    yield
                self.stdout = gen()
            def kill(self): killed.append(1)
        with mock.patch.object(council, "TALK_TIMEOUT", 0.2), mock.patch.object(council.subprocess, "Popen", return_value=Silent()):
            r = council.talk_start(self.project, "", "hello", settings={}, ai="claude")
            done = self.wait(r["job"])
        self.assertTrue(killed)
        self.assertFalse(done["ok"])


class Page(unittest.TestCase):
    def test_the_reply_is_polled_grows_in_its_bubble_and_is_spoken_sentence_by_sentence(self):
        for piece in ("/api/council/talk/start", "/api/council/talk/poll?job=", "bubble.text=j.text", "tkSayQueue(parts[spoken])",
                      "the last sentence may still be growing", "function tkSayNext()"):
            self.assertIn(piece, JS)

    def test_the_last_sentence_is_spoken_as_soon_as_the_reply_is_complete(self):
        self.assertIn("(j.done||j.complete)?parts.length", JS)

    def test_polling_stops_on_a_final_error_and_sentences_are_checked_on_every_poll(self):
        self.assertIn("if(!j.ok&&!j.done){j.done=true}", JS)
        self.assertIn("if(++lost>=20)", JS)
        self.assertIn("if(j.text&&j.ok&&speakingOn)", JS)

    def test_pressing_space_clears_what_is_queued_to_be_spoken(self):
        self.assertIn("TK.sq.q=[]", JS)
        self.assertIn("if(!TK.speaking){sq.q=[];sq.busy=false;return}", JS)

    def test_the_routes_exist(self):
        server = (ROOT / "dashboard/server.py").read_text(encoding="utf-8")
        self.assertIn('"/api/council/talk/start"', server)
        self.assertIn('"/api/council/talk/poll"', server)


if __name__ == "__main__":
    unittest.main()
