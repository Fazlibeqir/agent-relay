"""Problem reports: cleaned of personal details, the same mistake is one report, a GitHub page is only ever opened by a button; and the inbox groups issues."""
import json
import pathlib
import sys
import tempfile
import unittest
import urllib.parse
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import crashreport as cr  # noqa: E402
import inbox  # noqa: E402

TRACE = ('Traceback (most recent call last):\n  File "C:\\Users\\Jane Doe\\AppData\\Local\\Temp\\_MEI123\\dashboard\\server.py", line 1496, in do_GET\n'
         '    raise KeyError(\'My Secret Project\')\nKeyError: \'My Secret Project\'\n')


class Reports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(appapi, "APPDATA", pathlib.Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def test_folders_names_emails_and_secrets_are_taken_out_but_the_file_name_stays(self):
        text = cr.clean('File "C:\\Users\\Jane Doe\\Games\\Cool\\main.py" at /home/jane/work/app.py by jane@example.com token ghp_' + "a" * 30 + " hash " + "f" * 40)
        for secret in ("Jane", "jane@", "ghp_", "Games", "/home/jane", "f" * 40):
            self.assertNotIn(secret, text)
        self.assertIn("main.py", text)
        self.assertIn("app.py", text)
        self.assertIn("<email>", text)

    def test_the_home_folder_of_this_computer_is_replaced(self):
        home = str(pathlib.Path.home())
        self.assertNotIn(home, cr.clean("opened " + home + "/file.txt"))

    def test_the_same_mistake_is_one_report_whatever_the_numbers_paths_and_names(self):
        a = cr.fingerprint("server", TRACE)
        b = cr.fingerprint("server", TRACE.replace("1496", "88").replace("Jane Doe", "Tom").replace("My Secret Project", "Other"))
        self.assertEqual(a, b)
        self.assertNotEqual(a, cr.fingerprint("server", TRACE.replace("KeyError", "ValueError")))
        self.assertNotEqual(a, cr.fingerprint("crash", TRACE))

    def test_recording_twice_counts_and_what_is_stored_has_no_personal_details(self):
        first = cr.record("server", TRACE)
        again = cr.record("server", TRACE)
        self.assertEqual((first["id"], again["id"], again["count"]), (first["id"], first["id"], 2))
        stored = json.dumps(cr.listing())
        self.assertNotIn("Jane", stored)
        self.assertEqual(len(cr.listing()), 1)

    def test_an_unknown_kind_and_a_broken_folder_never_raise(self):
        self.assertEqual(cr.record("whatever", "boom")["kind"], "crash")
        (appapi.APPDATA / "reports" / "zzzzzzzzzz.json").write_text("{broken")
        self.assertEqual(len(cr.listing()), 1)

    def test_only_a_real_report_id_can_be_read_or_removed(self):
        report = cr.record("crash", "Boom")
        self.assertIsNone(cr.get("../../config"))
        self.assertFalse(cr.remove("../x"))
        self.assertTrue(cr.remove(report["id"]))
        self.assertEqual(cr.listing(), [])

    def test_the_github_link_is_a_new_issue_with_the_label_the_fingerprint_and_a_short_enough_address(self):
        report = cr.record("crash", "Traceback\n" + "KeyError: x\n" * 2000)
        url = cr.issue_url(report)
        parts = urllib.parse.urlparse(url)
        self.assertEqual((parts.scheme, parts.netloc), ("https", "github.com"))
        self.assertTrue(parts.path.endswith("/issues/new"))
        query = urllib.parse.parse_qs(parts.query)
        self.assertEqual(query["labels"], ["from-app"])
        self.assertIn("fingerprint: " + report["id"], query["body"][0])
        self.assertLess(len(url), 7500)

    def test_old_reports_beyond_the_limit_are_dropped(self):
        with patch.object(cr, "MAX_REPORTS", 3):
            for i in range(6):
                cr.record("crash", "Traceback\nError%s: distinct" % ("x" * i))
        self.assertLessEqual(len(cr.listing()), 3)


def issue(number, fp, times=1, at="2026-12-01T10:00:00Z", title="[from app] A page of the app failed: KeyError"):
    return {"number": number, "title": title, "url": "https://github.com/o/r/issues/%d" % number, "createdAt": at,
            "body": "Agent Relay problem report\n\nTimes seen: %d\nfingerprint: %s\n\nError:\nKeyError" % (times, fp)}


class Inbox(unittest.TestCase):
    def test_issues_with_the_same_fingerprint_are_one_item_with_the_people_and_times_counted(self):
        items = inbox.group([issue(1, "a" * 10, 2), issue(2, "a" * 10, 3, at="2026-12-03T10:00:00Z"), issue(3, "b" * 10, at="2026-12-02T10:00:00Z"), issue(4, "", 1)])
        by = {x["key"]: x for x in items}
        self.assertEqual((by["a" * 10]["people"], by["a" * 10]["times"]), (2, 5))
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["key"], "a" * 10)                 # the one with the newest report first
        self.assertTrue(by["a" * 10]["title"].startswith("A page of the app failed"))

    def test_the_goal_to_plan_names_the_issue_and_asks_for_the_cause_the_fix_and_a_test(self):
        item = inbox.group([issue(7, "c" * 10)])[0]
        goal = inbox.plan_goal(item, "o/r")
        self.assertIn("#7", goal)
        self.assertIn("test", goal)
        self.assertIn("fingerprint: " + "c" * 10, goal)

    def test_the_repository_is_read_from_the_remote_address(self):
        for url, slug in (("https://github.com/Fazlibeqir/agent-relay.git", "Fazlibeqir/agent-relay"), ("git@github.com:o/r", "o/r"), ("https://gitlab.com/o/r", "")):
            with patch.object(inbox.subprocess, "run") as run:
                run.return_value.returncode, run.return_value.stdout = 0, url + "\n"
                self.assertEqual(inbox.repo_slug("/p"), slug)

    def test_reading_github_uses_the_cli_and_reports_a_missing_cli_or_sign_in_plainly(self):
        data = json.dumps([issue(1, "a" * 10)])
        with patch.object(inbox, "repo_slug", return_value="o/r"), patch.object(inbox.appapi, "toolchain_status", return_value={"found": "gh"}), \
                patch.object(inbox.osops, "run", return_value=(0, data)) as run:
            out = inbox.issues("/p")
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["items"]), 1)
        self.assertIn("--label", run.call_args[0][1])
        with patch.object(inbox, "repo_slug", return_value="o/r"), patch.object(inbox.appapi, "toolchain_status", return_value={"found": None}):
            self.assertIn("Install", inbox.issues("/p")["error"])
        with patch.object(inbox, "repo_slug", return_value="o/r"), patch.object(inbox.appapi, "toolchain_status", return_value={"found": "gh"}), \
                patch.object(inbox.osops, "run", return_value=(1, "not logged in")):
            self.assertIn("Sign in", inbox.issues("/p")["error"])
        with patch.object(inbox, "repo_slug", return_value=""):
            self.assertTrue(inbox.issues("/p")["ok"])


if __name__ == "__main__":
    unittest.main()
