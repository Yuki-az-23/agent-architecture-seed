import json
import tempfile
import unittest
from pathlib import Path

from scripts.self_update import SelfUpdatePlanner


class SelfUpdatePlannerTests(unittest.TestCase):
    def test_detects_missing_project_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text("# test\n", encoding="utf-8")
            (root / ".claude" / "agents").mkdir(parents=True)
            (root / ".claude" / "agents" / "README.md").write_text("# agents\n", encoding="utf-8")
            (root / ".claude" / "skills").mkdir(parents=True)
            (root / ".claude" / "skills" / "README.md").write_text("# skills\n", encoding="utf-8")
            (root / ".codex").mkdir(parents=True)
            (root / ".codex" / "README.md").write_text("# codex\n", encoding="utf-8")
            (root / "scripts").mkdir(parents=True)
            (root / "scripts" / "project_manifest.py").write_text("print('ok')\n", encoding="utf-8")
            planner = SelfUpdatePlanner(root)
            plan = planner.build_plan()
            self.assertIn("missing", plan)
            self.assertIsInstance(plan["missing"], list)
            self.assertTrue(len(plan["missing"]) >= 1)

    def test_builds_manifest_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in [
                "AGENTS.md",
                "README.md",
                ".claude/agents",
                ".claude/agents/README.md",
                ".claude/skills",
                ".claude/skills/README.md",
                ".claude/skills/argocd",
                ".claude/skills/argocd/SKILL.md",
                ".claude/skills/argo-workflows",
                ".claude/skills/argo-workflows/SKILL.md",
                ".claude/skills/forgejo-api",
                ".claude/skills/forgejo-api/SKILL.md",
                ".claude/skills/forgejo-actions",
                ".claude/skills/forgejo-actions/SKILL.md",
                ".claude/skills/forgejo-workflow",
                ".claude/skills/forgejo-workflow/SKILL.md",
                ".codex",
                ".codex/README.md",
                ".gitignore",
                "scripts",
                "scripts/project_manifest.py",
                "scripts/validate_project.py",
                "scripts/orchestrator.py",
                "scripts/self_update.py",
                "docs",
                "docs/task-taxonomy.md",
                "docs/issue-template.md",
                "docs/milestone-checklist.md",
                "docs/project-checklist.md",
            ]:
                p = root / path
                p.parent.mkdir(parents=True, exist_ok=True)
                if p.suffix == "":
                    p.mkdir(exist_ok=True)
                else:
                    p.write_text("# test\n", encoding="utf-8")
            planner = SelfUpdatePlanner(root)
            summary = planner.build_plan()
            self.assertEqual(summary["status"], "pass")
            self.assertEqual(summary["missing"], [])
            self.assertIn("milestones", summary)
            self.assertIn("skills", summary)


if __name__ == "__main__":
    unittest.main()
