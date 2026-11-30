"""Which version of Agent Relay this is. The window menu, the About box and /api/about all read it from here.

Order: the AGENT_RELAY_VERSION environment variable; a VERSION file (the release build writes one from the tag, so a downloaded app always has it);
`git describe` when running from a source checkout; otherwise "dev"."""
import functools, os, pathlib, subprocess, sys

REPO_URL = "https://github.com/Fazlibeqir/agent-relay"
RELEASES_URL = REPO_URL + "/releases"
HERE = pathlib.Path(__file__).resolve().parent


def _roots():
    roots = [pathlib.Path(sys._MEIPASS)] if hasattr(sys, "_MEIPASS") else []
    return roots + [HERE, HERE.parent]


@functools.lru_cache(maxsize=1)
def version():
    value = os.environ.get("AGENT_RELAY_VERSION", "").strip()
    if value: return value
    for root in _roots():
        try: text = (root / "VERSION").read_text(encoding="utf-8").strip()
        except OSError: continue
        if text: return text.lstrip("v")
    try:
        r = subprocess.run(["git", "-C", str(HERE), "describe", "--tags", "--always", "--dirty"], capture_output=True, text=True, timeout=5,
                           stdin=subprocess.DEVNULL, creationflags=0x08000000 if os.name == "nt" else 0)
        if r.returncode == 0 and r.stdout.strip(): return r.stdout.strip().lstrip("v") + " (source checkout)"
    except (OSError, subprocess.SubprocessError):
        pass
    return "dev"


def info():
    return {"name": "Agent Relay", "version": version(), "python": sys.version.split()[0], "platform": sys.platform, "repo": REPO_URL, "releases": RELEASES_URL}
