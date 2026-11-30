import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "dashboard" / "council.js").read_text(encoding="utf-8")
PURE = re.search(r"/\* HIST-PURE-BEGIN \*/(.*?)/\* HIST-PURE-END \*/", JS, re.S).group(1)


def run_node(body):
    out = subprocess.run(["node", "-e", PURE + "\n" + body], capture_output=True, text=True)
    return out.stdout.strip(), out.stderr


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PlanHistoryLogic(unittest.TestCase):
    def test_decisions_table_is_read_with_and_without_a_who_column(self):
        out, err = run_node(r'''
const t="# Round 2 decisions\n\n| # | Who | Point | Decision | Reason |\n|---|---|---|---|---|\n| 1 | codex | Keep the chips | ACCEPTED | Safer. |\n| 2 | copilot | Add U39 | REJECTED | Already there | really |\n| 3 | opencode | Rename it | DEFERRED | Owner question |\n";
const r=parseDecisions(t);
if(r.length!==3)throw new Error("rows "+r.length);
if(r[0].who!=="codex"||r[0].decision!=="ACCEPTED"||r[0].reason!=="Safer.")throw new Error("row 1 "+JSON.stringify(r[0]));
if(r[1].reason!=="Already there | really")throw new Error("pipes in the reason are kept");
const k=r.map(x=>decisionKind(x.decision)).join();if(k!=="accepted,rejected,deferred")throw new Error(k);
const old=parseDecisions("| 1 | A point | ACCEPTED | why |\n");if(old.length!==1||old[0].who!==""||old[0].point!=="A point")throw new Error("four columns "+JSON.stringify(old));
if(parseDecisions("no table here").length!==0)throw new Error("text without a table");
console.log("ok")''')
        self.assertEqual(out, "ok", err)

    def test_the_diff_marks_added_and_removed_lines_and_hides_long_unchanged_stretches(self):
        out, err = run_node(r'''
const a=["h","one","two","three","four","five","six","seven","eight","end"].join("\n");
const b=["h","one","TWO","three","four","five","six","seven","eight","end","new last"].join("\n");
const ops=lineDiff(a,b);
const add=ops.filter(o=>o[0]==="+").map(o=>o[1]),del=ops.filter(o=>o[0]==="-").map(o=>o[1]);
if(add.join()!=="TWO,new last"||del.join()!=="two")throw new Error(JSON.stringify([add,del]));
if(ops.filter(o=>o[0]===" ").length!==9)throw new Error("unchanged lines kept");
const v=diffView(ops,1);
if(!v.some(x=>x.gap>=3))throw new Error("a long unchanged stretch becomes a gap");
if(v.filter(x=>x.t).length>=ops.length)throw new Error("nothing was hidden");
const same=lineDiff("x\ny","x\ny");if(same.some(o=>o[0]!==" "))throw new Error("identical texts");
if(lineDiff(Array.from({length:3000},(_, i)=>"a"+i).join("\n"),Array.from({length:3000},(_, i)=>"b"+i).join("\n"))!==null)throw new Error("too different gives null");
console.log("ok")''')
        self.assertEqual(out, "ok", err)


class PlanHistoryPage(unittest.TestCase):
    def test_the_plan_tab_draws_the_history_and_has_its_styles(self):
        page = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="pl-history"', JS)
        self.assertIn("loadHistory().then(drawHistory)", JS)
        self.assertIn("await loadHistory();drawHistory();", JS)
        for css in (".histround", ".diff{", ".dl.add", ".dl.del"):
            self.assertIn(css, page)
        self.assertIn('<span class="sr">added: </span>', JS)      # the colour is never the only sign of an added or removed line


if __name__ == "__main__":
    unittest.main()
