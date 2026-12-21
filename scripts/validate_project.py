#!/usr/bin/env python3
"""Validate the repo against the seed architecture contract.

Exits with 1 when something is wrong, so a loop or a CI job can rely on it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_loop import config, roles
from scripts.project_manifest import MILESTONES, MODULES, build_manifest
from scripts.self_update import REQUIRED_FILES

ROOT = Path(__file__).resolve().parents[1]

# What scripts/self_update.py writes into a file it has to invent.
PLACEHOLDERS = ("# Placeholder", "# generated", "---\nname: placeholder")


def find_problems() -> list[str]:
    problems = [
        f"{rel}: is only a placeholder, write the real content"
        for rel in REQUIRED_FILES
        if (ROOT / rel).exists() and (ROOT / rel).read_text(encoding="utf-8").startswith(PLACEHOLDERS)
    ]
    problems += roles.problems(ROOT)

    contract = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    problems += [f"AGENTS.md: does not list the role `{p.stem}`" for p in roles.files(ROOT) if f"`{p.stem}`" not in contract]

    for module in MODULES:
        if module != "docs" and (ROOT / module).is_dir() and not list((ROOT / "test").glob(f"test_{module}*.py")):
            problems.append(f"{module}/: has no tests, add test/test_{module}.py")

    manifest = ROOT / ".project-manifest.json"
    if not manifest.exists() or json.loads(manifest.read_text(encoding="utf-8")) != build_manifest():
        problems.append(".project-manifest.json: is out of date, run python3 scripts/project_manifest.py")

    try:
        planned = [milestone["id"] for milestone in config.load(ROOT)["milestones"]]
    except config.SettingsError as error:
        problems.append(str(error))
    else:
        if planned != MILESTONES:
            problems.append("loop.json: milestones differ from scripts/project_manifest.py")
    return problems


def validate() -> dict:
    missing = [rel for rel in REQUIRED_FILES if not (ROOT / rel).exists()]
    problems = [] if missing else find_problems()
    return {
        "project": "agent-architecture-seed",
        "status": "fail" if missing or problems else "pass",
        "missing": missing,
        "problems": problems,
    }


def main() -> int:
    result = validate()
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
