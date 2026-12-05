# What the Talk voice reads out, and how the reply arrives

Part of #78 and #53: what is read aloud, how the reply arrives, how each AI is run, and the Azure voices.

## One cleanup step for speech

`tkSpeechText` / `tkSpeechParts` in `dashboard/council.js` (the `SPEECH-PURE` block, tested with node) turn the AI's written reply into what is spoken. The text in the chat bubble is never changed.

| In the reply | Spoken |
|---|---|
| `**bold**`, `*italic*`, `_italic_`, headings, bullets, numbered lists, quotes | the words, without the marks (`snake_case_name` stays) |
| `[label](address)` and images | the label |
| raw web addresses | dropped |
| file paths | the last name only (`C:\Users\me\proj\main.py` -> `main.py`) |
| fenced code blocks, and a code block that is not closed yet | dropped |
| `` `inline code` `` | the code, without the quotes |
| tables | cells separated by commas |
| emoji and arrows | dropped |
| `(words in brackets)` | the words, set off by commas |
| numbers, `3.5`, `v1.2`, task ids, "not" | unchanged (a sentence is cut only at `. ! ?` followed by a space) |

While the reply is still arriving (`final=false`) a half-written link or an open bracket at the end is held back, so the streamed sentences are the same ones the finished reply gives. `tests/test_speech_cleanup.py` runs the same fixtures through a simulated growing reply and through the finished reply and asserts the spoken sentences are equal.

## The reply as it is written

`GET /api/council/talk/stream?job=<id>` is a server-sent event stream: one `data: {...}` line (the same fields as `/api/council/talk/poll`) each time the text, the "complete" marker or the ending changes, a `: beat` comment every 15 s when nothing changes, and the connection closes with the final answer. The page uses it and falls back to asking `/talk/poll` every 350 ms when the stream is unavailable or breaks (`TK.noStream` remembers a stream that never worked). It is localhost-only, like the other Talk endpoints.

## Every AI streams, and the session is continued (`dashboard/talkai.py`)

Each AI is started in the streaming mode its own command line offers, and every line it prints is read into one state (reply so far, session id, error). The lines in `tests/test_talk_ai.py` are what the installed command lines really printed (checked 2026-12-06 with Claude, Codex 0.142.2, OpenCode 1.19.6 and the Copilot runtime 1.0.121).

| AI | Streaming | How far the reply grows | Session |
|---|---|---|---|
| Claude | `--output-format stream-json --include-partial-messages` | word by word | `session_id`, continued with `--resume <id>` |
| Codex | `exec --json` | one whole message at a time (Codex prints no partial text) | `thread_id`, continued with `exec resume <id>` |
| OpenCode | `run --format json` | one text part at a time | `sessionID`, continued with `-s <id>` |
| Copilot | `-p <prompt> --output-format json --stream on` | word by word | the `--session-id <uuid>` given, the same uuid continues it |

- **Continuing.** After a turn the conversation file keeps, per AI, the session id and how many lines of the conversation that session has seen. The next turn sends only the new words (plus the lines another AI answered in between), not the project brief and the whole conversation again. An AI that has no session yet, or was changed, gets the whole conversation once.
- **A session that cannot be continued** (the AI forgot it, was updated, was signed out) is not an error: the turn is run again once from the whole conversation, and the new session is kept. A usage limit is reported as before and is not retried. A failed turn adds nothing to the conversation.
- **What streaming can and cannot give.** Claude and Copilot let the first sentence be spoken while the rest is still being written. Codex and OpenCode only give a message when it is finished, so there the first spoken sentence waits for the whole reply; that is a limit of those command lines, not something this app can change.

## Measured on this computer (`python dashboard/talkbench.py`)

Real turns with the real AIs on this PC (2026-12-06, a short conversation, four turns per AI, seconds from sending the words to the first words of the reply and to its end; medians):

| AI | New process each turn (first turn, two runs) | Session continued (turns 2-4) |
|---|---|---|
| Claude | first words 3.1-4.2, whole reply 8.3-8.7 | first words 3.9, whole reply 8.2 |
| Codex | first words 6.5-6.6, whole reply 7.5-7.6 | first words 6.3, whole reply 7.2 |
| OpenCode | first words 5.3-6.2, whole reply 5.3-6.2 | first words 6.9, whole reply 7.0 |
| Copilot | first words 3.2-7.4, whole reply 7.9-12.1 | first words 3.3, whole reply 8.2 |

What this says, honestly:
- **Continuing the session did not make replies measurably faster here.** The differences are inside the run-to-run spread. The time is the AI's own thinking, about 3-7 s before the first word, and nothing in this app changes that. What continuing changes is how much is sent: on the 11th turn of a conversation the whole prompt is about 10,300 characters, the continued one about 480.
- **Speaking early only helps Claude and Copilot.** They show first words about 4 s before the reply is complete, so the first sentence can be spoken that much earlier than waiting for the whole reply. Codex and OpenCode deliver the whole message at once (first words and whole reply are the same moment).
- Not measured: the time from the end of speech to the first spoken sound in the page (needs speech and a voice), and the old polling against the push stream (the page already logs both to `talk-timing.jsonl`, see PERFORMANCE.md).

Run it again with `python dashboard/talkbench.py` (`--no-resume` for the old behaviour); it spends a little of each AI's usage.

## Azure neural voices

See [AZURE-SPEECH.md](AZURE-SPEECH.md).

## Not done here

- The page's streaming and speech were run in the built-in browser against a fake Azure only (no recognised speech, no real Azure audio), and not in the packaged app (#35).
- The Copilot timing was not measured here: the app does not list Copilot as signed in on this computer, so Talk does not offer it. Its streaming lines and session continuation were run by hand with the real command line.
- Gemini: not one of the AIs Talk can use today.
- Speech recognition delay (Whisper size, #32) is unchanged.
