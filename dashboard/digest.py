import hashlib, html, json, pathlib, re, subprocess, time
from urllib.parse import urlencode

import appapi
import reviewhistory
import reviewmedia

NOTE_SPLIT = re.compile(r"(only human gates? remain[^:]*:|human gates? (?:remain|still open|open)[^:]*:|owner should)", re.I)


def _queue_notes(project):
    notes, order = {}, []
    q = pathlib.Path(project) / "PLAYTEST_QUEUE.md"
    if not q.exists(): return notes, order
    for line in q.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^(T\d+[a-z]?)\s+[—-]\s+(.*?)\s+[—-]\s+(.*)$", line)
        if m:
            notes[m.group(1)] = (m.group(2), m.group(3)); order.append(m.group(1))
    return notes, order


def _open_gates(project, tid):
    f = pathlib.Path(project) / "tasks" / (tid + ".md")
    if not f.exists(): return []
    out = []
    for l in f.read_text(encoding="utf-8", errors="replace").splitlines():
        m = appapi.GATE_LINE.match(l)
        if m and m.group(1) == " ": out.append(m.group(2).strip())
    return out


def _commits(project, tid):
    try:
        r = subprocess.run(["git", "-C", str(project), "log", "--format=%h|%ad|%s", "--date=short", "-3", "-E", "--grep", "^" + tid + "[: ]"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=appapi.NO_WINDOW)
        return [l.split("|", 2) for l in r.stdout.splitlines() if l.count("|") >= 2]
    except OSError:
        return []


def active_review(runtime, state, task, history):
    if not history or history[-1]["status"] != "pending" or task["state"] == "done":
        return None
    if task["state"] != "owner" and appapi.relay_script(runtime.root) != "relay.sh":
        return None
    try:
        return runtime.require_review(state, task["id"], history[-1]["id"])
    except ValueError:
        return None


def items(project):
    tasks = {t["id"]: t for t in appapi.list_tasks(project)}
    notes, order = _queue_notes(project)
    ids = list(order) + [i for i, t in tasks.items() if t["state"] == "owner" and i not in order]
    mode = appapi.relay_script(project)
    if mode == "relay-files.sh":
        human_blocked = appapi.task_reader().parked(pathlib.Path(project))
        ids = [ident for ident in ids if tasks.get(ident, {}).get("state") == "owner" or ident in human_blocked]
    reqs = appapi.owner_requests(project) if mode == "relay.sh" else []
    out = []
    runtime = appapi.runtime_for(project)
    state = runtime.state()
    artifacts = state.get("artifacts", {})
    reviews = state.get("reviews", {})
    ids.extend(reviews)
    for tid in dict.fromkeys(ids):
        t = tasks.get(tid)
        if not t: continue
        title, note = notes.get(tid, (re.sub(r"^T\d+[a-z]?\s*[-—]\s*", "", t["title"]), ""))
        m = NOTE_SPLIT.search(note)
        summary, to_try = (note[:m.start()].strip(" —-"), note[m.end() if "owner should" not in m.group(0).lower() else m.start():].strip()) if m else ("", note)
        gates = _open_gates(project, tid)
        history = reviews.get(tid, [])
        active = active_review(runtime, state, t, history)
        files = artifacts.get(tid, [])
        shown = [a for a in files if a.get("reviewId") == active["id"]] if active else [
            a for a in files if not a.get("reviewEvidence")]
        if history:
            shown = shown if active else []
            to_try = active["toTry"] if active else ""
            summary = ""
        last = history[-1] if history else {}
        approved = any(r["task"] == tid and r["kind"] == "approved" for r in reqs) or last.get("status") == "approved"
        fixes = [r for r in reqs if r["task"] == tid and r["kind"] == "fix"]
        rejected = not approved and (bool(fixes) or t.get("fixRequested", False) or last.get("status") == "changes requested")
        reason = next((r["note"] for r in reversed(fixes) if r.get("note")), "") or (last.get("feedback", "") if last.get("status") == "changes requested" else "")
        out.append({"id": tid, "title": title, "completion": 100 if approved else t["completion"], "progressSource": "approved" if approved else t.get("progressSource", "gates"), "gates": t["gates"], "gatesDone": t["gatesDone"], "state": t["state"], "summary": summary, "toTry": to_try,
                    "openGates": gates, "commits": _commits(project, tid), "artifacts": shown,
                    "review": active, "history": [dict(r, artifacts=[a for a in files if a.get("reviewId") == r["id"]])
                                                  for r in history if r != active],
                    "approved": approved, "approvedAt": next((r.get("at", "") for r in reqs if r["task"] == tid and r["kind"] == "approved"), ""), "fix": rejected, "rejected": rejected, "reason": reason})
    return out


def artifact_links(task, artifacts, esc):
    return "".join(
        '<p><a href="/api/artifact?%s" target="_blank" rel="noopener">%s</a> <span class="s m">%s</span></p>'
        % (esc(urlencode({"task": task, "path": item["path"]})), esc(pathlib.Path(item["path"]).name), esc(item.get("note", "")))
        for item in artifacts
    )


def _points(text, esc, keep=3):
    """'(1) do this ... (2) and that ...' becomes numbered rows (the first `keep` shown, the rest folded away); text without numbers stays a paragraph."""
    parts = re.split(r"\s*\((\d{1,2})\)\s+", text)
    if len(parts) < 5: return "<p>%s</p>" % esc(text)
    rows = ['<div class="pt"><b>%s</b><span>%s</span></div>' % (esc(parts[i]), esc(parts[i + 1].strip())) for i in range(1, len(parts) - 1, 2)]
    head = "<p>%s</p>" % esc(parts[0].strip()) if parts[0].strip() else ""
    if len(rows) <= keep: return head + "".join(rows)
    return head + "".join(rows[:keep]) + '<details class="more"><summary>Show %d more step%s</summary>%s</details>' % (len(rows) - keep, "" if len(rows) - keep == 1 else "s", "".join(rows[keep:]))


def _idle(project):
    return [p.read_text(encoding="utf-8", errors="replace").strip() for p in sorted(pathlib.Path(project).glob("relay-idle-*.result"))]


def version(project):
    state = appapi.task_reader().runtime_state(project)
    files = []
    for path in (pathlib.Path(project) / "tasks").glob("T*.md"):
        try:
            stat = path.stat()
            files.append((path.name, stat.st_mtime_ns, stat.st_size))
        except OSError: pass
    for items in state.get("artifacts", {}).values():
        for item in items:
            path = pathlib.Path(project) / item["path"]
            try:
                path.resolve().relative_to(pathlib.Path(project).resolve())
                stat = path.stat()
                files.append((item["path"], stat.st_mtime_ns, stat.st_size))
            except (OSError, ValueError): files.append((item["path"], None, None))
    value = {"reviews": state.get("reviews", {}), "artifacts": state.get("artifacts", {}), "tasks": sorted(files), "recordings": reviewmedia.recordings_signature(project)}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def page(project):
    revision = version(project)
    esc = lambda s: html.escape(str(s or ""))
    its = items(project); mode = appapi.relay_script(project)
    name = pathlib.Path(project).name
    cards = []
    history_rows = []
    logged = {e["task"]: e for e in reviewhistory.load(project) if e["action"] == "approved"}
    review_state = appapi.task_reader().runtime_state(project)
    for k in its:
        review = k["review"]
        if k["approved"]:
            entry = logged.get(k["id"], {})
            when = entry.get("when") or k.get("approvedAt") or ""
            did = entry.get("did") or "; ".join(c[2] for c in k["commits"])
            clip_url = entry.get("clip") or ""
            earlier = False                       # a clip found by task name, not the one that was approved: say so
            if not clip_url:
                found = reviewmedia.recordings(project, k["id"], 1)
                if found: clip_url, earlier = "/api/clip?" + urlencode({"name": found[0]["name"]}), True
            try: when_key = entry.get("at") or time.mktime(time.strptime(when, "%Y-%m-%d %H:%M"))
            except (ValueError, OverflowError): when_key = 0
            history_rows.append((when_key, '<div class="hrow" id="h-%s"><div class="hh"><b>%s</b> <span>%s</span> <span class="b ok">approved</span> <span class="s m">%s%s</span></div>%s%s</div>' % (
                esc(k["id"]), esc(k["id"]), esc(k["title"]), esc(when or "date not recorded"), esc(" · build " + entry["build"][:8]) if entry.get("build") else "",
                '<div class="s did"><b>What was done:</b> %s</div>' % esc(did) if did else '<div class="s m did">No task commits found.</div>',
                '<div class="s"><a href="%s" target="_blank" rel="noopener">%s</a></div>' % (esc(clip_url), "Play an earlier recording" if earlier else "Play the clip") if clip_url else "")))
            continue
        attributes = (' data-revision="%s" data-build="%s"' % (esc(review["id"]), esc(review["build"]))) if review else ""
        ready = bool(review and appapi.task_reader().review_clip(project, k["id"], review_state))
        actions_allowed = bool(review) or mode == "relay.sh"       # approving never needs a clip tied to the build: the page asks "Approve anyway?" first
        state_of = "approved" if k["approved"] else ("rejected" if (k["rejected"] and not review) else "todo")
        if k["approved"]: badge = '<span class="b ok">approved by you · 100%</span>'
        elif review: badge = '<span class="b warn">%s</span>' % ("Needs human sign-off" if ready else "AI preparing clip")
        elif k["rejected"]: badge = '<span class="b bad">rejected · the AIs are fixing it</span>'
        elif mode == "relay.sh": badge = '<span class="b warn">waiting for you</span>'
        else: badge = ""
        gates = "".join("<li>%s</li>" % esc(g) for g in k["openGates"]) or "<li class=m>none listed</li>"
        commits = "".join('<div class="s m"><code>%s</code> %s %s</div>' % (esc(c[0]), esc(c[1]), esc(c[2])) for c in k["commits"]) or '<div class="s m">no commits found for this task</div>'
        summ = ('<details><summary>What the AI did and proved</summary><p>%s</p></details>' % esc(k["summary"])) if k["summary"] else ""
        attachments = artifact_links(k["id"], k["artifacts"], esc)
        clips = []
        pictures = []
        for item in k["artifacts"]:
            url = "/api/artifact?" + urlencode({"task": k["id"], "path": item["path"]})
            suffix = pathlib.Path(item["path"]).suffix.lower()
            if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                pictures.append('<figure><a href="%s" target="_blank" rel="noopener"><img loading="lazy" src="%s" alt="%s"></a><figcaption>%s</figcaption></figure>'
                                % (esc(url), esc(url), esc(item.get("note") or "Screenshot"), esc((item.get("note") or "Screenshot") + " · attached to commit " + item["head"][:8])))
                continue
            if suffix not in (".webm", ".mp4"): continue
            media = item.get("media", {})
            caption = (item.get("note") or "Workflow clip") + " · attached to commit " + item["head"][:8]
            if media.get("projectCommitAtStart"): caption += " · project commit at recording start: " + media["projectCommitAtStart"][:8]
            if media.get("taskChangedDuringCapture"): caption += " · task changed during capture: compare with the current checks"
            if media.get("hasAudio") is False: caption += " · no audio track"
            clips.append('<figure><video controls playsinline preload="none" data-src="%s#t=0.1"></video><figcaption>%s</figcaption><a href="%s" target="_blank" rel="noopener">Open or download clip</a></figure>' % (esc(url), esc(caption), esc(url)))
        tied = bool(clips)
        if not clips:
            for rec in reviewmedia.recordings(project, k["id"]):
                url = "/api/clip?" + urlencode({"name": rec["name"]})
                caption = (rec["camera"] + " camera" if rec["camera"] else "Recorded clip") + (" · %.0f s" % rec["seconds"] if rec["seconds"] else "") \
                    + (" · recorded at commit " + rec["commit"][:8] if rec["commit"] else "") + " · earlier recording, not tied to this review's build"
                clips.append('<figure><video controls playsinline preload="none" data-src="%s#t=0.1"></video><figcaption>%s</figcaption><a href="%s" target="_blank" rel="noopener">Open or download clip</a></figure>' % (esc(url), esc(caption), esc(url)))
        more = ('<details class="more"><summary>%d more clip%s</summary>%s</details>' % (len(clips) - 1, "" if len(clips) == 2 else "s", "".join(clips[1:]))) if len(clips) > 1 else ""
        if clips or pictures:
            recording = '<div class="media" data-clips="%s">%s%s%s</div>' % (esc(k["id"]), "".join(clips[:1]), more, "".join(pictures))
        else:
            wait = "The AI is preparing a clip of this task from its tested build." if review else "No clip recorded for this task yet. The AI records one when the task is next reviewed."
            recording = "" if (k["approved"] and not review) else '<div class="media noclip" data-clips="%s"><span>%s</span></div>' % (esc(k["id"]), esc(wait))
        category = "ready" if ready else ("pending" if review else "other")
        has_clip = "1" if (clips or pictures) else "0"
        history = "".join('<details><summary>Review %d · %s · build %s</summary><p>%s</p>%s%s</details>' %
                          (old["number"], esc(old["status"]), esc(old["build"][:12]), esc(old["toTry"]),
                           '<p><b>Feedback</b> %s</p>' % esc(old["feedback"]) if old.get("feedback") else "",
                           artifact_links(k["id"], old["artifacts"], esc))
                          for old in reversed(k["history"]))
        title = esc(k["title"]) + (" · Review %d" % review["number"] if review else "")
        build = '<p class="s m">Build <code title="%s">%s</code></p>' % (esc(review["build"]), esc(review["build"][:12])) if review else ""
        reason = review.get("capture", {}).get("reason", "The AI still needs to prepare footage of this task from its tested build.") if review else "The AI needs to retest this task and prepare a clip tied to its review build."
        play = '<p class="s m" role="status"><b>No clip for this build yet.</b> %s You do not need to record or upload anything.</p>' % esc(reason) if not ready and not k["approved"] else ""
        if not review and mode == "relay-files.sh" and k["state"] == "owner":
            play += '<p class="s m">This task needs a fresh review tied to a tested build.</p>'
        actions = ('<div class="acts">%s<button data-a="changes" data-t="%s">Reject…</button></div>' % (
            "" if k["approved"] else '<button class="go" data-a="approve" data-t="%s" data-tied="%d">Approve</button>' % (esc(k["id"]), 1 if ready else 0), esc(k["id"]))) if actions_allowed else ""
        try_ = ('<div class="try"><div class="h">What to try</div>%s</div>' % _points(k["toTry"], esc)) if k["toTry"] else ""
        percent = k["completion"]
        said = ('<div class="try bad"><div class="h">What you said was wrong</div><p>%s</p></div>' % esc(k["reason"])) if (k["rejected"] and k["reason"]) else ""
        if k["approved"]:
            progress = '<div class="bar"><i style="width:100%"></i></div><div class="s m">100% · approved by you</div>'
        elif percent is None:
            progress = '<p class="s m">Progress not reported. Acceptance records need updating.</p>'
        else:
            checks = f" · {k['gatesDone']} of {k['gates']} checks ticked" if k.get("progressSource") == "gates" else " · recorded by the project"
            progress = f'<div class="bar"><i style="width:{percent:g}%"></i></div><div class="s m">{percent:g}% done{checks}</div>'
        rank = {"todo": 0 if ready else (1 if (clips or pictures) else 2), "rejected": 3, "approved": 4}[state_of]
        cards.append((rank,
            '<div class="card" id="c-%(id)s"%(attrs)s data-cat="%(cat)s" data-state="%(state)s" data-clip="%(hasclip)s">%(recording)s<div class="body"><div class="top"><div><span class="id">%(id)s</span> <span class="t">%(title)s</span></div>%(badge)s</div>'
            '%(build)s%(play)s%(said)s%(try_)s%(progress)s'
            '<details><summary>Checks and technical notes</summary><ul>%(gates)s</ul>%(summ)s%(commits)s%(attachments)s</details>'
            '%(actions)s%(history)s</div></div>'
            % {"cat": category, "state": state_of, "said": said, "hasclip": has_clip, "id": esc(k["id"]), "title": title, "badge": badge, "attrs": attributes, "build": build, "play": play,
               "progress": progress, "try_": try_, "summ": summ, "gates": gates,
               "commits": commits, "attachments": attachments, "recording": recording, "actions": actions, "history": history}))
    waiting = sum(bool(appapi.task_reader().review_clip(project, k["id"], review_state)) for k in its)
    pending_clips = sum(k["state"] != "done" and not k["approved"] and not appapi.task_reader().review_clip(project, k["id"], review_state) for k in its)
    idle = "".join("<li>%s</li>" % esc(x) for x in _idle(project))
    how = ("<b>Approve</b> marks the task approved at 100% (the <i>Human signed off</i> box in the board is still yours to tick). "
           "<b>Reject</b> needs your reason: the task opens again and the AIs fix it next. Your choice is written to <code>OWNER-REQUESTS.md</code> for the dispatcher.") if mode == "relay.sh" else \
          ("<b>Approve</b> ticks your own check, finishes the task and shows 100%. <b>Reject</b> needs your reason: it becomes a new check and the relay builds the fix next.")
    counts = {"todo": 0, "approved": len(history_rows), "rejected": 0, "clip": 0}
    for _rank, card in cards:
        for key in ("todo", "rejected"):
            if 'data-state="%s"' % key in card.split(">", 1)[0]: counts[key] += 1
        if 'data-clip="1"' in card.split(">", 1)[0]: counts["clip"] += 1
    return """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Review: %(name)s</title>
<link rel="stylesheet" href="/dialogs.css">
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2128;--mute:#667085;--line:#e3e6ea;--ok:#1a7f4b;--warn:#b26a00;--bad:#c0392b;--bar:#e6e9ee;--acc:#2f6fed}
@media (prefers-color-scheme:dark){:root{--bg:#0e1116;--card:#161b22;--ink:#e6edf3;--mute:#8b949e;--line:#2a313a;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--bar:#262d36;--acc:#5b8cff;color-scheme:dark}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,Segoe UI,sans-serif}
main{max-width:1180px;margin:0 auto;padding:18px 16px 60px}a{color:var(--acc)}h1{font-size:22px;margin:4px 0 2px}
.m{color:var(--mute)}.s{font-size:12.5px}.intro{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin:12px 0}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;align-items:start;margin:14px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden;margin:0;min-width:0}.card .body{padding:12px 16px 14px}
.media{background:#000}.media figure{margin:0}.media video{width:100%%;aspect-ratio:16/9;max-height:none;object-fit:contain}.media figcaption{padding:6px 12px;background:var(--card);border-top:1px solid var(--line)}.media figure>a{display:block;padding:0 12px 8px;background:var(--card);font-size:12.5px}
.media img{width:100%%;max-height:none}.media .more{margin:0;background:var(--card);padding:4px 12px}.media .more figure{margin:8px 0}
.media.noclip{display:flex;align-items:center;justify-content:center;background:var(--bar);color:var(--mute);text-align:center;padding:9px 16px;font-size:12.5px}
.pager{display:flex;gap:6px;flex-wrap:wrap;align-items:center;justify-content:center;margin:14px 0}.pager button{padding:5px 11px;min-width:34px}.pager button[aria-current=page]{background:var(--acc);border-color:var(--acc);color:#fff}.pager .m{margin:0 8px}
.hrow{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:9px 14px;margin:8px 0}.hrow .hh{display:flex;gap:8px;flex-wrap:wrap;align-items:baseline}.hrow .did{margin-top:3px}.hrow a{font-size:12.5px}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0 0}.filters b{font-weight:600;margin-left:4px;opacity:.8}.filters button{padding:5px 13px;border-radius:99px;font-size:13px}.filters button[aria-pressed=true]{background:var(--acc);border-color:var(--acc);color:#fff}
.more>summary{font-size:13px}.card .try{margin:8px 0}.card .acts{margin-top:10px}
@media(max-width:860px){.grid{grid-template-columns:1fr}}.top{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:baseline}
.id{font-weight:700}.t{font-weight:600}.b{font-size:12px;padding:2px 10px;border-radius:99px;border:1px solid}.b.warn{color:var(--warn);border-color:var(--warn)}.b.bad{color:var(--bad);border-color:var(--bad)}.try.bad{border-left-color:var(--bad)}.b.ok{color:var(--ok);border-color:var(--ok)}
.bar{height:7px;background:var(--bar);border-radius:4px;overflow:hidden;margin:8px 0 2px}.bar i{display:block;height:100%%;background:var(--ok)}
.try{border-left:4px solid var(--acc);background:var(--bar);border-radius:6px;padding:8px 12px;margin:10px 0}.try p{margin:2px 0}.pt{display:flex;gap:10px;margin:6px 0}.pt b{min-width:22px;height:22px;border-radius:50%%;background:var(--acc);color:#fff;font-size:12px;display:inline-flex;align-items:center;justify-content:center;flex:none;margin-top:2px}.h{font-size:12px;letter-spacing:.05em;text-transform:uppercase;color:var(--mute);font-weight:600}
ul{margin:4px 0 8px 18px;padding:0}li{margin:2px 0}details{margin:6px 0}summary{cursor:pointer;color:var(--mute)}code{font:12px ui-monospace,Consolas,monospace;background:var(--bar);padding:1px 5px;border-radius:4px}
.acts{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap}button{font:inherit;padding:7px 16px;border-radius:7px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer}.go{background:var(--ok);color:#fff;border-color:var(--ok)}
button:disabled{opacity:.55;cursor:default}button:focus-visible,input:focus-visible,summary:focus-visible,a:focus-visible{outline:2px solid var(--acc);outline-offset:3px}
.capture{border-top:1px solid var(--line);margin-top:14px;padding-top:10px}.capture h3{font-size:16px;margin:0}.capture p{margin:6px 0}.capture input{width:100%%;min-width:0;font:inherit;padding:7px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--ink)}.upload{display:block;margin-top:10px}figure{margin:14px 0}video{display:block;width:100%%;max-height:480px;background:#000}figure img{display:block;max-width:100%%;max-height:480px}figcaption{font-size:12px;color:var(--mute);overflow-wrap:anywhere}a[hidden],button[hidden]{display:none}
</style><main data-review-version="%(version)s" data-review-project="%(projectid)s" data-max-clip-bytes="%(maxbytes)d" data-max-clip-seconds="%(maxseconds)d">
<div class="s"><a href="/">&larr; Back to Agent Relay</a></div>
<h1>Review: %(name)s</h1>
<div class="m">%(n)d task%(s)s waiting for your check · %(pending)d awaiting AI clips</div>
<p class="s m">%(tasksource)s</p>
<div class="intro">Play the clip, then Approve or Reject. %(how)s</div>
<div class="filters" id="filters" role="group" aria-label="Show"><button type="button" data-f="todo" aria-pressed="true">Yet to review <b>%(c_todo)d</b></button><button type="button" data-f="rejected" aria-pressed="false">Rejected <b>%(c_rejected)d</b></button><button type="button" data-f="approved" aria-pressed="false">Approved · history <b>%(c_approved)d</b></button></div>
<div class="pager" data-pager></div>
<div class="grid" id="grid">%(cards)s</div><p class="m" id="nonehere" hidden>Nothing here.</p><div class="pager" data-pager></div>
<div id="history" hidden>%(history)s<p class="m" id="nohistory" hidden>No approvals recorded yet.</p><p><button type="button" id="histmore" hidden>Show all</button></p></div>%(empty)s
%(idle)s
</main><script src="/dialogs.js"></script><script>
async function post(p,b){const r=await fetch(p,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)});return r.json()}
document.querySelectorAll("[data-attach]").forEach(button=>button.onclick=async()=>{
  const task=button.dataset.attach,path=document.querySelector('[data-artifact-path="'+task+'"]').value.trim();
  if(!path)return;
  const {revision,build}=button.closest('.card').dataset;
  if(build&&!await RelayDialog.ask({heading:"Confirm the attachment’s build",detail:"Attach this file as evidence for build "+build.slice(0,12)+".",action:"Attach file"}))return;
  const result=await post('/api/artifacts/add',{task,path,revision,build});
  if(!result.ok){RelayDialog.show(result.error||'Could not attach file',true);return}location.reload();
});
document.querySelectorAll("button[data-a]").forEach(b=>b.onclick=async()=>{const t=b.dataset.t,a=b.dataset.a,{revision,build}=b.closest('.card').dataset;let r;
  if(a==="approve"){
    const tied=b.dataset.tied==="1";
    if(!await RelayDialog.ask({heading:"Approve "+t+"?",detail:tied?"This marks "+t+" approved at 100%%.":"No clip is tied to this build yet. Approve anyway? "+t+" is marked approved at 100%%.",action:tied?"Approve":"Approve anyway"}))return;
    r=await post("/api/task/approve",{task:t,revision,anyway:!tied})
  }else{
    const note=await RelayDialog.ask({heading:"Reject "+t,detail:"The task opens again and the AIs fix it next.",fieldLabel:"What is wrong?",action:"Reject and reopen"});
    if(!note)return;
    if(note.trim().length<3){RelayDialog.show("Say what is wrong so the AIs know what to fix.",true);return}
    r=await post("/api/task/changes",{task:t,note,revision})
  }
  if(!r.ok){RelayDialog.show(r.error||"Could not save the review decision",true);return}location.reload()});
/* filters, then pages of 6 cards (two columns of three) once more than 5 match */
const PAGE=6;let viewFilter='todo',viewPage=1,histAll=false;
function applyView(){
  const cards=[...document.querySelectorAll('#grid .card')],history=viewFilter==='approved';
  const hit=history?[]:cards.filter(c=>c.dataset.state===viewFilter);
  const paged=hit.length>5,pages=paged?Math.ceil(hit.length/PAGE):1;viewPage=Math.min(Math.max(1,viewPage),pages);
  const from=paged?(viewPage-1)*PAGE:0,shown=new Set(hit.slice(from,paged?from+PAGE:hit.length));
  cards.forEach(c=>{c.hidden=!shown.has(c);if(shown.has(c))c.querySelectorAll('video[data-src]').forEach(v=>{v.src=v.dataset.src;v.preload='metadata';v.removeAttribute('data-src')})});
  document.querySelectorAll('#filters button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.f===viewFilter)));
  document.getElementById('grid').hidden=history;document.getElementById('nonehere').hidden=history||hit.length>0;
  const rows=[...document.querySelectorAll('#history .hrow')];document.getElementById('history').hidden=!history;
  rows.forEach((r,i)=>{r.hidden=!(histAll||i<20)});document.getElementById('nohistory').hidden=rows.length>0;
  const more=document.getElementById('histmore');more.hidden=histAll||rows.length<=20;more.textContent='Show all '+rows.length;more.onclick=()=>{histAll=true;applyView()};
  document.querySelectorAll('[data-pager]').forEach(box=>{box.replaceChildren();if(!paged)return;
    const add=(label,page,extra)=>{const b=document.createElement('button');b.type='button';b.textContent=label;if(extra==='cur')b.setAttribute('aria-current','page');if(extra==='off')b.disabled=true;else b.onclick=()=>{viewPage=page;applyView();box.scrollIntoView({block:'nearest'})};box.append(b)};
    add('‹ Prev',viewPage-1,viewPage===1?'off':'');
    for(let p=1;p<=pages;p++)if(p===1||p===pages||Math.abs(p-viewPage)<=1)add(String(p),p,p===viewPage?'cur':'');else if(Math.abs(p-viewPage)===2){const s=document.createElement('span');s.className='m';s.textContent='…';box.append(s)}
    add('Next ›',viewPage+1,viewPage===pages?'off':'');
    const n=document.createElement('span');n.className='m s';n.textContent='Showing '+(from+1)+'–'+Math.min(hit.length,from+PAGE)+' of '+hit.length;box.append(n)});
  try{sessionStorage.setItem('review-view',JSON.stringify({f:viewFilter,p:viewPage}))}catch{}
}
document.querySelectorAll('#filters button').forEach(b=>b.onclick=()=>{viewFilter=b.dataset.f;viewPage=1;applyView()});
try{const v=JSON.parse(sessionStorage.getItem('review-view')||'null');if(v){viewFilter=v.f||'all';viewPage=v.p||1}}catch{}
{const id=decodeURIComponent(location.hash.slice(1)),card=document.getElementById(id);   /* a link to one task opens the view and page it is on */
  if(card){viewFilter=card.dataset.state||'todo';const same=[...document.querySelectorAll('#grid .card')].filter(c=>c.dataset.state===viewFilter);viewPage=Math.floor(same.indexOf(card)/PAGE)+1}
  else if(document.getElementById(id.replace(/^c-/,'h-'))){viewFilter='approved';histAll=true}}
applyView();if(location.hash)(document.getElementById(decodeURIComponent(location.hash.slice(1)))||document.getElementById(decodeURIComponent(location.hash.slice(1)).replace(/^c-/,'h-')))?.scrollIntoView();
const reviewRoot=document.querySelector('main'),savedKey='review-view-'+reviewRoot.dataset.reviewProject;
try{const saved=JSON.parse(sessionStorage.getItem(savedKey)||'null');if(saved){saved.open.forEach(id=>{const d=document.querySelectorAll('details')[id];if(d)d.open=true});requestAnimationFrame(()=>scrollTo(0,saved.top));sessionStorage.removeItem(savedKey)}}catch{}
let checkingReviews=false;
setInterval(async()=>{
  if(checkingReviews||document.hidden||document.querySelector('dialog[open]')||[...document.querySelectorAll('video')].some(v=>!v.ended&&(!v.paused||v.currentTime>0)))return;
  checkingReviews=true;
  try{const response=await fetch('/api/reviews/status');if(!response.ok)return;const state=await response.json();
    if(state.version!==reviewRoot.dataset.reviewVersion){sessionStorage.setItem(savedKey,JSON.stringify({top:scrollY,open:[...document.querySelectorAll('details')].flatMap((d,i)=>d.open?[i]:[])}));location.reload()}
  }catch{}finally{checkingReviews=false}
},3000);
</script><script src="/review.js" defer></script>""" % {"name": esc(name), "version": revision, "n": waiting, "pending": pending_clips, "s": "" if waiting == 1 else "s", "how": how, "history": "".join(row for _, row in sorted(history_rows, key=lambda item: item[0], reverse=True)), "c_todo": counts["todo"], "c_approved": counts["approved"], "c_rejected": counts["rejected"], "c_clip": counts["clip"], "cards": "".join(card for _, card in sorted(cards, key=lambda item: item[0])), "projectid": hashlib.sha256(str(pathlib.Path(project).resolve()).encode()).hexdigest(), "maxbytes": reviewmedia.MAX_CLIP_BYTES, "maxseconds": reviewmedia.MAX_CAPTURE_SECONDS, "tasksource": "Custom project workflow with local task snapshots. External board access depends on its configured integration." if mode == "relay.sh" else "Tasks and reviews are stored in this project. No Notion account is needed.",
                "empty": '<div class="intro">Nothing is waiting for you right now.</div>' if not its else "",
                "idle": ('<div class="intro"><div class="h">Checks the relay ran while it waited</div><ul>%s</ul></div>' % idle) if idle else ""}
