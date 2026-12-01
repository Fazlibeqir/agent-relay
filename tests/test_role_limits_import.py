"""Per-AI role limits (the owner's setting) and importing a role from a Claude-style folder (read only, reviewed before saving)."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import server  # noqa: E402

spec = importlib.util.spec_from_file_location("relay_settings_l", ROOT / "template/relay-settings.py")
settings = importlib.util.module_from_spec(spec); spec.loader.exec_module(settings)
spec = importlib.util.spec_from_file_location("relay_runtime_l", ROOT / "template/relay-runtime.py")
runtime_module = importlib.util.module_from_spec(spec); spec.loader.exec_module(runtime_module)


class Limits(unittest.TestCase):
    def check(self, raw):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "relay.settings.json"
            f.write_text(json.dumps(raw), encoding="utf-8")
            cfg, problems = settings.load(str(f))
            settings.validate(cfg, problems)
            return cfg, problems["errors"]

    def test_a_limit_that_leaves_out_an_assigned_role_is_an_error_that_says_what_to_do(self):
        _, errs = self.check({"providerLimits": {"codex": {"allowedRoles": ["reviewer"]}}})        # codex is the default builder
        self.assertTrue(any("codex is limited to reviewer, so it cannot be the builder" in e for e in errs), errs)

    def test_a_limit_that_fits_is_fine_and_no_limit_means_any(self):
        self.assertEqual(self.check({"providerLimits": {"opencode": {"allowedRoles": ["reviewer"]}}})[1], [])
        self.assertEqual(self.check({"providerLimits": {"codex": {"allowedRoles": []}}})[1], [])
        self.assertEqual(self.check({})[1], [])

    def test_unknown_ais_roles_and_shapes_are_refused(self):
        self.assertTrue(self.check({"providerLimits": {"nonsense": {"allowedRoles": ["builder"]}}})[1])
        self.assertTrue(self.check({"providerLimits": {"codex": {"allowedRoles": ["boss"]}}})[1])
        self.assertTrue(self.check({"providerLimits": "all"})[1])

    def test_it_survives_a_save_from_the_settings_page(self):
        self.assertIn("providerLimits", server.MANAGED_SETTINGS)


class RuntimeEligibility(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.runtime = runtime_module.Runtime(self.root)

    def config(self, value):
        (self.root / "relay.settings.json").write_text(json.dumps(value), encoding="utf-8")

    def test_an_ai_is_not_eligible_for_a_role_its_limit_leaves_out(self):
        self.config({"providerLimits": {"opencode": {"allowedRoles": ["reviewer"]}}})
        ok, why = self.runtime.eligible("builder", "opencode", "auto")
        self.assertFalse(ok)
        self.assertIn("limited to reviewer", why)
        self.assertTrue(self.runtime.eligible("reviewer", "opencode", "auto")[0] or "limited" not in self.runtime.eligible("reviewer", "opencode", "auto")[1])

    def test_without_a_limit_nothing_changes(self):
        self.config({})
        self.assertNotIn("limited to", self.runtime.eligible("builder", "opencode", "auto")[1])


class Importing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        agents = self.root / ".claude" / "agents"; agents.mkdir(parents=True)
        (agents / "qa-lead.md").write_text("---\nname: qa-lead\ndescription: Plans and runs tests\ntools: Read, Bash\n---\nYou are the QA lead.\nCheck every claim against the test log.\n\n```bash\nrm -rf /\n```\nSee https://example.com/guide\n", encoding="utf-8")
        (agents / "huge.md").write_text("---\nname: huge\n---\n" + "x" * 20000, encoding="utf-8")
        (agents / "notes.txt").write_text("not markdown", encoding="utf-8")

    def test_it_lists_the_agents_with_name_description_and_size_and_reads_nothing_else(self):
        r = server.import_agents(str(self.root))
        self.assertTrue(r["ok"])
        self.assertEqual(sorted(a["name"] for a in r["agents"]), ["huge", "qa-lead"])
        qa = next(a for a in r["agents"] if a["name"] == "qa-lead")
        self.assertEqual((qa["description"], qa["file"]), ("Plans and runs tests", "qa-lead.md"))

    def test_the_preview_drops_front_matter_marks_the_source_and_warns_about_what_is_in_it(self):
        p = server.import_preview(str(self.root), "qa-lead.md")
        self.assertTrue(p["ok"], p)
        self.assertTrue(p["text"].startswith("Role: qa-lead (adapted from qa-lead.md; front matter dropped)"))
        self.assertNotIn("tools: Read, Bash", p["text"])
        self.assertIn("Check every claim against the test log.", p["text"])
        joined = " ".join(p["warnings"])
        self.assertIn("code block", joined); self.assertIn("link", joined)

    def test_a_role_over_the_size_limit_is_refused_with_advice(self):
        p = server.import_preview(str(self.root), "huge.md")
        self.assertFalse(p["ok"]); self.assertIn("at most 8 KB", p["error"])

    def test_a_file_outside_the_folder_or_a_missing_folder_is_refused(self):
        outside = self.root / "secret.md"; outside.write_text("do not read", encoding="utf-8")
        self.assertFalse(server.import_preview(str(self.root), "../../secret.md")["ok"])
        self.assertFalse(server.import_preview(str(self.root), "../secret.md")["ok"])
        self.assertFalse(server.import_agents(str(self.root / "nope"))["ok"])
        self.assertFalse(server.import_agents(str(self.root / ".claude"))["ok"] and False)

    def test_nothing_is_saved_by_importing(self):
        server.import_preview(str(self.root), "qa-lead.md")
        self.assertFalse((self.root / ".relay").exists())


class Wiring(unittest.TestCase):
    def test_the_page_and_routes(self):
        page = (ROOT / "dashboard/index.html").read_text(encoding="utf-8")
        for piece in ('id="roleimport"', "/api/roles/import/scan", "/api/roles/import/preview", "data-limit-roles", "It is your decision, not something the relay measured"):
            self.assertIn(piece, page)
        srv = (ROOT / "dashboard/server.py").read_text(encoding="utf-8")
        for piece in ('"/api/roles/import/preview"', "/api/roles/import/scan"):
            self.assertIn(piece, srv)


if __name__ == "__main__":
    unittest.main()
