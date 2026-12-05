"""The Reports tab's inbox: problems people reported on the project's GitHub (issues with the label from-app), grouped so one mistake that five people hit is one
item, each with the text to plan a fix from. Read only: it never writes to GitHub. The GitHub CLI does the asking, with the person's own sign-in."""
import json
import pathlib
import re
import subprocess

import appapi
import osops

LABEL = "from-app"
FP = re.compile(r"fingerprint:\s*([0-9a-f]{10})")
SEEN = re.compile(r"Times seen:\s*(\d+)")
REMOTE = re.compile(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def repo_slug(relay):
    """owner/name of the project's GitHub repository, or ''."""
    try:
        out = subprocess.run(["git", "-C", str(relay), "remote", "get-url", "origin"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return ""
    m = REMOTE.search(out.stdout.strip()) if out.returncode == 0 else None
    return "%s/%s" % m.groups() if m else ""


def group(issues):
    """Issues from the same fingerprint become one item, the newest first."""
    groups = {}
    for issue in issues:
        body = str(issue.get("body") or "")
        m = FP.search(body)
        key = m.group(1) if m else "issue-%s" % issue.get("number")
        g = groups.setdefault(key, {"key": key, "title": "", "issues": [], "times": 0, "text": ""})
        g["issues"].append({"number": issue.get("number"), "url": issue.get("url", ""), "at": issue.get("createdAt", "")})
        seen = SEEN.search(body)
        g["times"] += int(seen.group(1)) if seen else 1
        if not g["title"]:
            g["title"] = re.sub(r"^\[from app\]\s*", "", str(issue.get("title") or "A problem"))[:140]
            g["text"] = body[:3500]
    for g in groups.values():
        g["people"] = len(g["issues"])
    return sorted(groups.values(), key=lambda g: max(i["at"] for i in g["issues"]), reverse=True)


def plan_goal(item, slug):
    first = item["issues"][0]
    return ("Fix this problem reported for %s (GitHub issue #%s, %d report%s).\n\nFind the cause, plan the smallest safe fix, and name a test that would have caught it.\n\n"
            "What was reported:\n%s" % (slug or "this project", first["number"], item["people"], "" if item["people"] == 1 else "s", item["text"]))


def issues(relay):
    """{"ok", "repo", "items", "error"}: the grouped open problems for the project's repository."""
    slug = repo_slug(relay)
    if not slug:
        return {"ok": True, "repo": "", "items": [], "note": "This project is not on GitHub, so there is nothing to read here."}
    tool = appapi.toolchain_status("gh")
    if not tool["found"]:
        return {"ok": False, "repo": slug, "items": [], "error": "Install the GitHub CLI (it is under Setup) to read the reports."}
    try:
        rc, out = osops.run(tool["found"], ["issue", "list", "--repo", slug, "--label", LABEL, "--state", "open", "--limit", "50", "--json", "number,title,body,url,createdAt"], 40)
    except Exception as exc:
        return {"ok": False, "repo": slug, "items": [], "error": "Could not read GitHub: " + str(exc)[:120]}
    if rc != 0:
        return {"ok": False, "repo": slug, "items": [], "error": "Could not read GitHub. Sign in to it under Setup, then try again."}
    try:
        data = json.loads(out)
    except ValueError:
        return {"ok": False, "repo": slug, "items": [], "error": "GitHub answered in a way that could not be read."}
    items = group([i for i in data if isinstance(i, dict)]) if isinstance(data, list) else []
    for item in items:
        item["goal"] = plan_goal(item, slug)
    return {"ok": True, "repo": slug, "items": items}
