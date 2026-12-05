"""Keeps relay.log from growing without end (one project's reached 181 MB, and the app reads it on every status check).

  python relay-logs.py rotate [relay.log] [--max-mb 20] [--keep 2] [--force]   rotate when the file is over the size (or at once with --force)
  python relay-logs.py status [relay.log]                                       sizes of the log and its rotated copies

Rotation copies the log into relay.log.1.gz (older ones move to .2.gz and so on; beyond --keep they are deleted) and then empties relay.log in place. It is never
renamed or deleted: the relay's own lines are appended with `>>` and `tee -a` (and a worker may still hold the file open; on Windows a held file cannot be
renamed), so emptying it in place is the only change that keeps a writer's open file working. Lines written while the copy runs are copied too: the copy repeats until the file stops
growing before it is emptied. One window remains: a line a writer appends in the instant between the last size check and the truncation is lost. The relay rotates at the start
of a round, when no other worker of its own is writing, so it loses nothing there; a rotation from the Storage tab while the relay runs can, rarely, lose a line. At most --keep rotated files plus the log itself remain.
"""
import gzip
import json
import os
import sys
import time
from pathlib import Path

MAX_MB = 20
KEEP = 2
CHUNK = 1024 * 1024


def rotated(path, n):
    return path.with_name(path.name + "." + str(n) + ".gz")


def rotate(path, max_mb=MAX_MB, keep=KEEP, force=False):
    """Returns {"rotated": bool, "bytes": size before, "files": [names left]}."""
    path = Path(path)
    keep = max(1, int(keep))
    try:
        size = path.stat().st_size
    except OSError:
        return {"rotated": False, "bytes": 0, "files": []}
    if size <= 0 or (size < max_mb * 1024 * 1024 and not force):
        return {"rotated": False, "bytes": size, "files": names(path)}
    scratch = path.with_name(path.name + ".rotating")
    copied = 0
    try:
        with open(path, "rb") as source, gzip.open(scratch, "wb", compresslevel=6) as out:
            while True:
                current = os.fstat(source.fileno()).st_size
                if current < copied:                    # something else emptied it: nothing more to copy
                    break
                while copied < current:
                    block = source.read(min(CHUNK, current - copied))
                    if not block:
                        break
                    out.write(block)
                    copied += len(block)
                if os.fstat(source.fileno()).st_size == copied:
                    # nothing was added during the last pass: empty it now. A line appended between this check and the next call is the only thing a
                    # writer could still lose, which is why the check and the truncation are back to back.
                    with open(path, "r+b") as target:
                        if os.fstat(target.fileno()).st_size == copied:
                            target.truncate(0)
                            break
        for n in range(keep, 0, -1):
            old = rotated(path, n)
            if n == keep:
                old.unlink(missing_ok=True)
            elif old.exists():
                os.replace(old, rotated(path, n + 1))
        os.replace(scratch, rotated(path, 1))
    finally:
        scratch.unlink(missing_ok=True)
    for n in range(keep + 1, keep + 8):                  # leftovers of an earlier, larger setting
        rotated(path, n).unlink(missing_ok=True)
    return {"rotated": True, "bytes": size, "files": names(path)}


def names(path):
    path = Path(path)
    out = [path.name] if path.exists() else []
    out += [p.name for p in sorted(path.parent.glob(path.name + ".*.gz"))]
    return out


def status(path):
    path = Path(path)
    rows = []
    for name in names(path):
        try:
            rows.append({"name": name, "bytes": (path.parent / name).stat().st_size})
        except OSError:
            pass
    return {"files": rows, "bytes": sum(r["bytes"] for r in rows), "logBytes": next((r["bytes"] for r in rows if r["name"] == path.name), 0)}


def main(argv):
    args = [a for a in argv[1:]]
    cmd = args.pop(0) if args else ""
    opts = {"--max-mb": MAX_MB, "--keep": KEEP}
    force = False
    rest = []
    while args:
        a = args.pop(0)
        if a == "--force":
            force = True
        elif a in opts and args:
            opts[a] = float(args.pop(0)) if a == "--max-mb" else int(args.pop(0))
        else:
            rest.append(a)
    path = rest[0] if rest else "relay.log"
    if cmd == "rotate":
        print(json.dumps(rotate(path, opts["--max-mb"], opts["--keep"], force)))
    elif cmd == "status":
        print(json.dumps(status(path)))
    else:
        sys.exit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
