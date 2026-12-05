# What the Talk voice reads out, and how the reply arrives

Part of #78 and #53. This is a slice, not the whole of either issue.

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

## Not done here

- Streaming for the AIs other than Claude (`codex exec --json`, `opencode run --format json` exist but are not verified).
- Keeping one AI session open between turns.
- Azure neural voices.
- No browser or real speech run was done; the cleanup and the stream are tested with node and over a local HTTP connection.
