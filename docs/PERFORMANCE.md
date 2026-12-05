# Performance: measure, then change

## Recording what the machine does

`python dashboard/perfsample.py run perf.jsonl --interval 5` records processor, memory, page file, disk and graphics card use, plus the biggest programs by memory, every few seconds until Ctrl+C (or `--seconds N`). `python dashboard/perfsample.py report perf.jsonl` summarises it and says where the machine ran short and who was using the memory at the worst moment. `perfsample.py now` prints one snapshot. It only reads system counters (standard library plus `tasklist`, `typeperf` and `nvidia-smi` where they exist) and changes nothing.

Start it before a relay run and read the report after, then change only what the numbers justify (for example fewer builder lanes when memory runs short, or fast-drive project folders when the disk is the limit).

First finding on the owner's PC (16 GB): the browser used about 6.6 GB across 95 processes, the Claude and ChatGPT apps another 3 GB, and the relay's own tools were a small part. The processor averaged about 6% and the graphics card was idle.

## Forgotten programs (Storage tab)

Test servers, headless game runs, video encoders and browser helpers that the relay's tools started and left running for hours, with their parent gone, are listed under "Forgotten programs" and closed only when the person presses the button. Each is checked again just before it is closed (same number, same start time, still a leftover).

Never listed: this app and what started it, the relay and everything it started, browsers, chat apps, games and the AI apps. A program must be orphaned, older than 3 hours (12 for browser helpers) and match a short list of what the relay's tools start.
