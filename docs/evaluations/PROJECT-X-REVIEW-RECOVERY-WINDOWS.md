# Project X review recovery on Windows

4 December 2026. Relay source base: `0b5831e`. Project X checkout:
`6d78328ea8fb37d549fd2c67e0ab2beb198e809f`, with existing local runner edits
preserved. No gameplay, config, protocol, asset or backend implementation changed.

## Repairs

- Reproduced `AttributeError: Runtime has no attribute require_review` in the
  custom runner. Readiness now uses its existing state/path/fingerprint APIs.
- Cached footage must match task, code, build, review revision and checksum,
  and pass ffprobe validation. Missing tools or invalid video fail readiness.
- Old-build pending reviews can be refreshed. A changed task or implementation
  creates a new numbered review without erasing earlier feedback.
- Missing scenarios and failed captures return nonzero. Existing scripts in
  `.relay/review-scenarios/` are searched as well as the game test directories.
- Final clip metadata records duration and audio presence after optional Piper
  narration. The narration encoder has explicit noninteractive stdin.

## Executed checks

| Check | Result |
| --- | --- |
| Custom readiness and capture tests | 12 passed |
| Standard automatic-capture regression tests | 10 passed |
| Review-media regression tests | 16 passed |
| Game recorder helper / inventory unit tests | 4 / 6 passed |
| Existing first-batch video inventory | 22 passed, 0 failed |
| Game subprocess stdin regression | 5 passed |
| T83 trial | 57 passed, 0 failed |
| Final pending-review recapture | Exit 0; 12 clips attached |
| Current-review identity, checksum, ffprobe and audio-level verification | 12 passed; all remain pending human approval |
| Browser T83 Review 6 playback | 1280x720, 8 seconds; play time advanced; no video or reported JS error |
| Python syntax / diff whitespace | Passed |

The initial Git-based regression fixtures failed setup in the execution
sandbox. They passed outside it with workspace-local temporary repositories.
The T83 headless run retained sandbox log-file and missing licensed-cue warnings.

Refreshed tasks: T74, T77, T78, T79, T80, T82, T83, T84, T85, T86, T87 and T97.
All final clips had an audio stream and a measured non-silent peak. Audio
includes narration where configured; this does not prove every game cue exists.
T83 emitted `T83_CROSS_VERIFIED`, `T83_FINISH_VERIFIED` (header by player 82) and
`T83_GOAL_VERIFIED` (1:0). Footage shows fixed input, not subjective feel.

Local evidence: Project X `work/review-workflow-20261204/verified-clips.json`,
`pending-captures-final.log`, `t83-tests.log` and `inventory.log`; review media
stays in `.relay/review-artifacts/`. These ignored PC-local files are not shipped
by a source commit. Installed helper copies match this integration byte for byte.

## Recovery and remaining work

Re-fetched Notion T141: three AUTO gates accepted, 75%, human approval false.
The local 25% header and checkboxes were stale and now mirror that record.
Reconciled its interrupted quota review using the stopped runner's recovery
command; archived its old `CURRENT_TASK.md` under `.relay/recovery/`. The
checkpoint is idle, the worker remains stopped, and the next Start may dispatch
fresh work. Prior evidence logs and reviews were preserved.

Other review-queue tasks still need capture workflows or owner decisions. This
does not claim a new full suite, independent AI code review, owner signoff,
physical Fedora/phone testing, or acceptance of the separate T72 networking
failure. The v0.3.27 tag and published packages are unchanged.
