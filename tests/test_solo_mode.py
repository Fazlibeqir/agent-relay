"""Solo mode: the relay works with one AI. One AI plays every role and may review what it built; the review is marked solo."""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import server  # noqa: E402

spec = importlib.util.spec_from_file_location("relay_settings_t", ROOT / "template/relay-settings.py")
settings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(settings)
spec = importlib.util.spec_from_file_location("relay_runtime_t", ROOT / "template/relay-runtime.py")
runtime_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime_module)

ONE = {"roles": {"dispatcher": {"provider": "codex", "model": "gpt-6.1-sol"}, "builder": {"provider": "codex", "model": "gpt-6.1-sol"},
                 "reviewer": {"provider": "codex", "model": "gpt-6.1-sol"}}}


class SettingsRules(unittest.TestCase):
    def check(self, raw):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "relay.settings.json"
            f.write_text(json.dumps(raw), encoding="utf-8")
            cfg, problems = settings.load(str(f))
            settings.validate(cfg, problems)
            return cfg, problems

    def test_one_ai_is_refused_without_solo_and_the_error_points_to_solo(self):
        _, problems = self.check(ONE)
        self.assertTrue(any("different model" in e and "solo mode" in e for e in problems["errors"]))

    def test_one_ai_is_allowed_with_solo_and_the_risk_is_a_warning(self):
        cfg, problems = self.check({**ONE, "solo": True})
        self.assertEqual(problems["errors"], [])
        self.assertTrue(cfg["solo"])
        self.assertTrue(any("solo mode" in w for w in problems["warnings"]))

    def test_two_different_ais_still_need_no_solo_and_get_no_warning(self):
        _, problems = self.check({})
        self.assertEqual((problems["errors"], problems["warnings"]), ([], []))

    def test_solo_must_be_true_or_false(self):
        _, problems = self.check({**ONE, "solo": "yes"})
        self.assertIn("solo must be true or false", problems["errors"])

    def test_solo_with_parallel_mode_is_refused(self):
        _, problems = self.check({**ONE, "solo": True, "mode": "parallel"})
        self.assertTrue(any("solo mode runs one task at a time" in e for e in problems["errors"]))

    def test_the_shell_gets_a_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "relay.settings.json"
            f.write_text(json.dumps({**ONE, "solo": True}), encoding="utf-8")
            out = subprocess.run([sys.executable, str(ROOT / "template/relay-settings.py"), "shell", str(f)], capture_output=True, text=True).stdout
            self.assertIn("S_SOLO='1'", out)
            f.write_text("{}", encoding="utf-8")
            out = subprocess.run([sys.executable, str(ROOT / "template/relay-settings.py"), "shell", str(f)], capture_output=True, text=True).stdout
            self.assertIn("S_SOLO='0'", out)


class OneClickSetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.relay = Path(self.tmp.name)
        shutil.copyfile(ROOT / "template/relay-settings.py", self.relay / "relay-settings.py")
        self.file = self.relay / "relay.settings.json"

    def saved(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def test_one_provider_takes_every_role_and_work_goes_one_task_at_a_time(self):
        self.file.write_text(json.dumps({"mode": "parallel", "fallbackMaxPerDay": 5}), encoding="utf-8")
        ok, problems = server.set_solo(self.relay, "codex")
        self.assertTrue(ok, problems)
        raw = self.saved()
        self.assertTrue(raw["solo"])
        self.assertEqual(raw["mode"], "serial")
        for role in ("dispatcher", "builder", "reviewer"):
            self.assertEqual((raw["roles"][role]["provider"], raw["roles"][role]["model"]), ("codex", "gpt-6.1-sol"))
        self.assertEqual(raw["fallbackMaxPerDay"], 5)                      # other keys are kept

    def test_effort_the_person_chose_for_that_ai_is_kept(self):
        self.file.write_text(json.dumps({"roles": {"reviewer": {"provider": "claude", "model": "claude-opus-5-5", "effort": "max"}}}), encoding="utf-8")
        ok, _ = server.set_solo(self.relay, "claude")
        self.assertTrue(ok)
        self.assertEqual(self.saved()["roles"]["reviewer"]["effort"], "max")
        self.assertEqual(self.saved()["roles"]["builder"]["effort"], "high")

    def test_an_unknown_ai_changes_nothing(self):
        ok, problems = server.set_solo(self.relay, "nonsense")
        self.assertFalse(ok)
        self.assertFalse(self.file.exists())
        self.assertTrue(problems["errors"])

    def test_turning_solo_off_keeps_the_roles_and_may_then_fail_validation_until_a_second_ai_is_set(self):
        server.set_solo(self.relay, "codex")
        ok, problems = server.set_solo(self.relay, None)
        self.assertFalse(ok)                                               # the same AI in every role is not valid without solo
        self.assertTrue(self.saved()["solo"])                              # and the file is untouched
        self.assertTrue(any("solo mode" in e for e in problems["errors"]))

    def test_saving_the_settings_page_keeps_solo_when_the_page_does_not_send_it(self):
        server.set_solo(self.relay, "codex")
        body = server.keep_unmanaged_settings(self.relay, {"roles": self.saved()["roles"]})
        self.assertTrue(body["solo"])


class RuntimeReview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.runtime = runtime_module.Runtime(self.root)
        self.git("init", "-q", "-b", "agent-run")
        self.git("config", "user.name", "Relay Test")
        self.git("config", "user.email", "test@localhost")
        (self.root / "tasks").mkdir()
        self.task = self.root / "tasks/T01.md"
        self.task.write_text("# T01 - Test\n- [ ] AUTO: test suite\n- [ ] HUMAN: inspect it\n", encoding="utf-8")
        (self.root / "CURRENT_TASK.md").write_text("tasks/T01.md\nT01 — Test\n", encoding="utf-8")
        (self.root / "code.py").write_text("value=1\n")
        (self.root / ".gitignore").write_text(".relay/\nrelay-*.log\nrelay.settings.json\n")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        self.runtime.checkpoint("building", "T01", "run-tests")

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True)
        if result.returncode: raise AssertionError(result.stderr)

    def config(self, value):
        (self.root / "relay.settings.json").write_text(json.dumps(value), encoding="utf-8")

    def build(self, model="gpt-test"):
        cid = self.runtime.begin("builder", "codex", model, "relay-live-codex.log")
        (self.root / "relay-live-codex.log").write_text("done", encoding="utf-8")
        self.runtime.finish(cid, 0, "success")

    def reviewing(self):
        self.runtime.checkpoint("testing", "T01", "run-tests")
        (self.root / "relay-tests.log").write_text("PASS\n")
        self.runtime.checkpoint("reviewing", "T01", "run-tests", 0)

    def test_the_builders_own_model_is_not_eligible_to_review_by_default(self):
        self.build()
        self.assertFalse(self.runtime.eligible("reviewer", "codex", "gpt-test")[0])

    def test_in_solo_mode_the_same_model_may_review(self):
        self.config({"solo": True})
        self.build()
        self.assertTrue(self.runtime.eligible("reviewer", "codex", "gpt-test")[0])
        self.assertTrue(self.runtime.eligible("reviewer", "codex", "auto")[0])

    def test_in_solo_mode_a_review_by_the_builders_model_is_accepted_and_marked(self):
        self.config({"solo": True})
        self.build()
        self.reviewing()
        cid = self.runtime.begin("reviewer", "codex", "gpt-test", "relay-live-codex.log")
        (self.root / "relay-live-codex.log").write_text('{"type":"system","subtype":"init","model":"gpt-test"}')
        self.runtime.finish(cid, 0, "success")                             # would raise "builder's model" without solo
        state = self.runtime.state()
        self.assertEqual(state["independentReview"], cid)
        self.assertEqual(state["soloReview"], cid)
        self.assertEqual(state["calls"][-1]["outcome"], "success")

    def test_without_solo_the_same_model_cannot_even_start_a_review(self):
        self.build()
        self.reviewing()
        with self.assertRaisesRegex(ValueError, "already built this task"):
            self.runtime.begin("reviewer", "codex", "gpt-test", "relay-live-codex.log")

    def test_solo_follows_the_validated_settings_like_the_shell(self):
        self.config({"solo": True, "idleChores": ["unknown"]})            # fails validation: the shell falls back to the defaults, so this is not solo either
        self.assertFalse(self.runtime.solo())
        self.config({"solo": True, "mode": "parallel"})
        self.assertFalse(self.runtime.solo())
        self.config({"solo": True})
        self.assertTrue(self.runtime.solo())

    def test_an_unreadable_settings_file_does_not_turn_solo_on(self):
        (self.root / "relay.settings.json").write_text("[1]", encoding="utf-8")
        self.assertFalse(self.runtime.solo())


class Wiring(unittest.TestCase):
    def test_the_shell_library_and_kit_honour_the_flag(self):
        lib = (ROOT / "template/relay-lib.sh").read_text(encoding="utf-8")
        self.assertIn("S_SOLO=0", lib)
        self.assertIn('[ "${S_SOLO:-0}" = 1 ] && return 0', lib)
        self.assertIn('[ "$S_BUILDER_MODEL" = auto ] && [ "${S_SOLO:-0}" != 1 ]', lib)   # a task's recommended AI does not replace the one AI in solo mode
        kit = (ROOT / "template/relay-files.sh").read_bytes().decode("utf-8", "replace")
        self.assertIn('"${S_SOLO:-0}" != 1', kit)

    def test_the_page_offers_one_ai_and_no_longer_demands_two(self):
        page = (ROOT / "dashboard/index.html").read_text(encoding="utf-8")
        self.assertIn("/api/settings/solo", page)
        self.assertIn('id="solo"', page)
        self.assertNotIn("connect two AI tools", page)
        self.assertNotIn("needs at least two different AIs", page)


if __name__ == "__main__":
    unittest.main()
