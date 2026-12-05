# Why Relay stopped or is waiting (Overview)

`dashboard/whystopped.py` reads what the page already has (this run's log lines, the checkpoint and its blocked events, the phase, AI usage, the task queue) and `build_state` returns one explanation as `why`. Overview shows it under **Now**; it is empty while the relay is simply working.

| Cause (`kind`) | Detected from | One action |
|---|---|---|
| `quota` | the phase is "waiting to retry" after `<AI> hit a usage limit` | none: it retries by itself |
| `connector` | `<role> skips <AI>: missing capabilities: <connector>`, a failed access check, then no AI allowed | Check the connection (AIs & settings) |
| `handoff` | `checkpoint needs attention`, a checkpoint that cannot be recovered, a blocked event about the task file | Approve a retry |
| `tests` | `baseline tests FAIL`, or `Tests failed for <task> and could not be fixed` | Open the tests |
| `finished` | `no task the agents can advance`, no task open, none waiting | Plan the next work |
| `review` | the same line with tasks waiting for you | Open the tasks to review |
| `budget` | `task call budget reached` | Approve a retry |
| `stalled`, `limit`, `uncommitted`, `decision`, `waiting`, `stopped` | their own log lines; anything unrecognised shows the last log line | one fitting action |

Every explanation carries the task, the last step that worked (review finished, work committed, ...), what Relay already tried (skipped AIs, fix attempts), and the supporting log line, with a link that opens **Technical details**.

**Two different times:** "Relay tries again" is Relay's own next attempt (from its wait); "The AI says its usage resets" is the provider's reported window (Claude's stream, Codex's session log). The second is left out when the provider reported none: nothing is guessed.

Not covered: a stop that no log line explains shows the last line Relay wrote ("Relay stopped"), and a project with its own `relay.sh` only gets the causes its log lines match. The messages were tested against the template's log wording and synthetic logs, not against a recorded real run.
