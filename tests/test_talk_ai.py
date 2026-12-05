"""Talk runs every AI in its own streaming mode and continues its session between turns (#78). The event lines are what the installed command lines really printed."""
import json
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import council  # noqa: E402
import talkai  # noqa: E402

CLAUDE = [
    '{"type":"system","subtype":"init","session_id":"a5a3b1ad-b4bd-44ce-a3ab-dd5bae7fe058"}',
    '{"type":"stream_event","event":{"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"<<<REPLY\\nHel"}},"session_id":"a5a3b1ad"}',
    '{"type":"stream_event","event":{"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"lo there.\\nREPLY>>>"}},"session_id":"a5a3b1ad"}',
    '{"type":"result","subtype":"success","is_error":false,"result":"<<<REPLY\\nHello there.\\nREPLY>>>","session_id":"a5a3b1ad-b4bd-44ce-a3ab-dd5bae7fe058"}',
]
CODEX = [
    '{"type":"thread.started","thread_id":"01a24873-2196-7962-ad00-d8f4f07453d3"}',
    '{"type":"turn.started"}',
    '{"type":"item.completed","item":{"id":"item_0","type":"agent_message","text":"<<<REPLY\\nHello there.\\nREPLY>>>"}}',
    '{"type":"turn.completed","usage":{"input_tokens":24846,"output_tokens":5}}',
]
CODEX_FAILED = [
    '{"type":"thread.started","thread_id":"t1"}',
    '{"type":"item.completed","item":{"id":"item_0","type":"error","message":"Skill descriptions were shortened"}}',
    '{"type":"turn.failed","error":{"message":"{\\"status\\":400,\\"error\\":{\\"message\\":\\"The model is not supported\\"}}"}}',
]
OPENCODE = [
    '{"type":"step_start","sessionID":"ses_db78d2eb6ffen9EoL5soMPGtpx","part":{"id":"prt_1","type":"step-start"}}',
    '{"type":"text","sessionID":"ses_db78d2eb6ffen9EoL5soMPGtpx","part":{"id":"prt_2","type":"text","text":"<<<REPLY\\nHello there.\\nREPLY>>>"}}',
    '{"type":"step_finish","sessionID":"ses_db78d2eb6ffen9EoL5soMPGtpx","part":{"id":"prt_3","type":"step-finish","reason":"stop"}}',
]
COPILOT = [
    '{"type":"session.start","data":{"sessionId":"94334335-1fa2-4847-868a-82619cfec9ed"}}',
    '{"type":"assistant.message_start","data":{"messageId":"m1","phase":"final_answer"}}',
    '{"type":"assistant.message_delta","data":{"messageId":"m1","deltaContent":"<<<REPLY\\nHel"}}',
    '{"type":"assistant.message_delta","data":{"messageId":"m1","deltaContent":"lo there.\\nREPLY>>>"}}',
    '{"type":"assistant.message","data":{"messageId":"m1","content":"<<<REPLY\\nHello there.\\nREPLY>>>","toolRequests":[]}}',
    '{"type":"assistant.idle","data":{}}',
]


def read(provider, lines, session=""):
    turn, seen = talkai.Turn(provider, session), []
    for line in lines:
        if turn.feed(line):
            seen.append(turn.text)
    return turn, seen


class ReadingTheOutput(unittest.TestCase):
    def test_claude_reply_grows_word_by_word_and_gives_its_session(self):
        turn, seen = read("claude", CLAUDE)
        self.assertEqual(turn.session, "a5a3b1ad-b4bd-44ce-a3ab-dd5bae7fe058")
        self.assertEqual(council.partial_reply(seen[0]), "Hel")
        self.assertEqual(council.partial_reply(seen[1]), "Hello there.")
        self.assertEqual(council._extract_reply(turn.text), "Hello there.")
        self.assertTrue(turn.ended)

    def test_codex_gives_a_whole_message_and_a_thread_to_continue(self):
        turn, seen = read("codex", CODEX)
        self.assertEqual(turn.session, "01a24873-2196-7962-ad00-d8f4f07453d3")
        self.assertEqual(len(seen), 1)                                   # one message, not words: Codex prints no partial text
        self.assertEqual(council._extract_reply(turn.text), "Hello there.")

    def test_codex_warnings_are_not_the_reply_and_a_failed_turn_says_why(self):
        turn, seen = read("codex", CODEX_FAILED)
        self.assertEqual(turn.text, "")
        self.assertIn("not supported", turn.error)

    def test_opencode_text_parts_and_session(self):
        turn, _ = read("opencode", OPENCODE)
        self.assertEqual(turn.session, "ses_db78d2eb6ffen9EoL5soMPGtpx")
        self.assertEqual(council._extract_reply(turn.text), "Hello there.")
        self.assertTrue(turn.ended)

    def test_copilot_streams_words_and_the_final_message_replaces_the_deltas(self):
        turn, seen = read("copilot", COPILOT[:4])
        self.assertEqual(council.partial_reply(seen[-1]), "Hello there.")
        turn, seen = read("copilot", COPILOT)
        self.assertEqual(turn.text, "<<<REPLY\nHello there.\nREPLY>>>")  # the final message is not added on top of the words already seen
        self.assertTrue(turn.ended)

    def test_lines_that_are_not_events_are_kept_for_the_error_text_and_never_break_reading(self):
        turn = talkai.Turn("claude")
        self.assertFalse(turn.feed("Error: you have hit your usage limit"))
        self.assertFalse(turn.feed("[1, 2]"))
        self.assertFalse(turn.feed(""))
        self.assertIn("usage limit", turn.noise)

    def test_a_long_run_of_noise_is_cut(self):
        turn = talkai.Turn("codex")
        for _ in range(500):
            turn.feed("warning line that is not json " * 3)
        self.assertLessEqual(len(turn.noise), talkai.KEEP_NOISE)


class Commands(unittest.TestCase):
    def cmd(self, provider, session="", model="m1", effort="high"):
        return talkai.command(provider, "/bin/" + provider, model, effort, "/tmp/work", "THE PROMPT", session)

    def test_every_ai_is_asked_for_streaming_output(self):
        flags = {"claude": ["--output-format", "stream-json", "--include-partial-messages"], "codex": ["--json"], "opencode": ["--format", "json"], "copilot": ["--output-format", "json", "--stream", "on"]}
        for provider, want in flags.items():
            cmd = self.cmd(provider)[0]
            for flag in want:
                self.assertIn(flag, cmd, provider)

    def test_the_prompt_goes_where_each_ai_reads_it(self):
        self.assertEqual(self.cmd("claude")[2], "THE PROMPT")
        self.assertEqual(self.cmd("codex")[2], "THE PROMPT")
        self.assertEqual(self.cmd("opencode")[2], "THE PROMPT")
        cmd, _env, stdin, _s = self.cmd("copilot")
        self.assertEqual(stdin, "")
        self.assertEqual(cmd[cmd.index("-p") + 1], "THE PROMPT")

    def test_a_session_is_continued_the_way_each_ai_does_it(self):
        self.assertEqual(self.cmd("claude", "S1")[0][-2:], ["--resume", "S1"])
        codex = self.cmd("codex", "S1")[0]
        self.assertEqual(codex[1:3], ["exec", "resume"])
        self.assertEqual(codex[-2:], ["S1", "-"])
        self.assertNotIn("--sandbox", codex)                             # a continued Codex session keeps the folder rules it started with
        self.assertIn("-m", codex)
        self.assertEqual(self.cmd("opencode", "S1")[0][-2:], ["-s", "S1"])
        cop = self.cmd("copilot", "S1")[0]
        self.assertEqual(cop[cop.index("--session-id") + 1], "S1")

    def test_a_new_codex_session_is_limited_to_the_scratch_folder_and_new_ones_get_their_own_copilot_id(self):
        codex = self.cmd("codex")[0]
        self.assertEqual(codex[codex.index("--sandbox") + 1], "workspace-write")
        self.assertNotIn("resume", codex)
        first, second = self.cmd("copilot")[3], self.cmd("copilot")[3]
        self.assertTrue(first and second and first != second)

    def test_the_new_session_is_not_asked_to_resume(self):
        for provider in ("claude", "opencode"):
            cmd = self.cmd(provider)[0]
            self.assertNotIn("--resume", cmd)
            self.assertNotIn("-s", cmd)


class FakeAIs:
    """Stands in for talkai.run: records what each call was given and answers with a session."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, provider, found, model, effort, scratch, prompt, session="", on_text=None, timeout=240, grace=10):
        self.calls.append({"provider": provider, "session": session, "prompt": prompt})
        reply = self.replies.pop(0)
        turn = talkai.Turn(provider, session or provider + "-session-%d" % len(self.calls))
        if reply is None:                                                # the AI cannot continue that session
            turn.error = "No conversation found with session ID"
            return 1, turn, ""
        turn.final = "<<<REPLY\n" + reply + "\nREPLY>>>"
        if on_text:
            on_text(turn)
        return 0, turn, ""


class ContinuedSessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = appapi.APPDATA
        appapi.APPDATA = pathlib.Path(self.tmp.name)
        self.addCleanup(setattr, appapi, "APPDATA", self.old)
        self.project = pathlib.Path(self.tmp.name) / "proj"
        self.project.mkdir()
        (self.project / "README.md").write_text("# Proj\n")
        patcher = patch.object(council, "usable_ais", lambda relay: [("claude", "/bin/claude"), ("codex", "/bin/codex")])
        patcher.start()
        self.addCleanup(patcher.stop)

    def say(self, fake, conv, text, ai="claude"):
        with patch.object(talkai, "run", fake):
            start = council.talk_start(self.project, conv, text, {}, ai)
            self.assertTrue(start["ok"], start)
            job = council.TALK_JOBS[start["job"]]
            deadline = time.time() + 20
            while not job["done"] and time.time() < deadline:
                time.sleep(0.01)
        return start["id"], job

    def test_the_second_turn_continues_the_session_and_sends_only_the_new_words(self):
        fake = FakeAIs(["First answer.", "Second answer."])
        conv, one = self.say(fake, "", "I want a game")
        self.assertTrue(one["ok"])
        _, two = self.say(fake, conv, "for two players")
        self.assertTrue(two["ok"])
        first, second = fake.calls
        self.assertEqual(first["session"], "")
        self.assertIn("I want a game", first["prompt"])
        self.assertIn("Project brief", first["prompt"])                  # the whole conversation and the brief go once
        self.assertEqual(second["session"], "claude-session-1")
        self.assertIn("for two players", second["prompt"])
        self.assertNotIn("Project brief", second["prompt"])
        self.assertNotIn("I want a game", second["prompt"])              # what the session already has is not sent again
        self.assertTrue(two["resumed"])
        self.assertEqual(json.loads((council._talks_root(self.project) / (conv + ".json")).read_text(encoding="utf-8"))["sessions"]["claude"]["seen"], 4)

    def test_a_session_the_ai_cannot_continue_starts_again_from_the_whole_conversation(self):
        fake = FakeAIs(["First answer.", None, "Second answer."])
        conv, _ = self.say(fake, "", "I want a game")
        _, two = self.say(fake, conv, "for two players")
        self.assertTrue(two["ok"], two)
        self.assertEqual(two["text"], "Second answer.")
        self.assertEqual([c["session"] for c in fake.calls], ["", "claude-session-1", ""])
        self.assertIn("I want a game", fake.calls[2]["prompt"])          # the second try had the earlier turns again
        self.assertFalse(two["resumed"])

    def test_another_ai_gets_the_whole_conversation_and_the_first_one_is_told_what_it_missed(self):
        fake = FakeAIs(["Claude one.", "Codex two.", "Claude three."])
        conv, _ = self.say(fake, "", "I want a game", "claude")
        self.say(fake, conv, "what do you think", "codex")
        self.say(fake, conv, "and now", "claude")
        self.assertEqual([c["provider"] for c in fake.calls], ["claude", "codex", "claude"])
        self.assertEqual(fake.calls[1]["session"], "")                   # Codex has no session of its own yet: it gets the conversation and the brief
        self.assertIn("Claude one.", fake.calls[1]["prompt"])
        third = fake.calls[2]
        self.assertEqual(third["session"], "claude-session-1")
        self.assertIn("what do you think", third["prompt"])              # what Claude did not see: the owner's line and Codex's answer
        self.assertIn("Codex two.", third["prompt"])
        self.assertNotIn("I want a game", third["prompt"])

    def test_a_usage_limit_is_reported_and_not_retried(self):
        class Limited(FakeAIs):
            def __call__(self, *a, **k):
                self.calls.append({"session": a[6] if len(a) > 6 else k.get("session", "")})
                turn = talkai.Turn("claude")
                turn.noise = "Claude usage limit reached"
                return 1, turn, ""
        fake = Limited([])
        _, job = self.say(fake, "", "hello")
        self.assertFalse(job["ok"])
        self.assertIn("usage limit", job["error"])
        self.assertEqual(len(fake.calls), 1)

    def test_a_failed_turn_keeps_no_broken_session(self):
        fake = FakeAIs(["First answer.", None, None])
        conv, _ = self.say(fake, "", "I want a game")
        _, two = self.say(fake, conv, "for two players")
        self.assertFalse(two["ok"])
        saved = json.loads((council._talks_root(self.project) / (conv + ".json")).read_text(encoding="utf-8"))
        self.assertEqual(saved["sessions"]["claude"]["seen"], 2)         # nothing was added for the failed turn


if __name__ == "__main__":
    unittest.main()
