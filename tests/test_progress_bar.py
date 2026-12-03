import re
import shutil
import subprocess
import unittest
from pathlib import Path


PAGE = (Path(__file__).resolve().parents[1] / "dashboard" / "index.html").read_text(encoding="utf-8")
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed")
class ProgressBar(unittest.TestCase):
    def check_javascript(self, checks):
        start = PAGE.index("function phaseProgress(")
        end = PAGE.index("const bar=", start)
        fmt = re.search(r"const fmt=.*?;\n", PAGE, re.S).group(0)
        result = subprocess.run([NODE, "-e", fmt + PAGE[start:end] + checks], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_serial_and_unmeasured_parallel_progress_are_indeterminate(self):
        self.check_javascript("""
const assert=require("node:assert/strict");
for(const html of [phaseProgress("SUITE", []),phaseProgress("BUILD", [{done:false}]),phaseProgress("BUILD", [{},{}])]){
  assert.match(html,/role="progressbar"/);
  assert.doesNotMatch(html,/aria-valuenow|width:/);
}
""")

    def test_parallel_build_count_moves_only_when_a_lane_finishes(self):
        self.check_javascript("""
const assert=require("node:assert/strict");
const lanes=[{done:true,elapsed:20},{done:false,elapsed:130}];
const progress=phaseProgress("BUILD",lanes);
assert.match(progress,/aria-valuenow="1"/);
assert.match(progress,/aria-valuetext="1 of 2 builds finished"/);
lanes[1].elapsed=800;
assert.equal(phaseProgress("BUILD",lanes),progress);
lanes[1].done=true;
assert.match(phaseProgress("BUILD",lanes),/aria-valuenow="2"/);
""")

    def test_estimate_reports_when_usual_time_is_exceeded(self):
        self.check_javascript("""
const assert=require("node:assert/strict");
assert.equal(phaseEstimate({},10),"");
assert.equal(phaseEstimate({estimate:60},30),"Estimated time left: 0:30");
assert.match(phaseEstimate({estimate:60},60),/Taking longer than usual/);
assert.match(phaseEstimate({estimate:60},110),/Taking longer than usual/);
""")


if __name__ == "__main__":
    unittest.main()
