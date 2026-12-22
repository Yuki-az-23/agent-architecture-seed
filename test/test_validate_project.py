import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = [".claude", ".codex", "agent_loop", "docs", "scripts", ".gitignore", "AGENTS.md", "README.md", "loop.json"]


class ValidateProjectTests(unittest.TestCase):
    """Break a copy of the project in one way at a time and expect a failing exit code."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for part in PARTS:
            source = ROOT / part
            if source.is_dir():
                shutil.copytree(source, self.root / part, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy(source, self.root / part)
        (self.root / "test").mkdir()
        # The copy has no subsystem folders, so it needs a manifest of its own.
        subprocess.run([sys.executable, "scripts/project_manifest.py"], cwd=self.root, check=True, capture_output=True)

    def validate(self):
        done = subprocess.run([sys.executable, "scripts/validate_project.py"], cwd=self.root, capture_output=True, text=True)
        self.assertTrue(done.stdout, done.stderr)
        return done.returncode, json.loads(done.stdout)

    def edit(self, name, old, new):
        path = self.root / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8")

    def assert_problem(self, words):
        code, result = self.validate()
        self.assertEqual(code, 1)
        self.assertTrue(any(words in p for p in result["problems"]), result["problems"])

    def test_the_project_passes(self):
        self.assertEqual(self.validate(), (0, {"project": "agent-architecture-seed", "status": "pass", "missing": [], "problems": []}))

    def test_missing_file_fails(self):
        (self.root / "docs/task-taxonomy.md").unlink()
        code, result = self.validate()
        self.assertEqual((code, result["missing"]), (1, ["docs/task-taxonomy.md"]))

    def test_generated_placeholder_fails(self):
        (self.root / "docs/task-taxonomy.md").unlink()
        subprocess.run([sys.executable, "scripts/self_update.py", "--repair"], cwd=self.root, check=True, capture_output=True)
        subprocess.run([sys.executable, "scripts/project_manifest.py"], cwd=self.root, check=True, capture_output=True)
        self.assert_problem("docs/task-taxonomy.md: is only a placeholder")

    def test_role_without_a_known_model_fails(self):
        self.edit(".claude/agents/validator.md", "model: opus", "model: gpt")
        self.assert_problem("model is 'gpt'")

    def test_role_with_an_unknown_tool_fails(self):
        self.edit(".claude/agents/validator.md", "tools: Read,", "tools: Reed,")
        self.assert_problem("tools must be chosen from")

    def test_role_missing_from_the_contract_fails(self):
        self.edit("AGENTS.md", "- `researcher`\n", "")
        self.assert_problem("does not list the role `researcher`")

    def test_subsystem_without_tests_fails(self):
        (self.root / "kernel").mkdir()
        (self.root / "kernel/__init__.py").write_text("", encoding="utf-8")
        subprocess.run([sys.executable, "scripts/project_manifest.py"], cwd=self.root, check=True, capture_output=True)
        self.assert_problem("kernel/: has no tests")
        (self.root / "test/test_kernel.py").write_text("", encoding="utf-8")
        self.assertEqual(self.validate()[0], 0)

    def test_stale_manifest_fails(self):
        (self.root / "data").mkdir()
        (self.root / "data/__init__.py").write_text("", encoding="utf-8")
        self.assert_problem(".project-manifest.json: is out of date")

    def test_folder_with_only_compiled_files_is_ignored(self):
        (self.root / "core/__pycache__").mkdir(parents=True)
        (self.root / "core/__pycache__/__init__.cpython-313.pyc").write_bytes(b"")
        self.assertEqual(self.validate()[0], 0)

    def test_milestones_that_drift_fail(self):
        self.edit("loop.json", "M2-data-engine", "M2-something-else")
        self.assert_problem("milestones differ")

    def test_incomplete_settings_fail(self):
        self.edit("loop.json", '"run_usd"', '"run_eur"')
        self.assert_problem("loop.json is missing: limits.run_usd")


if __name__ == "__main__":
    unittest.main()
