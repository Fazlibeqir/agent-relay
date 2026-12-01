"""Relay-checked skills: a skill is a Markdown file that says what a kind of work must show, and the RELAY (not an AI) checks it.

  python relay-skills.py list                                         JSON: the skills there are (project files first, then the built-in ones)
  python relay-skills.py evidence <task file> --before A --after B --suite <PASS|FAIL...>
                                                                      prints the checked evidence for the skills a task names ('Skill: name, name' line); nothing when it names none

A skill file is <project>/.relay/skills/<name>.md (name: lowercase letters, digits, dashes). Lines that start with 'check:' are the checks; everything else is
guidance for people. The vocabulary is closed and nothing is ever executed:
  check: file-exists <path>             the file exists in the project
  check: file-changed <glob>            the round's commits changed a file that matches the glob (e.g. *test*)
  check: file-changed-not <glob>        ... and changed at least one file that does not match it (the fix, not only its test)
  check: grep <regex> <path or glob>    a line of a matching file matches the regex
  check: tests-pass                     the project's test command passed on this round
Paths are inside the project (no absolute paths, no '..'). An unknown check is shown as ignored, never run.

The result is evidence for the reviewer, like the test output: it never ticks a gate by itself. Only the app writes skill files; the relay puts back any change an AI makes."""
import fnmatch, glob, json, os, pathlib, re, subprocess, sys

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_BYTES = 8192
MAX_FILE = 1_000_000
MAX_FILES = 200

BUILTIN = {
    "feature-with-test": """A new feature arrives with a test that covers it.
check: file-changed *test*
check: file-changed-not *test*
check: tests-pass
""",
    "bug-fix-with-repro-test": """A bug fix arrives with a test that failed before the fix, and the fix itself is more than the test.
check: file-changed *test*
check: file-changed-not *test*
check: tests-pass
""",
}


def skills_dir(root=None):
    return pathlib.Path(root or os.getcwd()) / ".relay" / "skills"


def load(name, root=None):
    """(text, source) or (None, reason)."""
    if not NAME.match(name or ""): return None, "not a skill name"
    path = skills_dir(root) / (name + ".md")
    try: raw = path.read_bytes()
    except FileNotFoundError: raw = None
    except OSError as ex: return None, "cannot be read (%s)" % ex
    if raw is not None:
        if len(raw) > MAX_BYTES or b"\x00" in raw: return None, "is not a usable skill file (too large or not text)"
        try: return raw.decode("utf-8-sig").replace("\r\n", "\n"), "project"
        except UnicodeDecodeError: return None, "is not UTF-8 text"
    if name in BUILTIN: return BUILTIN[name], "built-in"
    return None, "no such skill"


def parse(text):
    checks, guidance = [], []
    for line in text.split("\n"):
        m = re.match(r"^\s*check:\s*(\S+)\s*(.*?)\s*$", line, re.I)
        if m: checks.append((m.group(1).lower(), m.group(2)))
        elif line.strip(): guidance.append(line.strip())
    return checks, guidance


def listing(root=None):
    out, seen = [], set()
    d = skills_dir(root)
    names = sorted(p.stem for p in d.glob("*.md")) if d.is_dir() else []
    for name in names + sorted(BUILTIN):
        if name in seen or not NAME.match(name): continue
        seen.add(name)
        text, source = load(name, root)
        if text is None: out.append({"name": name, "source": "project", "problem": source}); continue
        checks, guidance = parse(text)
        out.append({"name": name, "source": source, "checks": len(checks), "about": guidance[0] if guidance else ""})
    return out


def safe_rel(p):
    p = (p or "").strip().replace("\\", "/")
    if not p or p.startswith("/") or re.match(r"^[A-Za-z]:", p) or ".." in p.split("/"): return None
    return p


def changed_files(before, after, root=None):
    if not (re.match(r"^[0-9a-zA-Z._/^~-]{1,100}$", before or "") and re.match(r"^[0-9a-zA-Z._/^~-]{1,100}$", after or "")): return None
    try:
        r = subprocess.run(["git", "diff", "--name-only", before, after], cwd=str(root or os.getcwd()), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError): return None
    return [l.strip() for l in r.stdout.split("\n") if l.strip()] if r.returncode == 0 else None


def run_check(kind, arg, ctx):
    """(True|False|None, what). None: not a check this relay knows, so it is not run."""
    root = ctx["root"]
    if kind == "tests-pass":
        s = ctx["suite"].lower()
        return ("pass" in s and "fail" not in s), "the project's tests passed (%s)" % (ctx["suite"] or "no result")
    if kind == "file-exists":
        p = safe_rel(arg)
        return (bool(p) and (pathlib.Path(root) / p).exists()), "%s exists" % (arg or "?")
    if kind in ("file-changed", "file-changed-not"):
        if ctx["changed"] is None: return False, "%s %s (could not read the round's changes)" % (kind, arg)
        pat = arg or "*"
        hit = [f for f in ctx["changed"] if fnmatch.fnmatch(f, pat)]
        if kind == "file-changed": return bool(hit), "this round changed a file matching %s%s" % (pat, " (" + ", ".join(hit[:3]) + ")" if hit else "")
        other = [f for f in ctx["changed"] if not fnmatch.fnmatch(f, pat)]
        return bool(other), "this round changed a file not matching %s%s" % (pat, " (" + ", ".join(other[:3]) + ")" if other else "")
    if kind == "grep":
        parts = arg.rsplit(None, 1)
        if len(parts) != 2: return False, "grep needs '<regex> <path>'"
        rx, where = parts[0], safe_rel(parts[1])
        if not where or len(rx) > 200: return False, "grep %s: path or pattern not allowed" % arg
        try: pat = re.compile(rx)
        except re.error: return False, "grep %s: not a valid pattern" % rx
        n = 0
        for f in sorted(glob.glob(str(pathlib.Path(root) / where), recursive=True))[:MAX_FILES]:
            fp = pathlib.Path(f)
            try:
                if not fp.is_file() or fp.stat().st_size > MAX_FILE: continue
                for line in fp.read_text(encoding="utf-8", errors="replace").split("\n"):
                    if pat.search(line): return True, "%s matches in %s" % (rx, fp.relative_to(root).as_posix())
            except (OSError, ValueError): continue
        return False, "%s matches nothing in %s" % (rx, where)
    return None, "%s is not a check the relay knows: ignored" % kind


def task_skills(task_path):
    try: text = pathlib.Path(task_path).read_text(encoding="utf-8", errors="replace")
    except OSError: return []
    names = []
    for m in re.finditer(r"^\s*(?:[-*]\s*)?\**skills?\**\s*:\s*(.+)$", text, re.I | re.M):
        for n in re.split(r"[,\s]+", m.group(1).strip().strip("*`")):
            n = n.strip("`*")
            if n and n not in names: names.append(n)
    return names[:5]


def evidence(task_path, before, after, suite, root=None):
    names = task_skills(task_path)
    if not names: return ""
    root = pathlib.Path(root or os.getcwd())
    ctx = {"root": root, "suite": suite or "", "changed": changed_files(before, after, root)}
    lines = ["Relay-checked skills (computed by the relay from this round's commits and files, not by an AI; evidence only, it does not tick a gate):"]
    for name in names:
        text, source = load(name, root)
        if text is None: lines.append("  skill %s: %s" % (name, source)); continue
        checks, _ = parse(text)
        results = [(run_check(k, a, ctx)) for k, a in checks]
        failed = sum(1 for ok, _ in results if ok is False)
        lines.append("  skill %s (%s): %s" % (name, source, "ALL CHECKS PASS" if checks and not failed and all(ok is not None for ok, _ in results) else "%d check(s) FAIL" % failed if failed else "no checks"))
        for ok, what in results: lines.append("    %s %s" % ({True: "PASS", False: "FAIL", None: "SKIP"}[ok], what))
    return "\n".join(lines)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "list": print(json.dumps(listing())); return 0
    if cmd == "evidence" and len(argv) > 2:
        opts = {argv[i]: argv[i + 1] for i in range(3, len(argv) - 1, 2) if argv[i].startswith("--")}
        out = evidence(argv[2], opts.get("--before", ""), opts.get("--after", ""), opts.get("--suite", ""))
        if out: print(out)
        return 0
    print(__doc__, file=sys.stderr); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
