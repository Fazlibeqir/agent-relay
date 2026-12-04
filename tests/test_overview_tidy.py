"""The Overview keeps status, settings and details apart: one status card, run settings in a closed line, technical details closed."""
import pathlib
import re
import unittest

PAGE = (pathlib.Path(__file__).resolve().parents[1] / "dashboard" / "index.html").read_text(encoding="utf-8")


class Overview(unittest.TestCase):
    def test_work_mode_and_the_stuck_run_setting_sit_in_one_closed_run_settings_line(self):
        block = PAGE[PAGE.index('<details class="runset"'):PAGE.index("</details>", PAGE.index('<details class="runset"'))]
        self.assertNotIn(" open", block.split(">", 1)[0])
        for piece in ('id="modebox"', 'id="mode-serial"', 'id="mode-parallel"', 'id="unstickbox"', 'id="unstickmin"', 'id="runsetsum"'):
            self.assertIn(piece, block, piece)

    def test_technical_details_start_closed_and_stay_below_the_live_view(self):
        tag = re.search(r'<details class="technical-details"[^>]*>', PAGE).group(0)
        self.assertNotIn("open", tag)
        self.assertLess(PAGE.index('id="liveview"'), PAGE.index('<details class="technical-details"'))

    def test_the_round_estimate_and_the_checks_share_one_line_and_an_empty_next_row_is_hidden(self):
        self.assertIn('class="mute small nowmeta"', PAGE)
        self.assertNotIn("Checks started:", PAGE)
        self.assertIn('$("#next").hidden=', PAGE)

    def test_the_mode_buttons_still_work_without_their_old_place(self):
        self.assertIn('document.querySelectorAll("#modebox .chip")', PAGE)
        self.assertIn("async function setMode(mode)", PAGE)


if __name__ == "__main__":
    unittest.main()
