"""Run the test suite in a smarter way than "all of it, every time".

  python tools/run_tests.py --changed [BASE]   only the test files that cover what changed since BASE (default: origin/main) plus uncommitted edits
  python tools/run_tests.py --shard I/N        the I-th of N balanced groups of test files (CI runs the groups in parallel)
  python tools/run_tests.py --list-shards N    print the groups as JSON (for the CI matrix)
  python tools/run_tests.py                    everything, one after the other

--changed maps a changed file to the tests that mention it by name (template/relay-lib.sh -> every test file that says "relay-lib"); a changed
test file runs itself; a change it cannot map to any test (docs, assets) runs nothing; a change to the tests' own helpers runs everything.
Every run prints its slowest tests, so the slow ones can be found and cut.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# Seconds measured on a laptop: the end-to-end relay scripts dominate. Files not listed are estimated from their size and how often they start processes.
MEASURED = {"test_side_lanes.py": 320, "test_spare_chores.py": 150}
EVERYTHING = ("tests/helpers.py", "tests/conftest.py", "tools/run_tests.py", ".github/workflows/tests.yml")


def files():
    return sorted(p.name for p in TESTS.glob("test_*.py"))


def weight(name):
    if name in MEASURED:
        return MEASURED[name]
    text = (TESTS / name).read_text(encoding="utf-8", errors="replace")
    return 2 + len(text) / 4000 + 4 * len(re.findall(r"subprocess|\bbash\b|run_relay|Popen", text))


def shards(n):
    """Greedy balancing: the heaviest file goes to the lightest group."""
    groups = [{"files": [], "load": 0.0} for _ in range(n)]
    for name in sorted(files(), key=weight, reverse=True):
        g = min(groups, key=lambda x: x["load"])
        g["files"].append(name)
        g["load"] += weight(name)
    return [sorted(g["files"]) for g in groups if g["files"]]


def changed_files(base):
    out = subprocess.run(["git", "diff", "--name-only", base + "...HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    out += subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    out += subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    return sorted(set(out))


def covering(changed):
    """The test files that cover the changed files, or None when everything must run."""
    if any(c in EVERYTHING for c in changed):
        return None
    wanted = set()
    texts = {name: (TESTS / name).read_text(encoding="utf-8", errors="replace") for name in files()}
    for c in changed:
        p = Path(c)
        if p.parts[:1] == ("tests",) and p.name in texts:
            wanted.add(p.name)
            continue
        if p.parts[:1] not in (("template",), ("dashboard",), ("integrations",), ("tools",)) and p.suffix not in (".py", ".sh", ".html", ".js"):
            continue                                     # docs, images, workflow files: no test reads them
        # the file itself, then every source file that mentions it (a script that sources it, a page that serves it): their tests cover it too
        for who in {p.name} | dependents(p):
            for name, text in texts.items():
                if who in text or Path(who).stem in text:
                    wanted.add(name)
    return sorted(wanted)


def dependents(changed):
    """Names of the source files that mention the changed file by name (one step: that is enough to follow sourced scripts and served pages)."""
    found = set()
    for folder in ("template",):                      # scripts that source or call it; the app lists every file by name, which would pull in everything
        for f in (ROOT / folder).glob("*"):
            if f.is_file() and f.suffix in (".py", ".sh", ".html", ".js") and f.name != changed.name:
                if changed.name in f.read_text(encoding="utf-8", errors="replace"):
                    found.add(f.name)
    return found


def run(names):
    if not names:
        print("no test covers these changes")
        return 0
    cmd = [sys.executable, "-m", "unittest", "--durations", "15"] + [n[:-3] for n in names]
    print("running %d test file(s): %s" % (len(names), ", ".join(names)), flush=True)
    env = {**os.environ, "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")}    # the app modules sit in the repository root
    return subprocess.run(cmd, cwd=TESTS, env=env).returncode


def main(argv):
    if argv[:1] == ["--list-shards"]:
        n = int(argv[1]) if len(argv) > 1 else 6
        print(json.dumps({"include": [{"id": i + 1, "files": " ".join(f)} for i, f in enumerate(shards(n))]}))
        return 0
    if argv[:1] == ["--shard"]:
        i, n = (int(x) for x in argv[1].split("/"))
        return run(shards(n)[i - 1])
    if argv[:1] == ["--changed"]:
        names = covering(changed_files(argv[1] if len(argv) > 1 else "origin/main"))
        return run(files() if names is None else names)
    return run(files())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
