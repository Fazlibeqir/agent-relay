"""Role files: the owner can see and change what each AI role is told, without reading code.

  python relay-roles.py get <role>        print the text for the role (stdin or $RELAY_ROLE_DEFAULT is the built-in text that is used when there is no file)
  python relay-roles.py list              JSON: for every role, where its text comes from and a hash
  python relay-roles.py snapshot          remember the role files (call it just before an AI runs)
  python relay-roles.py guard             put back anything an AI changed in the role files since the snapshot; exit 3 when it had to

Files, first match wins:   <project>/.relay/roles/<role>.md   (this project only)
                           <app data>/AgentRelay/roles/<role>.md   (every project on this computer)
                           the built-in text (what the relay said before role files existed)

Only the role's own instruction is replaceable. The rules about gates, evidence, committing and permissions stay in the relay's code and are added after
the role text, so a role file cannot remove them. A file that is empty, not text, or larger than 8 KB is ignored (the built-in text is used) and the
reason is printed to stderr. Only the app writes role files (it shows the owner a diff first); the relay puts back any change an AI makes."""
import hashlib, json, os, pathlib, shutil, sys

ROLES = ("dispatcher", "builder", "reviewer", "cleaner")
MAX_BYTES = 8192


def app_dir():
    if os.name == "nt" and os.environ.get("APPDATA"): return pathlib.Path(os.environ["APPDATA"]) / "AgentRelay"
    return pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or (pathlib.Path.home() / ".config")) / "AgentRelay"


def project_dir(root=None):
    return pathlib.Path(root or os.getcwd()) / ".relay" / "roles"


def read_role(path):
    """(text, problem). text is None when the file is missing or unusable; problem says why when it exists but is not used."""
    try: raw = pathlib.Path(path).read_bytes()
    except FileNotFoundError: return None, None
    except OSError as ex: return None, "cannot be read (%s)" % ex
    if len(raw) > MAX_BYTES: return None, "is larger than %d KB" % (MAX_BYTES // 1024)
    if b"\x00" in raw: return None, "is not a text file"
    try: text = raw.decode("utf-8-sig")
    except UnicodeDecodeError: return None, "is not UTF-8 text"
    text = text.replace("\r\n", "\n").strip()
    return (text, None) if text else (None, "is empty")


def resolve(role, default, root=None):
    """{role, source: project|app|built-in, text, hash, path, problems}"""
    problems = []
    for source, base in (("project", project_dir(root)), ("app", app_dir() / "roles")):
        path = base / (role + ".md")
        text, problem = read_role(path)
        if problem: problems.append("%s role file %s %s: ignored" % (source, path.name, problem))
        if text is not None:
            return {"role": role, "source": source, "text": text, "hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], "path": str(path), "problems": problems}
    return {"role": role, "source": "built-in", "text": default, "hash": hashlib.sha256(default.encode("utf-8")).hexdigest()[:12], "path": "", "problems": problems}


def snapshot_dir(root=None, sub="roles"):
    return pathlib.Path(root or os.getcwd()) / ".relay" / (sub + ".snapshot")


def snapshot(root=None):
    """Remember the role files and the skill files (relay-skills.py): only the app changes either."""
    for sub in ("roles", "skills"):
        src, dst = pathlib.Path(root or os.getcwd()) / ".relay" / sub, snapshot_dir(root, sub)
        shutil.rmtree(dst, ignore_errors=True)
        dst.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            for p in src.iterdir():
                if p.is_file() and p.suffix == ".md": shutil.copyfile(p, dst / p.name)


def guard(root=None):
    """Put the role and skill files back as the snapshot has them. Returns the names that had been changed, added or removed (skills as skills/<name>)."""
    out = _guard_dir(project_dir(root), snapshot_dir(root))
    out += ["skills/" + n for n in _guard_dir(pathlib.Path(root or os.getcwd()) / ".relay" / "skills", snapshot_dir(root, "skills"))]
    return sorted(out)


def _guard_dir(src, snap):
    if not snap.is_dir(): return []
    changed = []
    before = {p.name: p.read_bytes() for p in snap.iterdir() if p.is_file()}
    now = {p.name: p for p in src.iterdir() if p.is_file()} if src.is_dir() else {}
    for name, data in before.items():
        cur = now.get(name)
        if cur is None or cur.read_bytes() != data:
            src.mkdir(parents=True, exist_ok=True)
            (src / name).write_bytes(data); changed.append(name)
    for name, p in now.items():
        if name not in before:
            try: p.unlink()
            except OSError: pass
            changed.append(name)
    return sorted(set(changed))


def listing(root=None):
    return [{k: v for k, v in resolve(r, "", root).items() if k != "text"} for r in ROLES]


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "get" and len(argv) > 2 and argv[2] in ROLES:
        default = os.environ.get("RELAY_ROLE_DEFAULT")
        if default is None and not sys.stdin.isatty(): default = sys.stdin.read()
        r = resolve(argv[2], (default or "").rstrip("\n"))
        for p in r["problems"]: print("roles: " + p, file=sys.stderr)
        if r["source"] != "built-in": print("roles: %s uses its %s role file (%s)" % (argv[2], r["source"], r["hash"]), file=sys.stderr)
        sys.stdout.buffer.write(r["text"].encode("utf-8"))
        return 0
    if cmd == "list": print(json.dumps(listing())); return 0
    if cmd == "snapshot": snapshot(); return 0
    if cmd == "guard":
        changed = guard()
        if changed: print("roles: an AI changed the role files %s: put back" % ", ".join(changed), file=sys.stderr); return 3
        return 0
    print(__doc__, file=sys.stderr); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
