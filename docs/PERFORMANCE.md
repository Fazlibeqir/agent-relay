# Performance: measure, then change

## Recording what the machine does

`python dashboard/perfsample.py run perf.jsonl --interval 5` records processor, memory, page file, disk and graphics card use, plus the biggest programs by memory, every few seconds until Ctrl+C (or `--seconds N`). `python dashboard/perfsample.py report perf.jsonl` summarises it and says where the machine ran short and who was using the memory at the worst moment. `perfsample.py now` prints one snapshot. It only reads system counters (standard library plus `tasklist`, `typeperf` and `nvidia-smi` where they exist) and changes nothing.

Start it before a relay run and read the report after, then change only what the numbers justify (for example fewer builder lanes when memory runs short, or fast-drive project folders when the disk is the limit).

First finding on the owner's PC (16 GB): the browser used about 6.6 GB across 95 processes, the Claude and ChatGPT apps another 3 GB, and the relay's own tools were a small part. The processor averaged about 6% and the graphics card was idle.

## Forgotten programs (Storage tab)

Test servers, headless game runs, video encoders and browser helpers that the relay's tools started and left running for hours, with their parent gone, are listed under "Forgotten programs" and closed only when the person presses the button. Each is checked again just before it is closed (same number, same start time, still a leftover).

Never listed: this app and what started it, the relay and everything it started, browsers, chat apps, games and the AI apps. A program must be orphaned, older than 3 hours (12 for browser helpers) and match a short list of what the relay's tools start.

## Performance tab

Shows, live while the tab is open (every 3 seconds, and sampling stops by itself soon after you look away): processor, memory, disk activity and the graphics card with a short history, a plain-words "What this says" (for example when one group of programs holds a big share of the memory), and every running program grouped by who started it (the relay and its tools, AI apps, browsers, games and launchers, Windows, everything else) with each group expandable. It only reads; forgotten programs are counted here and closed from the Storage tab. Backend: `/api/perf`, `perfsample.Live`.

## Closing the app closes what it started

When the app ends (window closed, Quit app, the update restart), `appexit.py` stops the test run and the game it started that are still going, with everything they started. The relay keeps running (the Quit button says so), and the AI tools, helper services, speech engine and microphone are handled as before. Tested with real processes, including a normal interpreter exit.

## The relay log

`relay.log` once reached 181 MB in a real project and the app reads it on every status check. `template/relay-logs.py` now packs it away: over 20 MB it is
copied into `relay.log.1.gz` (the older copy moves to `.2.gz`, anything older is deleted) and then emptied **in place**. It is never renamed, because the relay
appends with `>>` and `tee -a` and Windows cannot rename a file a worker still holds open. Lines written during the copy are copied too. One window cannot be closed without the writers' help: a line appended in the instant between the last size check and the emptying is lost. The relay rotates at the start of a round, when none of its own workers is writing, so nothing is lost there; the Storage tab's button while the relay runs can, rarely, lose a line. At most three files remain.
The relay does this when it starts and at the start of every round (after Update Relay copies the new script); the Storage tab's **Pack the log away now** does it on
request, also while the relay runs. Measured on the Project X relay: only `relay.log` was large; `state.json` (384 KB) holds no provider output and the live call logs
are under 1 MB, so nothing else needed a cap.

## Who uses the memory: tags and peaks

`python dashboard/perfsample.py run run.jsonl --project <project folder>` records as before and, every 6th sample (`--tag-every N`), reads the full process list and tags every
program by who started it: **relay worker** (the shell running a relay script), **builder lane** (an AI tool working in a lane folder), **ai command line**, **ai app** (the Claude,
ChatGPT and Codex desktop apps), **godot**, **ffmpeg**, **whisper**, **test server**, **relay other** (anything else a relay worker started), **app window** (Agent Relay and its
helpers) and **other**. It also records the sizes of the relay logs and the `.relay` folder (without its clips).

`python dashboard/perfsample.py peaks run.jsonl` prints, per tag, the peak, the 95th percentile and the average memory, and how the log files grew; `--json` for scripts.
Read-only: the process list is the slow part (a second or two on Windows), which is why it is read every few samples and not every one.

## Talk timing

Every Talk reply logs the time from sending what was said to the first words on the screen and to the first spoken word, per AI, to `talk-timing.jsonl` in the app's data
folder (numbers and the AI's name only). `python dashboard/perfsample.py talk` prints the median and 95th percentile per AI. This is the baseline for #78.
