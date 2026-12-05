"""What the Talk voice reads out: one cleanup step, used the same way while the reply streams in and when it is finished; and the live (server-sent) reply stream."""
import http.client
import json
import re
import shutil
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import council  # noqa: E402
import server  # noqa: E402

JS = (ROOT / "dashboard" / "council.js").read_text(encoding="utf-8")
PURE = re.search(r"/\* SPEECH-PURE-BEGIN \*/(.*?)/\* SPEECH-PURE-END \*/", JS, re.S).group(1)

# (name, the reply as the AI writes it, the sentences that must be spoken)
FIXTURES = [
    ("emphasis and a decimal", "Here is **the plan** (it takes 3.5 hours) and T05 is *not* ready.",
     ["Here is the plan, it takes 3.5 hours, and T05 is not ready."]),
    ("bullets", "- first item\n- second item (with a note)\n- third", ["first item.", "second item, with a note.", "third"]),
    ("numbered list, heading, quote, table", "# Title\n\n1. Step one\n2. Step two\n\n> quoted line\n\n| a | b |\n|---|---|\n| 1 | 2 |",
     ["Title.", "Step one.", "Step two.", "quoted line.", "a, b.", "1, 2"]),
    ("links, addresses and paths", "See [the docs](https://example.com/a/b) or https://example.com/x for more. Files live in C:\\Users\\me\\proj\\main.py and /usr/local/bin/tool.",
     ["See the docs or for more.", "Files live in main.py and tool."]),
    ("code is not read", "Run this:\n```python\nprint('hi')\n```\nThen `npm test` and check snake_case_name stays.",
     ["Run this: Then npm test and check snake_case_name stays."]),
    ("emoji and technical numbers", "Great job! \U0001F389 Done \u2705 ... wait, it is 1.2 MB, not 12 MB. Use v1.2 or 3.5.",
     ["Great job!", "Done.", "wait, it is 1.2 MB, not 12 MB.", "Use v1.2 or 3.5."]),
    ("negation and task ids stay", "T07 is **not** done. Do NOT merge T08 yet!", ["T07 is not done.", "Do NOT merge T08 yet!"]),
    ("a sentence inside brackets", "The lane finished (see the log. Then retry) and we moved on.",
     ["The lane finished, see the log.", "Then retry, and we moved on."]),
    ("mixed Albanian and English", "P\u00ebrshp\u00ebrndetje! \u00cbsht\u00eb **gati** T09, but the tests (3 of 4) pass.",
     ["P\u00ebrshp\u00ebrndetje!", "\u00cbsht\u00eb gati T09, but the tests, 3 of 4, pass."]),
    ("an unfinished code block is code", "Before\n```js\nconst x = 1;", ["Before."]),
    ("a numbered line with a bracket", "1) first thing\n2) second thing", ["first thing.", "second thing"]),
]


def node(code):
    if not shutil.which("node"):
        raise unittest.SkipTest("node is not installed")
    r = subprocess.run(["node", "-e", PURE + "\n" + code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class Cleanup(unittest.TestCase):
    def test_what_is_read_aloud(self):
        got = node("const f=%s;console.log(JSON.stringify(f.map(c=>tkSpeechParts(c,true))))" % json.dumps([f[1] for f in FIXTURES]))
        for (name, _text, want), have in zip(FIXTURES, got):
            self.assertEqual(have, want, name)

    def test_streaming_speaks_the_same_sentences_as_the_finished_reply(self):
        """Simulates the page: the reply grows, every answer speaks all finished sentences except the last (which may still grow), the end speaks the rest."""
        code = """const f=%s;const out=f.map(text=>{
          let spoken=[],n=0;
          for(let i=1;i<=text.length;i++){const parts=tkSpeechParts(text.slice(0,i),false);for(;n<parts.length-1;n++)spoken.push(parts[n])}
          const final=tkSpeechParts(text,true);for(;n<final.length;n++)spoken.push(final[n]);
          return {spoken,final}});console.log(JSON.stringify(out))""" % json.dumps([f[1] for f in FIXTURES])
        for (name, _text, want), have in zip(FIXTURES, node(code)):
            self.assertEqual(have["final"], want, name)
            self.assertEqual(have["spoken"], have["final"], "streaming and finished playback differ: " + name)

    def test_a_half_written_link_is_not_read_out(self):
        got = node("""console.log(JSON.stringify([tkSpeechParts("Streaming [partial link](http://exa",false),tkSpeechParts("Streaming [partial link](http://example.com) done.",false)]))""")
        self.assertEqual(got, [["Streaming"], ["Streaming partial link done."]])

    def test_the_text_on_screen_is_not_changed(self):
        # the cleanup only makes a spoken copy; the bubble keeps the AI's own words (the poll loop assigns j.text to the bubble)
        self.assertIn("bubble.text=j.text", JS)
        self.assertNotIn("bubble.text=tkSpeech", JS)

    def test_the_old_per_sentence_stripping_is_gone(self):
        self.assertNotIn("tkSayNext(){const s=sq.q.shift().replace", JS)


class LiveReplyStream(unittest.TestCase):
    def setUp(self):
        self.saved = dict(council.TALK_JOBS)
        council.TALK_JOBS.clear()

    def tearDown(self):
        council.TALK_JOBS.clear()
        council.TALK_JOBS.update(self.saved)

    def job(self, **kw):
        base = {"ok": True, "text": "", "complete": False, "done": False, "error": "", "conv": "c1", "ai": "claude", "turns": 1, "started": 0}
        council.TALK_JOBS["j1"] = {**base, **kw}
        return council.TALK_JOBS["j1"]

    def test_each_change_is_sent_once_and_the_end_closes_the_stream(self):
        job = self.job()
        steps = iter(["Hel", "Hello", "Hello", "Hello there."])

        def nap(_):
            try:
                text = next(steps)
            except StopIteration:
                job.update(done=True, complete=True)
                return
            job["text"] = text

        states = list(council.talk_events("j1", nap=nap))
        self.assertEqual([s["text"] for s in states], ["", "Hel", "Hello", "Hello there.", "Hello there."])      # the unchanged repeat is not sent again
        self.assertTrue(states[-1]["done"])

    def test_unknown_job_ends_at_once(self):
        states = list(council.talk_events("nope", nap=lambda _: None))
        self.assertEqual(len(states), 1)
        self.assertTrue(states[0]["done"])
        self.assertFalse(states[0]["ok"])

    def test_a_silent_reply_gets_a_heartbeat(self):
        self.job()
        now = [0.0]
        beats = []

        def nap(_):
            now[0] += 6
            if now[0] > 40:
                council.TALK_JOBS["j1"]["done"] = True

        for state in council.talk_events("j1", idle_beat=15, clock=lambda: now[0], nap=nap):
            beats.append(state is None)
        self.assertIn(True, beats)
        self.assertFalse(beats[-1])

    def test_over_http_the_stream_is_server_sent_events_that_end_with_the_reply(self):
        job = self.job(text="Hello")
        threading.Timer(0.4, lambda: job.update(text="Hello there.", complete=True, done=True)).start()
        with patch.object(server.Handler, "relay", object()):
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=15)
                conn.request("GET", "/api/council/talk/stream?job=j1")
                resp = conn.getresponse()
                body = resp.read().decode("utf-8")
            finally:
                httpd.shutdown(); httpd.server_close()
        self.assertEqual(resp.status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/event-stream"))
        events = [json.loads(line[6:]) for line in body.split("\n\n") if line.startswith("data: ")]
        self.assertEqual([e["text"] for e in events], ["Hello", "Hello there."])
        self.assertTrue(events[-1]["done"])

    def test_the_page_uses_the_stream_and_falls_back_to_polling(self):
        self.assertIn("/api/council/talk/stream?job=", JS)
        self.assertIn("/api/council/talk/poll?job=", JS)
        self.assertIn("TK.noStream", JS)


if __name__ == "__main__":
    unittest.main()
