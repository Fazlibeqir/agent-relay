# Context measurement and the task brief

Two related pieces of work: a brief that travels with each task (issue 42), and a measurement of whether long tasks run out of context (issue 44). Nothing here compresses anything, and the default workflow is unchanged.

## The task brief (`.relay/handoffs/<task>.json`, version 2)

Written by `relay-pick.py` before every builder call and shown to the builder inside `CURRENT_TASK.md`. It holds the goal, the constraints (bullets under a Constraints, Rules, or Out of scope heading of the task file), the automatic checks still open, the last stage, the current commit, the files changed so far, the latest review feedback, what already failed (`doNotRepeat`), and the test evidence. All paths are relative to the project.

Test evidence is marked **stale**, with the reason, when the project moved on since the tests ran or the task file changed since the brief was written. The builder is told to run the checks again before relying on stale evidence.

To resume a task on another checkout, copy `tasks/` and `.relay/handoffs/` to it. With no state of its own there, the picker carries the saved brief forward (`"carried": true`).

## Context-limit measurement

When a call ends, `relay-runtime.py` records `contextLimit` on it: `"provider"` when the end of the AI's own output says the context is full, `"inferred"` for an error or timeout with a very large output and no such message (a guess, `INFER_LOG_BYTES`, to tune from data), and `null` otherwise. It is kept apart from the outcome, so quota, timeouts and ordinary errors stay separate. Only the last 4 KB of the output is read: task text echoed earlier in a log mentions token limits without anything being full.

`python dashboard/contextreport.py <project>` reads `.relay/state.json` (read-only) and prints how calls ended, repeated work, and how reviews went on long tasks (7 or more calls), then a verdict. A compression trial is suggested only after 3 provider-reported context limits.

### Baseline: Project X relay, 5 December 2026

291 calls over 35 tasks: 261 success, 9 error, 8 running, 7 interrupted, 6 quota. Longest tasks: T141 (31 calls), T104 (13), T62 (9). Repeated work: no call ended with the same output as an earlier call of the same AI and role, and no builder call succeeded without changing anything. Searching the live logs (including the 181 MB `relay.log`) for context-full messages found only echoed task text, no real message.

These calls were made before `contextLimit` was recorded, so the baseline shows no repeated work and no sign of context exhaustion, but it cannot prove there was none. **Verdict for now: no evidence that a compression trial is needed.** Measure again once new calls are recorded; the trial in the issue stays unstarted.
