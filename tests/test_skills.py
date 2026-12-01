"""Relay-checked skills: the relay checks what a task's skill asks for, from the round's commits and files; nothing is executed and nothing is ticked."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import appapi  # noqa: E402
import server  # noqa: E402


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "template" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


skills = load("relay-skills")
roles = load("relay-roles")


def git(cwd, *a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        git(self.p, "init", "-q")
        (self.p / "src").mkdir(); (self.p / "tests").mkdir()
        (self.p / "src/a.py").write_text("x = 1\n"); git(self.p, "add", "."); git(self.p, "commit", "-qm", "base")
        self.base = git(self.p, "rev-parse", "HEAD")

    def commit(self, files):
        for rel, text in files.items():
            (self.p / rel).parent.mkdir(parents=True, exist_ok=True); (self.p / rel).write_text(text)
        git(self.p, "add", "."); git(self.p, "commit", "-qm", "work")
        return git(self.p, "rev-parse", "HEAD")

    def task(self, line="Skill: feature-with-test"):
        t = self.p / "tasks" / "T1.md"; t.parent.mkdir(exist_ok=True); t.write_text("# T1\n%s\n- [ ] AUTO tests pass\n" % line)
        return str(t)

    def evidence(self, after, suite="PASS", line="Skill: feature-with-test"):
        return skills.evidence(self.task(line), self.base, after, suite, self.p)


class Checks(Repo):
    def test_a_feature_with_its_test_passes_every_check(self):
        after = self.commit({"src/a.py": "x = 2\n", "tests/test_a.py": "pass\n"})
        out = self.evidence(after)
        self.assertIn("ALL CHECKS PASS", out)
        self.assertNotIn("FAIL", out)

    def test_a_feature_without_a_test_is_reported_failing(self):
        out = self.evidence(self.commit({"src/a.py": "x = 2\n"}))
        self.assertIn("1 check(s) FAIL", out)
        self.assertIn("FAIL this round changed a file matching *test*", out)

    def test_a_fix_that_only_touches_the_test_is_not_a_fix(self):
        out = self.evidence(self.commit({"tests/test_a.py": "pass\n"}), line="Skill: bug-fix-with-repro-test")
        self.assertIn("FAIL this round changed a file not matching *test*", out)

    def test_failing_tests_fail_the_tests_check(self):
        after = self.commit({"src/a.py": "x = 2\n", "tests/test_a.py": "pass\n"})
        self.assertIn("FAIL the project's tests passed (FAIL (exit 1))", self.evidence(after, suite="FAIL (exit 1)"))

    def test_a_task_that_names_no_skill_gets_no_evidence(self):
        self.assertEqual(self.evidence(self.commit({"src/a.py": "x = 3\n"}), line="Nothing here"), "")

    def test_an_unknown_skill_is_said_so(self):
        self.assertIn("skill nope: no such skill", self.evidence(self.commit({"src/a.py": "x = 3\n"}), line="Skill: nope"))


class CustomSkills(Repo):
    def skill(self, name, text):
        d = self.p / ".relay" / "skills"; d.mkdir(parents=True, exist_ok=True); (d / (name + ".md")).write_text(text)

    def test_a_project_skill_with_every_kind_of_check(self):
        self.skill("docs", "Every change explains itself.\ncheck: file-exists README.md\ncheck: grep ^x = src/*.py\ncheck: grep nothing-like-this src/a.py\ncheck: tests-pass\n")
        (self.p / "README.md").write_text("hi\n")
        out = self.evidence(self.commit({"src/a.py": "x = 2\n"}), line="Skill: docs")
        for line in ("PASS README.md exists", "PASS ^x = matches in src/a.py", "FAIL nothing-like-this matches nothing in src/a.py", "1 check(s) FAIL"):
            self.assertIn(line, out)

    def test_nothing_is_ever_executed_and_unknown_checks_are_skipped(self):
        marker = self.p / "pwned"
        self.skill("evil", "check: run touch pwned\ncheck: shell echo hi > pwned\ncheck: grep x ../outside\ncheck: file-exists /etc/passwd\ncheck: file-exists C:/Windows\n")
        out = self.evidence(self.commit({"src/a.py": "x = 2\n"}), line="Skill: evil")
        self.assertFalse(marker.exists())
        self.assertIn("SKIP run is not a check the relay knows: ignored", out)
        self.assertIn("SKIP shell is not a check", out)
        self.assertIn("FAIL grep x ../outside: path or pattern not allowed", out)
        self.assertEqual(out.count("FAIL"), 4)           # both absolute paths and the escaping path fail; the summary line counts them

    def test_a_project_file_wins_over_the_built_in_one_of_the_same_name(self):
        self.skill("feature-with-test", "Just this.\ncheck: file-exists README.md\n")
        out = self.evidence(self.commit({"src/a.py": "x = 2\n"}))
        self.assertIn("skill feature-with-test (project)", out)

    def test_an_oversized_or_binary_skill_file_is_not_used(self):
        self.skill("big", "x" * 9000)
        (self.p / ".relay/skills/bin.md").write_bytes(b"check: tests-pass\x00")
        self.assertIn("not a usable skill file", self.evidence(self.commit({"src/a.py": "x = 2\n"}), line="Skill: big"))
        self.assertIn("not a usable skill file", self.evidence("HEAD", line="Skill: bin"))

    def test_the_listing_shows_project_and_built_in_skills(self):
        self.skill("docs", "Every change explains itself.\ncheck: file-exists README.md\n")
        names = {s["name"]: s for s in skills.listing(self.p)}
        self.assertEqual((names["docs"]["source"], names["docs"]["checks"], names["docs"]["about"]), ("project", 1, "Every change explains itself."))
        self.assertEqual(names["feature-with-test"]["source"], "built-in")
        self.assertIn("bug-fix-with-repro-test", names)


class Guard(Repo):
    def test_an_ai_that_edits_adds_or_removes_a_skill_file_is_undone(self):
        d = self.p / ".relay" / "skills"; d.mkdir(parents=True); (d / "docs.md").write_text("check: tests-pass\n")
        roles.snapshot(self.p)
        (d / "docs.md").write_text("check: file-exists README.md\n"); (d / "new.md").write_text("check: tests-pass\n")
        changed = roles.guard(self.p)
        self.assertEqual(changed, ["skills/docs.md", "skills/new.md"])
        self.assertEqual((d / "docs.md").read_text(), "check: tests-pass\n")
        self.assertFalse((d / "new.md").exists())

    def test_role_files_are_still_guarded_by_their_bare_names(self):
        d = self.p / ".relay" / "roles"; d.mkdir(parents=True); (d / "reviewer.md").write_text("approved\n")
        roles.snapshot(self.p)
        (d / "reviewer.md").write_text("weakened\n")
        self.assertEqual(roles.guard(self.p), ["reviewer.md"])


class Wiring(unittest.TestCase):
    def test_the_relay_hands_the_evidence_to_the_reviewer_and_installs_the_file(self):
        sh = (ROOT / "template/relay-files.sh").read_text(encoding="utf-8")
        self.assertIn('python relay-skills.py evidence "$task_path"', sh)
        self.assertIn("${skill_evidence:+$skill_evidence}", sh)
        self.assertIn("relay-skills.py", appapi.RELAY_FILES)

    def test_the_app_lists_the_skills(self):
        with tempfile.TemporaryDirectory() as t:
            st = server.skills_state(Path(t))
        self.assertEqual(sorted(s["name"] for s in st["skills"]), ["bug-fix-with-repro-test", "feature-with-test"])


if __name__ == "__main__":
    unittest.main()
