# Memory guards (part of #85)

Goal: the relay must not push a 16 GB PC into swap, and the person's browser stays smooth. Everything below only ever **holds back**; where memory cannot be read, or the floor is 0, nothing is held back.

## Parallel lanes (`template/relay-memory.py`, called by `relay-parallel.sh`)
Free memory is the smaller of free RAM and free commit charge (Windows `GlobalMemoryStatusEx`, Linux `/proc/meminfo`). Lanes allowed = (free - floor) / memory per lane, at most as many as were wanted.

- Before the dispatcher is asked (so no AI call is spent on lanes that cannot start): fewer than two lanes fit -> the round runs one task at a time and logs `waiting for memory: memory is tight (...)`.
- Two or more fit but not all: the plan is cut to the lanes that fit, the others are planned again in a later round.
- Overview shows a "Short of memory" line while a recent round was held back.
- Settings in `relay.settings.json`: `memoryFloorMB` (default 3072, `0` turns the guard off) and `laneMemoryMB` (default 1500; `"auto"` currently means that default).
- The serial relay (one task at a time) is never held back by this guard.

## Godot runs started from the Tests tab (`testruns.py`)
A command that names `godot` is guarded: one at a time across projects, only while free memory is above the floor (refused with the numbers and the setting to change), at below-normal priority (Windows priority class, Linux nice 5), inside a Windows Job Object (the OS ends the tree if the app dies; closed when the run ends), and ended after `godotTimeoutMinutes` (default 30, `0` = no limit; shown as "Ended" on the Tests tab). Other test commands are unchanged.

## Not done (so #85 stays open)
- **Auto from measured peaks**: `laneMemoryMB: "auto"` is the fixed default 1500 MB. #83's per-tag peaks are totals over all processes of a kind, not per lane, so they are not used automatically; set `laneMemoryMB` by hand from `perfsample.py peaks`.
- **Lower priority and a Job Object for the relay's own AI children and encoders**: the relay's scripts start those from bash; nothing here changes how they are started.
- **Side lanes and the relay's own test command** (including Godot started by the relay) are not guarded; only the parallel round and the Tests tab are.
- **A UI for the two settings** (edit `relay.settings.json`).
- **The measurement** (3 lanes plus Godot with the browser open, no page-file growth in the sampler) was not run. Tested: the lane arithmetic with a fake reader, the shell guard, whole relay runs with a fake reader, the Windows priority class and Job Object (real processes), and the Godot limits with real sleeping processes.
