# Memory guards (part of #85)

Goal: the relay must not push a 16 GB PC into swap, and the person's browser stays smooth. Everything below only ever **holds back**; where memory cannot be read, or the floor is 0, nothing is held back.

## Parallel lanes (`template/relay-memory.py`, called by `relay-parallel.sh`)
Free memory is the smaller of free RAM and free commit charge (Windows `GlobalMemoryStatusEx`, Linux `/proc/meminfo`). Lanes allowed = (free - floor) / memory per lane, at most as many as were wanted.

- Before the dispatcher is asked (so no AI call is spent on lanes that cannot start): fewer than two lanes fit -> the round runs one task at a time and logs `waiting for memory: memory is tight (...)`.
- Two or more fit but not all: the plan is cut to the lanes that fit, the others are planned again in a later round.
- Overview shows a "Short of memory" line while a recent round was held back.
- Settings in `relay.settings.json`: `memoryFloorMB` (default 3072, `0` turns the guard off) and `laneMemoryMB` (`"auto"` = measured, default 1500 until measured; or a number).
- The serial relay (one task at a time) is never held back by this guard.

## Godot runs started from the Tests tab (`testruns.py`)
A command that names `godot` is guarded: one at a time across projects, only while free memory is above the floor (refused with the numbers and the setting to change), at below-normal priority (Windows priority class, Linux nice 5), inside a Windows Job Object (the OS ends the tree if the app dies; closed when the run ends), and ended after `godotTimeoutMinutes` (default 60, `0` = no limit; shown as "Ended" on the Tests tab). Other test commands are unchanged.

## What the relay itself does (`relay-files.sh`, `relay-parallel.sh`, `relay-memory.py`)
- **Measured lane size.** While lanes run, `relay-memory.py watch` samples free memory into `.relay/mem-watch.json`; afterwards `learn` stores the largest drop divided by the lanes that ran. With `laneMemoryMB: "auto"` (the default) the next rounds use the measured value (decayed to 70% each round so one heavy round does not stick forever, clamped 300-8000 MB); before anything has been measured the default 1500 is used. A number in the setting always wins over the measurement. The measurement is the machine's total drop, so other programs starting at the same time can make it look larger: it errs on the side of fewer lanes.
- **Side lanes** (a second builder next to the main one) start only if they fit, and are cut to the number that fits.
- **Lower priority.** The relay re-starts itself under `nice -n 5` (Windows: below-normal priority class, which its AI children and encoders inherit), so the person's browser and game stay smooth. Setting `lowPriority` (default on); off = normal priority as before.
- **Godot in the relay's own test command.** A test command that names `godot` runs through `relay-memory.py godot-run`: one Godot run at a time per project (`.relay/godot.lock`, a dead owner or a lock older than the time limit is broken), waits up to 10 minutes for free memory above the floor and then goes on anyway (the relay must not stall forever), and is ended after `godotTimeoutMinutes` (default 60, 0 = no limit; exit code 124). Every other test command is unchanged.
- **Settings page**: the four settings (floor, lane size, Godot minutes, low priority) are on the settings page.

## Not done
- **No Job Object around the relay's own process tree, on purpose.** The relay must keep running after the app window is closed, so the OS may not end it with the app. (The Tests tab's Godot runs do have one.)
- **The measurement itself** (3 lanes plus Godot with the browser open, checking the sampler for page-file growth) was not run on a real project; it needs the owner's machine and a real Godot project. Tested: lane arithmetic and the measured-size learning with a fake reader, the shell guard, whole relay runs with a fake reader, the Windows priority class (real processes, on and off), `godot-run` limits with real sleeping processes, and the Linux memory/nice branches only by reading (not run on Linux).
