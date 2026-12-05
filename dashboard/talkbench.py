"""Measures Talk on this computer, per AI (#78): the time from sending what the owner said to the first words of the reply and to the end of it, for a first turn (a new process and the whole
conversation) and for the turns after it (the same session continued, only the new words sent).

    python talkbench.py [--ai claude,codex,opencode,copilot] [--turns 3] [--json]

It runs real turns with real AIs, so every turn counts against that AI's usage; the questions are one line long. The conversations are kept in a temporary folder, not in the app's data.
"""
import argparse
import json
import pathlib
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import appapi  # noqa: E402
import council  # noqa: E402

QUESTIONS = ["I want a small game where you pass a ball to teammates. What should we decide first?",
             "Make it for two players on one keyboard. What changes?",
             "Keep it very simple. What is the first thing to build?",
             "Thanks. Say it back in one sentence."]


def one_turn(project, conv_id, text, ai, settings):
    t0 = time.time()
    start = council.talk_start(project, conv_id, text, settings, ai)
    if not start.get("ok"):
        return {"ok": False, "error": start.get("error")}
    job = council.TALK_JOBS[start["job"]]
    while not job["done"]:
        time.sleep(0.02)
    return {"ok": job["ok"], "id": start["id"], "resumed": bool(job.get("resumed")), "firstS": round((job.get("firstAt") or job["endedAt"]) - t0, 2),
            "endS": round(job["endedAt"] - t0, 2), "chars": len(job["text"]), "error": job["error"], "reply": job["text"]}


def bench(ai, turns, root):
    project = pathlib.Path(root) / ("project-" + ai)
    project.mkdir(parents=True, exist_ok=True)
    (project / "README.md").write_text("# Test project\nA small game.\n", encoding="utf-8")
    settings = {"roles": {"dispatcher": {"provider": ai}}}
    rows, conv = [], ""
    for n in range(turns):
        row = one_turn(project, conv, QUESTIONS[n % len(QUESTIONS)], ai, settings)
        row["turn"] = n + 1
        conv = row.get("id", conv)
        rows.append(row)
        if not row["ok"]:
            break
    return rows


def summary(rows):
    first = [r for r in rows if r["ok"] and not r["resumed"]]
    later = [r for r in rows if r["ok"] and r["resumed"]]
    med = lambda xs: round(statistics.median(xs), 2) if xs else None  # noqa: E731
    return {"fresh": {"turns": len(first), "firstWordS": med([r["firstS"] for r in first]), "endS": med([r["endS"] for r in first])},
            "resumed": {"turns": len(later), "firstWordS": med([r["firstS"] for r in later]), "endS": med([r["endS"] for r in later])}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ai", default="")
    ap.add_argument("--turns", type=int, default=3)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-resume", action="store_true", help="forget the session after every turn, so each turn starts a new process with the whole conversation (how Talk worked before sessions were continued)")
    args = ap.parse_args()
    if args.no_resume:
        keep = council._talk_finish
        council._talk_finish = lambda relay, conv, text, reply, primary, session="": keep(relay, conv, text, reply, primary, "")
    ready = [a for a, _ in council.usable_ais(None)]            # asked first, with the app's real settings; the conversations below go to a temporary folder
    with tempfile.TemporaryDirectory() as tmp:
        appapi.APPDATA = pathlib.Path(tmp) / "appdata"
        wanted = [a for a in args.ai.split(",") if a] or ready
        out = {}
        for ai in wanted:
            if ai not in ready:
                out[ai] = {"error": "not installed or not signed in"}
                continue
            rows = bench(ai, args.turns, tmp)
            out[ai] = {"turns": [{k: v for k, v in r.items() if k != "reply"} for r in rows], **summary(rows)}
    if args.json:
        print(json.dumps(out, indent=1))
        return
    for ai, r in out.items():
        if "error" in r:
            print("%-9s %s" % (ai, r["error"]))
            continue
        f, s = r["fresh"], r["resumed"]
        print("%-9s first turn: first words %ss, whole reply %ss | continued turns (%d): first words %ss, whole reply %ss" % (ai, f["firstWordS"], f["endS"], s["turns"], s["firstWordS"], s["endS"]))
        for t in r["turns"]:
            print("            turn %d %s first %ss end %ss %s" % (t["turn"], "continued" if t["resumed"] else "new      ", t["firstS"], t["endS"], ("ERROR: " + str(t["error"])[:100]) if not t["ok"] else ""))


if __name__ == "__main__":
    main()
