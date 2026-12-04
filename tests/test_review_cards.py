"""The review page as cards: recorded clips found and served safely, a short history of approvals, and the approved / rejected / yet-to-review views."""
import contextlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import digest  # noqa: E402
import reviewhistory  # noqa: E402
import reviewmedia  # noqa: E402

MP4 = b"\x00\x00\x00\x18ftypisom" + b"0123456789abcdef" * 8


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.rec = self.root / "work" / "review-videos"; self.rec.mkdir(parents=True)

    def clip(self, stem, task, camera="chase", seconds=3.7, mp4=True, **extra):
        (self.rec / (stem + ".json")).write_text(json.dumps({"scenario": stem.rsplit("-", 1)[0], "task": task, "camera": camera, "duration_seconds": seconds,
                                                             "commit": "0f331d71f0d45bc04e57bcea678b6bc7ff489b6f", **extra}), encoding="utf-8")
        if mp4: (self.rec / (stem + ".mp4")).write_bytes(MP4)


class Recordings(Folder):
    def test_a_clip_belongs_to_every_task_named_in_its_own_metadata(self):
        self.clip("t80_t82_passes-broadcast", "T80/T82", "broadcast"); self.clip("t80_t82_passes-chase", "T80/T82", "chase"); self.clip("t99_other-chase", "T99")
        got = reviewmedia.recordings(self.root, "T82")
        self.assertEqual([(c["camera"], c["name"]) for c in got], [("chase", "t80_t82_passes-chase.mp4"), ("broadcast", "t80_t82_passes-broadcast.mp4")])    # chase first
        self.assertEqual(got[0]["seconds"], 3.7)
        self.assertEqual(len(reviewmedia.recordings(self.root, "T80")), 2)
        self.assertEqual(reviewmedia.recordings(self.root, "T8"), [])
        self.assertEqual(reviewmedia.recordings(self.root, "T81"), [])

    def test_metadata_without_a_clip_or_too_large_or_not_json_is_ignored(self):
        self.clip("t5_gone-chase", "T5", mp4=False)
        self.clip("t6_big-chase", "T6", filler="x" * (reviewmedia.SIDECAR_MAX + 10))
        (self.rec / "t7_bad-chase.json").write_text("{not json"); (self.rec / "t7_bad-chase.mp4").write_bytes(MP4)
        (self.rec / "t8_list-chase.json").write_text("[1,2]"); (self.rec / "t8_list-chase.mp4").write_bytes(MP4)
        for task in ("T5", "T6", "T7", "T8"):
            self.assertEqual(reviewmedia.recordings(self.root, task), [], task)

    def test_a_hostile_metadata_file_is_skipped_and_never_fails_the_page(self):
        self.clip("t1_ok-chase", "T1")
        (self.rec / "t2_deep-chase.json").write_text("[" * 60000); (self.rec / "t2_deep-chase.mp4").write_bytes(MP4)               # json.loads: RecursionError
        (self.rec / "t3_huge-chase.json").write_text('{"task":"T3","duration_seconds":' + "9" * 400 + "}"); (self.rec / "t3_huge-chase.mp4").write_bytes(MP4)   # float(): OverflowError
        (self.rec / "t4_bool-chase.json").write_text('{"task":"T4","duration_seconds":true}'); (self.rec / "t4_bool-chase.mp4").write_bytes(MP4)
        self.assertEqual(reviewmedia.recordings(self.root, "T2"), [])
        self.assertEqual(reviewmedia.recordings(self.root, "T3")[0]["seconds"], None)         # listed, with no length shown
        self.assertEqual(reviewmedia.recordings(self.root, "T4")[0]["seconds"], None)
        self.assertEqual(len(reviewmedia.recordings(self.root, "T1")), 1)

    def test_clips_in_sub_folders_are_not_listed(self):
        (self.rec / "small").mkdir(); (self.rec / "small" / "t3_x-chase.json").write_text(json.dumps({"task": "T3"})); (self.rec / "small" / "t3_x-chase.mp4").write_bytes(MP4)
        self.assertEqual(reviewmedia.recordings(self.root, "T3"), [])

    def test_no_recordings_folder_means_nothing_found(self):
        self.assertEqual(reviewmedia.recordings(self.root / "nowhere", "T1"), [])
        self.assertEqual(reviewmedia.recordings_signature(self.root / "nowhere"), [])

    def test_the_signature_changes_when_a_clip_appears(self):
        before = reviewmedia.recordings_signature(self.root)
        self.clip("t1_new-chase", "T1")
        self.assertNotEqual(before, reviewmedia.recordings_signature(self.root))


class ClipFile(Folder):
    def test_only_a_plain_clip_name_inside_the_folder_is_accepted(self):
        self.clip("t1_ok-chase", "T1")
        self.assertEqual(reviewmedia.recording_file(self.root, "t1_ok-chase.mp4").name, "t1_ok-chase.mp4")
        (self.root / "secret.mp4").write_bytes(MP4); (self.rec / "small").mkdir(); (self.rec / "small" / "x.mp4").write_bytes(MP4)
        for bad in ("", "../../secret.mp4", "..\\..\\secret.mp4", "small/x.mp4", "small\\x.mp4", "t1_ok-chase.json", "t1_ok-chase.mp4.exe", "C:\\Windows\\notepad.exe",
                    "/etc/passwd", "missing.mp4", ".mp4", "a" * 200 + ".mp4"):
            with self.subTest(name=bad), self.assertRaises(ValueError): reviewmedia.recording_file(self.root, bad)

    def test_no_project_folder_means_no_clips(self):
        with self.assertRaises(ValueError): reviewmedia.recording_file(self.root / "nowhere", "a.mp4")


class Serve(Folder):
    def run_serve(self, header, **patches):
        sent = []
        send = lambda status, body, ctype, headers=None: sent.append((status, body, ctype, headers or {})) or sent[-1]
        error = lambda payload, status=400: sent.append((status, payload, "json", {})) or sent[-1]
        self.clip("t1_s-chase", "T1")
        with (mock.patch.multiple(reviewmedia, **patches) if patches else contextlib.nullcontext()):
            reviewmedia.serve(self.rec / "t1_s-chase.mp4", header, send, error)
        return sent[0]

    def test_the_whole_file_with_its_type_and_range_support(self):
        status, body, ctype, headers = self.run_serve(None)
        self.assertEqual((status, body, ctype, headers["Accept-Ranges"]), (200, MP4, "video/mp4", "bytes"))

    def test_a_byte_range_is_a_partial_response_so_a_video_can_seek(self):
        status, body, _, headers = self.run_serve("bytes=4-11")
        self.assertEqual((status, body, headers["Content-Range"]), (206, MP4[4:12], "bytes 4-11/%d" % len(MP4)))

    def test_an_impossible_range_is_refused(self):
        status, _, _, headers = self.run_serve("bytes=99999-")
        self.assertEqual((status, headers["Content-Range"]), (416, "bytes */%d" % len(MP4)))

    def test_a_file_over_the_preview_limit_is_refused(self):
        status, payload, _, _ = self.run_serve(None, MAX_PREVIEW_BYTES=10)
        self.assertEqual(status, 413)


class History(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def patched(self):
        """The task list, the runtime and the commit list the history reads, replaced once (patching from several threads at once would leave a patch in place)."""
        runtime = mock.Mock(); runtime.state.return_value = {"reviews": {"T74": [{"id": "r1", "build": "7c1215bbe8147ee8"}]},
                                                            "artifacts": {"T74": [{"reviewId": "r1", "path": ".relay/review-artifacts/T74/a/clip.mp4"}, {"reviewId": "r1", "path": "x.png"}]}}
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(appapi, "list_tasks", return_value=[{"id": "T74", "title": "T74 — Skill moves and feints"}]))
        stack.enter_context(mock.patch.object(appapi, "runtime_for", return_value=runtime))
        stack.enter_context(mock.patch.object(digest, "_commits", return_value=[["abc", "2026-12-01", "T74: add trial"], ["def", "2026-12-01", "T74: fix timings"]]))
        return stack

    def record(self, **kw):
        with self.patched():
            return reviewhistory.record(self.root, "T74", kw.pop("action", "approved"), kw.pop("note", ""), kw.pop("revision", "r1"))

    def test_an_approval_keeps_what_was_done_the_build_and_the_clip(self):
        entry = self.record()
        self.assertEqual((entry["task"], entry["title"], entry["action"]), ("T74", "Skill moves and feints", "approved"))
        self.assertEqual(entry["did"], "T74: add trial; T74: fix timings")
        self.assertEqual(entry["build"], "7c1215bbe8147ee8")
        self.assertIn("clip.mp4", entry["clip"])
        self.assertEqual(reviewhistory.load(self.root)[0]["task"], "T74")

    def test_a_rejection_keeps_the_reason(self):
        self.record(action="rejected", note="  the   camera swings\ntoo fast ")
        self.assertEqual(reviewhistory.load(self.root)[0]["reason"], "the camera swings too fast")

    def test_lines_with_the_wrong_kind_of_value_are_skipped_not_trusted(self):
        (self.root / ".relay").mkdir()
        good = {"at": 5.0, "when": "2026-12-01 10:00", "task": "T2", "action": "approved", "title": "x", "did": "y", "build": "abc", "clip": ""}
        bad = [{"task": ["T1"], "action": "approved"}, {"task": "T1", "action": "approved", "build": 5}, {"task": "T1", "action": "approved", "when": 5},
               {"task": "T1", "action": "approved", "at": "x"}, {"task": "T1", "action": "approved", "at": True}, {"task": "T1", "action": "approved", "did": [1]},
               {"task": "T1", "action": "approved", "at": float("nan")}, {"task": "../x", "action": "approved"}, {"task": "T1", "action": ["approved"]}]
        (self.root / ".relay/review-history.jsonl").write_text("\n".join(json.dumps(x) for x in [*bad, good]) + "\n", encoding="utf-8")
        self.assertEqual([e["task"] for e in reviewhistory.load(self.root)], ["T2"])

    def test_a_missing_optional_field_is_filled_in_and_a_deeply_nested_line_is_skipped(self):
        (self.root / ".relay").mkdir()
        (self.root / ".relay/review-history.jsonl").write_text('{"task":"T3","action":"rejected","at":2}\n' + "[" * 60000 + "\n", encoding="utf-8")
        got = reviewhistory.load(self.root)
        self.assertEqual((got[0]["task"], got[0]["reason"], got[0]["build"]), ("T3", "", ""))
        self.assertEqual(len(got), 1)

    def test_the_trim_keeps_the_newest_lines_and_never_leaves_a_half_written_file(self):
        with mock.patch.object(reviewhistory, "MAX_LINES", 3):
            for n in range(9): self.record(note="decision %d" % n)
        lines = (self.root / ".relay/review-history.jsonl").read_text().splitlines()
        self.assertLessEqual(len(lines), 6)
        self.assertEqual(json.loads(lines[-1])["reason"], "decision 8")           # the newest decision is never lost to a trim
        self.assertEqual(list((self.root / ".relay").glob(".review-history-*.tmp")), [])
        self.assertEqual(len(reviewhistory.load(self.root)), len(lines))

    def test_decisions_recorded_at_the_same_time_are_all_kept(self):
        import threading
        with self.patched():
            threads = [threading.Thread(target=reviewhistory.record, args=(self.root, "T74", "approved", "n%d" % n, "r1")) for n in range(12)]
            [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(sorted(e["reason"] for e in reviewhistory.load(self.root)), sorted("n%d" % n for n in range(12)))

    def test_lines_that_are_damaged_or_unknown_are_skipped(self):
        (self.root / ".relay").mkdir()
        (self.root / ".relay/review-history.jsonl").write_text('not json\n{"task":"T1","action":"deleted"}\n{"task":"T2","action":"approved","when":"x"}\n[1]\n', encoding="utf-8")
        self.assertEqual([e["task"] for e in reviewhistory.load(self.root)], ["T2"])

    def test_recording_never_stops_a_decision(self):
        with mock.patch.object(appapi, "list_tasks", side_effect=RuntimeError("broken")):
            self.assertIsNone(reviewhistory.record(self.root, "T74", "approved"))
        self.assertEqual(reviewhistory.load(self.root), [])


class Page(unittest.TestCase):
    """A custom-board project (relay.sh): T01 approved, T02 rejected with a reason, T03 not reviewed yet but with an earlier recording."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "tasks").mkdir(); (self.root / "relay.sh").write_text("#!/usr/bin/env bash\n")
        for tid, name in (("T01", "Alpha"), ("T02", "Beta"), ("T03", "Gamma")):
            (self.root / "tasks" / (tid + ".md")).write_text("# %s - %s\n- [x] AUTO: done\n- [ ] HUMAN: look\n" % (tid, name))
        (self.root / "PLAYTEST_QUEUE.md").write_text("\n".join("%s — %s — (1) play it (2) judge it" % (t, n) for t, n in (("T01", "Alpha"), ("T02", "Beta"), ("T03", "Gamma"))) + "\n", encoding="utf-8")
        (self.root / "OWNER-REQUESTS.json").write_text(json.dumps([
            {"id": "1", "kind": "approved", "task": "T01", "at": "2026-12-01 10:00", "note": ""},
            {"id": "2", "kind": "fix", "task": "T02", "at": "2026-12-02 11:00", "note": "the wall is in the wrong place"}]), encoding="utf-8")
        for args in (("init", "-q", "-b", "agent-run"), ("config", "user.name", "F"), ("config", "user.email", "f@localhost"), ("add", "."), ("commit", "-qm", "T01: built alpha")):
            subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, check=True)
        rec = self.root / "work" / "review-videos"; rec.mkdir(parents=True)
        (rec / "t03_gamma-chase.json").write_text(json.dumps({"task": "T03", "camera": "chase", "duration_seconds": 7, "commit": "0f331d71f0d4"})); (rec / "t03_gamma-chase.mp4").write_bytes(MP4)
        self.page = digest.page(self.root)

    def card(self, tid):
        m = re.search(r'<div class="card" id="c-%s".*?(?=<div class="card" id="c-|</div><p class="m" id="nonehere")' % tid, self.page, re.S)
        return m.group(0) if m else ""

    def test_an_approved_task_is_one_history_row_not_a_card(self):
        self.assertEqual(self.card("T01"), "")
        self.assertIn('id="h-T01"', self.page)
        self.assertIn("2026-12-01 10:00", self.page)
        self.assertIn("T01: built alpha", self.page)                         # what was done: the task's own commits

    def test_a_rejected_task_shows_why_and_is_marked_for_the_ais(self):
        card = self.card("T02")
        self.assertIn('data-state="rejected"', card)
        self.assertIn("the wall is in the wrong place", card)
        self.assertIn("rejected", card)

    def test_a_task_to_review_plays_its_earlier_recording_and_can_be_approved_or_rejected(self):
        card = self.card("T03")
        self.assertIn('data-state="todo"', card)
        self.assertIn('data-src="/api/clip?name=t03_gamma-chase.mp4#t=0.1"', card)
        self.assertIn("earlier recording, not tied to this review", card)
        self.assertIn('data-a="approve"', card)
        self.assertIn('data-tied="0"', card)                                  # no clip tied to a build: the page asks "Approve anyway?"
        self.assertIn("Reject…", card)

    def test_a_clip_found_by_task_name_is_called_an_earlier_recording_not_the_approved_clip(self):
        self.assertNotIn("Play an earlier recording", self.page)               # T01 has no recording at all
        rec = self.root / "work" / "review-videos"
        (rec / "t01_alpha-chase.json").write_text(json.dumps({"task": "T01", "camera": "chase"})); (rec / "t01_alpha-chase.mp4").write_bytes(MP4)
        page = digest.page(self.root)
        self.assertIn("Play an earlier recording", page)
        self.assertNotIn("Play the clip", page.split('id="h-T01"', 1)[1].split('id="h-', 1)[0])
        (self.root / ".relay").mkdir(exist_ok=True)                           # a logged approval keeps the clip that was approved
        (self.root / ".relay/review-history.jsonl").write_text(json.dumps({"at": 1.0, "when": "2026-12-03 09:00", "task": "T01", "action": "approved", "clip": "/api/artifact?task=T01&path=x.mp4"}) + "\n")
        self.assertIn("Play the clip", digest.page(self.root))

    def test_a_hand_edited_history_line_with_the_wrong_kind_of_value_cannot_break_the_page(self):
        (self.root / ".relay").mkdir(exist_ok=True)
        lines = [{"task": ["T1"], "action": "approved"}, {"task": "T01", "action": "approved", "build": 5, "when": 5, "at": "x"}, {"task": "T01", "action": "approved", "at": True},
                 {"task": "T01", "action": "approved", "at": 1.0, "did": {"a": 1}}, "just text"]
        (self.root / ".relay/review-history.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
        page = digest.page(self.root)
        self.assertIn('id="h-T01"', page)                                      # still listed, from the approval record the owner made in the app
        self.assertIn("2026-12-01 10:00", page)

    def test_the_three_views_and_their_counts(self):
        self.assertRegex(self.page, r'data-f="todo"[^>]*>Yet to review <b>1</b>')
        self.assertRegex(self.page, r'data-f="rejected"[^>]*>Rejected <b>1</b>')
        self.assertRegex(self.page, r'data-f="approved"[^>]*>Approved · history <b>1</b>')

    def test_pages_of_six_once_more_than_five_match_and_videos_load_only_when_shown(self):
        self.assertIn("const PAGE=6", self.page)
        self.assertIn("paged=hit.length>5", self.page)
        self.assertIn("video[data-src]", self.page)
        self.assertNotIn('preload="metadata" src=', self.page)

    def test_a_rejection_needs_a_reason_and_approving_without_a_clip_asks_first(self):
        self.assertIn('fieldLabel:"What is wrong?"', self.page)
        self.assertIn("note.trim().length<3", self.page)
        self.assertIn("No clip is tied to this build yet. Approve anyway?", self.page)
        self.assertIn("anyway:!tied", self.page)                                # only after the owner confirmed; a tied approval still gets the server's check

    def test_the_numbered_steps_fold_after_three(self):
        html = digest._points("(1) a (2) b (3) c (4) d (5) e", lambda s: s)
        self.assertEqual(html.count('class="pt"'), 5)
        self.assertIn("Show 2 more steps", html)
        self.assertNotIn("Show", digest._points("(1) a (2) b (3) c", lambda s: s))


if __name__ == "__main__":
    unittest.main()
