"""The Live view on the Overview page: who is doing what, drawn only from what the relay reported."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
NODE = shutil.which("node")


def function_source():
    start = PAGE.index("function renderLive(s){")
    return PAGE[start:PAGE.index("/* Curved wires", start)]


class Markup(unittest.TestCase):
    def test_the_card_sits_on_the_overview_above_the_technical_details(self):
        self.assertIn('id="liveview"', PAGE)
        self.assertLess(PAGE.index('id="liveview"'), PAGE.index('<details class="technical-details"'))
        self.assertGreater(PAGE.index('id="liveview"'), PAGE.index('id="tab-overview"'))

    def test_it_is_redrawn_on_every_state_refresh(self):
        self.assertIn("  renderLive(s);\n", PAGE)
        self.assertLess(PAGE.index("  renderLive(s);\n"), PAGE.index('setLiveHTML("#done"'))

    def test_motion_stops_for_people_who_asked_for_less_of_it(self):
        self.assertIn(".lv-node.on,.lv-node.on:after,.lv-node.on .lv-av,.lv-pill.on,.lv-live,.lv-bar.over i,.lv-wires path.flow{animation:none}", PAGE)
        self.assertIn("matchMedia(\"(prefers-reduced-motion:reduce)\")", PAGE)       # and no travelling dots are drawn at all

    def test_wires_are_curved_have_heads_and_only_flow_into_a_working_box(self):
        for piece in ('class="lv-wires"', "C${x1.toFixed(1)}", "<polygon points=", "@keyframes lvflow", "<animateMotion", 'b.dataset.on==="1"'):
            self.assertIn(piece, PAGE, piece)
        self.assertIn("if(on&&!calm)", PAGE)

    def test_the_card_can_be_hidden_and_remembers_it(self):
        for piece in ('id="lv-toggle"', 'aria-controls="lv-body"', 'localStorage.setItem("lv-hidden"', 'localStorage.getItem("lv-hidden")==="1"', 'b.setAttribute("aria-expanded",String(!hide))'):
            self.assertIn(piece, PAGE, piece)
        self.assertIn('if(body&&body.hidden)return;', PAGE)                 # no wires are measured while it is hidden
        self.assertIn('id="lv-sum"', PAGE)                                  # the one-line summary stays visible when hidden


@unittest.skipUnless(NODE, "needs node")
class Drawing(unittest.TestCase):
    def draw(self, state, now=1000.0):
        script = """
const esc=t=>String(t==null?"":t).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
const fmt=s=>{s=Math.round(Math.abs(s));const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;return(h?h+":"+String(m).padStart(2,"0"):String(m))+":"+String(x).padStart(2,"0")};
const out={};const window={};function lvWires(){}
const nodes={"#lv-flow":{},"#lv-log":{},"#lv-sum":{},"#lv-live":{hidden:true}};
const $=sel=>nodes[sel];
const setLiveHTML=(t,h)=>{(typeof t==="string"?nodes[t]:t).html=h};
let off=0;Date.now=()=>@NOW@*1000;
@FN@
renderLive(@STATE@);
console.log(JSON.stringify({flow:nodes["#lv-flow"].html,log:nodes["#lv-log"].html,sum:nodes["#lv-sum"].textContent,live:nodes["#lv-live"].hidden}));
""".replace("@NOW@", str(now)).replace("@FN@", function_source()).replace("@STATE@", json.dumps(state))
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "t.js"
            file.write_text(script, encoding="utf-8")
            done = subprocess.run([NODE, str(file)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def provider(self, pid, running=False, state="idle", start=0):
        return {"id": pid, "name": pid.title(), "color": "#123456", "model": "m-" + pid,
                "live": {"running": running, "state": state, "start": start, "actions": ["editing file.gd"] if running else []}}

    def base(self, **over):
        state = {"now": 1000, "providers": [self.provider("claude"), self.provider("codex", True, "Thinking", 940)],
                 "phase": {"kind": "BUILD", "lanes": [{"task": "T9", "provider": "codex", "elapsed": 60, "done": False}]},
                 "lanes": [], "runtime": {"calls": [], "events": []}}
        state.update(over)
        return state

    def test_a_running_lane_shows_who_what_and_how_long(self):
        out = self.draw(self.base())["flow"]
        self.assertIn("Codex", out)
        self.assertIn("T9", out)
        self.assertIn("Thinking", out)
        self.assertIn("1:00", out)
        self.assertIn("editing file.gd", out)
        self.assertIn('class="lv-node on"', out)

    def test_each_box_says_whether_it_is_working_or_done_so_the_wires_can_follow(self):
        state = self.base(phase={"kind": "BUILD", "lanes": [{"task": "T8", "provider": "claude", "elapsed": 50, "done": True},
                                                            {"task": "T9", "provider": "codex", "elapsed": 60, "done": False}]},
                          runtime={"calls": [{"role": "reviewer", "provider": "claude", "outcome": "success", "endedAt": 900, "startedAt": 800}], "events": []})
        out = self.draw(state)["flow"]
        self.assertEqual(out.count('data-on="1"'), 1)               # only the lane that is really working
        self.assertEqual(out.count('data-done="1"'), 2)             # the finished lane and the reviewer that finished
        self.assertEqual(out.count('class="lv-row"'), 4)            # the whole flow is always shown: dispatcher (idle, no call reported), builders, tests, reviewer

    def test_the_advisor_box_never_gets_a_wire(self):
        calls = [{"role": "dispatcher", "provider": "claude", "outcome": "success", "endedAt": 400, "startedAt": 300},
                 {"role": "advisor", "provider": "claude", "outcome": "success", "endedAt": 450, "startedAt": 420}]
        out = self.draw(self.base(runtime={"calls": calls, "events": []}))["flow"]
        self.assertEqual(len(re.findall(r'data-nowire="1"', out)), 1)

    def test_the_pill_says_what_is_true_for_each_box(self):
        calls = [{"role": "dispatcher", "provider": "claude", "outcome": "success", "endedAt": 400, "startedAt": 300}]
        done = self.base(phase={"kind": "BUILD", "lanes": [{"task": "T9", "provider": "claude", "elapsed": 90, "done": True}]}, runtime={"calls": calls, "events": []})
        out = self.draw(done)["flow"]
        self.assertIn(">LAST OK ✓<", out)       # a call that finished earlier is not "done now"
        self.assertIn(">DONE ✓<", out)          # a lane that finished this round is
        self.assertIn(">WORKING<", self.draw(self.base())["flow"])
        self.assertIn(">IDLE<", self.draw(self.base(phase={"kind": "BUILD", "lanes": [{"task": "T9", "provider": "claude", "elapsed": None, "done": False}]}))["flow"])

    def test_the_progress_bar_uses_the_usual_time_and_only_when_there_is_history(self):
        def lane(**extra):
            return self.base(phase={"kind": "BUILD", "lanes": [dict({"task": "T9", "provider": "codex", "elapsed": 60, "done": False}, **extra)]})
        inside = self.draw(lane(expected=120))["flow"]
        self.assertIn("usually about 2:00", inside)
        self.assertIn("width:50%", inside)
        over = self.draw(lane(expected=30))["flow"]
        self.assertIn("longer than usual", over)
        self.assertIn('class="lv-bar over"', over)
        self.assertNotIn("lv-bar", self.draw(lane())["flow"])     # no history yet: no bar, nothing guessed

    def test_the_live_badge_shows_only_while_something_is_working(self):
        self.assertFalse(self.draw(self.base())["live"])
        idle = self.base(phase={"kind": "BUILD", "lanes": [{"task": "T9", "provider": "claude", "elapsed": None, "done": False}]})
        self.assertTrue(self.draw(idle)["live"])

    def test_every_animation_follows_one_shared_clock_so_a_redraw_does_not_restart_it(self):
        self.assertIn("--ph:${ph}", PAGE)
        self.assertIn("animation-delay:var(--ph,0s)", PAGE)
        self.assertIn('dur="1.2s" begin="${(-(phase+t)).toFixed(2)}s"', PAGE)

    def test_the_summary_counts_only_what_was_reported(self):
        self.assertEqual(self.draw(self.base())["sum"], "1 working")
        done = self.base(phase={"kind": "BUILD", "lanes": [{"task": "T9", "provider": "codex", "elapsed": 90, "done": True}]})
        self.assertEqual(self.draw(done)["sum"], "all idle · 1 done")
        self.assertEqual(self.draw({"now": 1000, "providers": [], "phase": {}, "runtime": {"calls": [], "events": []}})["sum"], "all idle")

    def test_a_finished_lane_is_marked_done_and_does_not_pulse(self):
        state = self.base(phase={"kind": "BUILD", "lanes": [{"task": "T9", "provider": "codex", "elapsed": 90, "done": True}]})
        out = self.draw(state)["flow"]
        self.assertIn("done in 1:30", out)
        self.assertNotIn('class="lv-node on"', out)

    def test_dispatcher_and_reviewer_come_from_their_last_calls_and_nothing_is_invented(self):
        calls = [{"role": "dispatcher", "provider": "claude", "outcome": "success", "endedAt": 400, "startedAt": 300},
                 {"role": "reviewer", "provider": "claude", "outcome": "success", "endedAt": 700, "startedAt": 600, "task": "T9", "reportedModel": "claude-sonnet-5-5"}]
        out = self.draw(self.base(runtime={"calls": calls, "events": []}))["flow"]
        self.assertIn("Dispatcher", out)
        self.assertIn("Reviewer", out)
        self.assertIn("claude-sonnet-5-5", out)
        self.assertIn("last call success", out)
        self.assertNotIn("Advisor", out)                       # no advisor call was reported, so no advisor box

    def test_an_unfinished_call_shows_working_only_while_the_provider_is_really_running(self):
        calls = [{"role": "builder", "provider": "codex", "startedAt": 940, "task": "T9"}]
        running = self.draw(self.base(phase={"kind": "TEST"}, runtime={"calls": calls, "events": []}))["flow"]
        self.assertIn('class="lv-node on"', running)
        stale = self.base(phase={"kind": "TEST"}, runtime={"calls": calls, "events": []})
        stale["providers"][1]["live"]["running"] = False
        self.assertNotIn('class="lv-node on"', self.draw(stale)["flow"])

    def test_the_log_lists_the_newest_events_first_and_escapes_text(self):
        events = [{"at": 10 + i, "kind": "blocked" if i == 2 else "activity", "task": "T1", "message": "step %d <b>" % i} for i in range(20)]
        log = self.draw(self.base(runtime={"calls": [], "events": events}))["log"]
        self.assertEqual(log.count("<div"), 12)
        self.assertLess(log.index("step 19"), log.index("step 18"))
        self.assertNotIn("<b>", log)
        self.assertIn("&lt;b&gt;", log)

    def test_with_nothing_reported_every_part_of_the_flow_is_still_shown_as_idle(self):
        out = self.draw({"now": 1000, "providers": [], "phase": {}, "runtime": {"calls": [], "events": []}})
        for text in ("Chooses the next task", "Waiting for a task", "runs after a builder finishes", "Reads the finished work"):
            self.assertIn(text, out["flow"])
        self.assertNotIn(">WORKING<", out["flow"])
        self.assertIn("No activity recorded yet", out["log"])

    def test_the_tests_box_lights_while_the_relay_runs_the_suite_and_a_plan_and_the_relay_show_on_top(self):
        state = {"now": 1000, "alive": True, "providers": [], "runtime": {"calls": [], "events": []},
                 "phase": {"kind": "SUITE", "label": "Full test suite", "since": 940, "checks": {"done": 12, "total": 40, "label": "T88 guard"}},
                 "activity": [{"kind": "relay", "title": "Relay", "what": "Full test suite", "since": 940, "on": True, "outcome": "", "detail": ""},
                              {"kind": "plan", "title": "Plan", "what": "Planning with the AIs", "since": 950, "on": True, "outcome": "", "detail": "round 1"}]}
        out = self.draw(state)["flow"]
        self.assertIn("T88 guard (12 of 40)", out)
        self.assertIn("Planning with the AIs", out)
        self.assertEqual(out.count('data-on="1"'), 3)               # the relay, the plan and the tests
        self.assertEqual(out.count('class="lv-row"'), 5)            # relay and plan, dispatcher, builders, tests, reviewer

    def test_a_test_run_from_the_tests_tab_lights_the_same_tests_box(self):
        state = {"now": 1000, "alive": False, "providers": [], "runtime": {"calls": [], "events": []}, "phase": {},
                 "activity": [{"kind": "tests", "title": "Tests", "what": "All tests", "since": 970, "on": True, "outcome": "", "detail": "checking part 2"}]}
        out = self.draw(state)["flow"]
        self.assertIn("checking part 2", out)
        self.assertEqual(out.count('data-on="1"'), 1)

    def test_a_malformed_state_does_not_throw(self):
        self.draw({"now": 1000})


if __name__ == "__main__":
    unittest.main()
