"""How Talk runs each AI (#78): its live output while it writes, and the session it can continue on the next turn.

Every AI is started the way its own command line streams best, and every line it prints is read here into one small state (the reply so far, the session id, an error). Checked against the
installed command lines (see tests/test_talk_ai.py for the lines each one printed):

  claude    -p --output-format stream-json --verbose --include-partial-messages   words as they are written; session_id in the first and the last line; continue with --resume <id>
  codex     exec --json                                                            one whole message per item (no word-by-word output exists); thread_id; continue with exec resume <id>
  opencode  run --format json                                                      one text part at a time; sessionID on every line; continue with -s <id>
  copilot   -p <prompt> --output-format json --stream on --session-id <uuid>      words as they are written; the session is the uuid given, the same uuid continues it

A run that cannot be continued (the AI forgot the session, was updated, ...) is started again from the whole conversation by the caller, so a lost session never loses a reply.
"""
import json
import os
import subprocess
import threading
import uuid

import planner

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
KEEP_NOISE = 1500


class Turn:
    """What one AI said so far in one run. feed() takes one line of its output; text is the reply as far as it has been written."""

    def __init__(self, provider, session=""):
        self.provider = provider
        self.session = session or ""
        self.parts = {}             # message or part id -> its text so far, in the order they began
        self.final = ""             # the AI's own statement of the whole reply, when it gives one
        self.error = ""
        self.noise = ""             # output that was not an event (a failure message, a warning): kept short, for the error text
        self.ended = False

    @property
    def text(self):
        return self.final if self.final else "\n".join(t for t in self.parts.values() if t)

    def _put(self, key, text, append=False):
        if append:
            self.parts[key] = self.parts.get(key, "") + text
        else:
            self.parts[key] = text

    def feed(self, line):
        """Reads one line of output; True when the reply text changed."""
        before = self.text
        try:
            ev = json.loads(line)
        except ValueError:
            if line.strip():
                self.noise = (self.noise + line)[-KEEP_NOISE:]
            return False
        if not isinstance(ev, dict):
            return False
        getattr(self, "_" + self.provider, lambda e: None)(ev)
        return self.text != before

    # ---- one reader per AI
    def _claude(self, ev):
        kind = ev.get("type")
        if ev.get("session_id") and kind in ("system", "result"):
            self.session = ev["session_id"]
        if kind == "stream_event":
            delta = (ev.get("event") or {}).get("delta") or {}
            if delta.get("type") == "text_delta":
                self._put("m", delta.get("text", ""), append=True)
        elif kind == "result":
            if isinstance(ev.get("result"), str) and ev["result"]:
                self.final = ev["result"]
            if ev.get("is_error"):
                self.error = (ev.get("result") if isinstance(ev.get("result"), str) else "") or "the AI reported an error"
            self.ended = True

    def _codex(self, ev):
        kind = ev.get("type")
        if kind == "thread.started" and ev.get("thread_id"):
            self.session = ev["thread_id"]
        elif kind == "item.completed":
            item = ev.get("item") or {}
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                self._put(item.get("id") or str(len(self.parts)), item["text"])
        elif kind in ("turn.failed", "error"):
            msg = ev.get("message") or (ev.get("error") or {}).get("message") or ""
            self.error = msg if isinstance(msg, str) else json.dumps(msg)
        elif kind == "turn.completed":
            self.ended = True

    def _opencode(self, ev):
        if ev.get("sessionID"):
            self.session = ev["sessionID"]
        kind = ev.get("type")
        if kind == "text":
            part = ev.get("part") or {}
            if isinstance(part.get("text"), str):
                self._put(part.get("id") or str(len(self.parts)), part["text"])
        elif kind == "error":
            err = ev.get("error") or {}
            self.error = (err.get("data") or {}).get("message") or err.get("message") or json.dumps(err)[:300]
        elif kind == "step_finish" and (ev.get("part") or {}).get("reason") == "stop":
            self.ended = True

    def _copilot(self, ev):
        kind = ev.get("type")
        data = ev.get("data") or {}
        if kind == "assistant.message_delta":
            self._put(data.get("messageId") or "m", data.get("deltaContent") or "", append=True)
        elif kind == "assistant.message":
            if isinstance(data.get("content"), str) and data["content"]:
                self._put(data.get("messageId") or "m", data["content"])
        elif kind == "session.error" or kind == "error":
            self.error = data.get("message") or ev.get("message") or "the AI reported an error"
        elif kind == "assistant.idle":
            self.ended = True


def command(provider, found, model, effort, scratch, prompt, session=""):
    """(command, environment, text for its standard input, session id to expect) to run one Talk turn that streams; session continues an earlier one."""
    cmd, env = planner._provider_cmd(provider, found, model, scratch, effort)
    if not cmd:
        return None, {}, "", ""
    shell = cmd[:2] if cmd[:2] == ["cmd.exe", "/c"] else []
    body = cmd[len(shell):]
    stdin, expect = prompt, session
    if provider == "claude":
        body = body + ["--output-format", "stream-json", "--verbose", "--include-partial-messages"] + (["--resume", session] if session else [])
    elif provider == "codex":
        # planner gives [codex, exec, --sandbox, workspace-write, (model and effort), -]; a continued session keeps the folder rules it was started with, so its command has no --sandbox
        extra = body[4:-1]
        body = [body[0], "exec"] + (["resume"] if session else []) + ["--json", "--skip-git-repo-check"] + ([] if session else ["--sandbox", "workspace-write"]) + extra + ([session] if session else []) + ["-"]
    elif provider == "opencode":
        body = body + ["--format", "json"] + (["-s", session] if session else [])
    elif provider == "copilot":
        expect = session or str(uuid.uuid4())
        body = body + ["-p", prompt, "--output-format", "json", "--stream", "on", "--session-id", expect]
        stdin = ""
    return shell + body, env, stdin, expect


def run(provider, found, model, effort, scratch, prompt, session="", on_text=None, timeout=240, grace=10):
    """Runs one turn. on_text(turn) is called every time the reply grows. Returns (exit code or None, the Turn, why it was stopped or "")."""
    cmd, env, stdin, expect = command(provider, found, model, effort, scratch, prompt, session)
    turn = Turn(provider, expect)
    if not cmd:
        return None, turn, "unknown AI " + str(provider)
    e = dict(os.environ)
    e.update(env)
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                             cwd=str(scratch), env=e, creationflags=NO_WINDOW)
    except OSError as ex:
        return None, turn, str(ex)
    if stdin:
        try:
            p.stdin.write(stdin)
            p.stdin.close()
        except OSError:
            pass
    stopped = []
    timer = threading.Timer(timeout, lambda: (stopped.append("took longer than %d minutes and was stopped" % max(1, timeout // 60)), p.kill()))
    timer.daemon = True
    timer.start()
    try:
        for line in p.stdout:
            if turn.feed(line) and on_text:
                on_text(turn)
        try:
            p.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    finally:
        timer.cancel()
    return p.returncode, turn, (stopped[0] if stopped else "")
