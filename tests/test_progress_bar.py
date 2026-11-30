import re
import shutil
import subprocess
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parents[1] / "dashboard" / "index.html").read_text(encoding="utf-8")


class ProgressBar(unittest.TestCase):
    def test_the_now_card_uses_the_waiting_rules(self):
        self.assertIn("@keyframes pstripe", PAGE)
        self.assertRegex(PAGE, r"@keyframes pstripe\{from\{background-position:0 0\}to\{background-position:-\d+px 0\}\}")      # stripes run backwards
        self.assertIn("prefers-reduced-motion", PAGE)
        self.assertIn('class="spin"', PAGE)
        self.assertIn("progress(el,frac,", PAGE)
        self.assertNotIn("Math.min(frac*100,94)", PAGE)      # the old bar stopped at 94%

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_fill_never_stalls_and_never_reaches_the_end(self):
        src = re.search(r"function creep\(frac\)\{.*?\}", PAGE).group(0)
        js = src + ";let last=-1;for(let f=0;f<=5;f+=0.01){const v=creep(f);if(v<last||v>=99)throw new Error('bad at '+f+': '+v);if(f>0.8&&v<=last)throw new Error('stalled at '+f);last=v}console.log('ok')"
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "ok", out.stderr)


if __name__ == "__main__":
    unittest.main()
