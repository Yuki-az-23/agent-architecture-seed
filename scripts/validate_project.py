#!/usr/bin/env python3
"""Validate the repo against the seed architecture contract.

This script is intentionally lightweight and is designed to be run by agents
before work starts. It checks for the presence of the key architecture files
and prints a structured pass/fail result.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

REQUIRED = [
    ROOT / "AGENTS.md",
    ROOT / "README.md",
    ROOT / ".claude" / "agents" / "README.md",
    ROOT / ".claude" / "skills" / "README.md",
    ROOT / ".claude" / "skills" / "argocd" / "SKILL.md",
    ROOT / ".claude" / "skills" / "argo-workflows" / "SKILL.md",
    ROOT / ".claude" / "skills" / "forgejo-api" / "SKILL.md",
    ROOT / ".claude" / "skills" / "forgejo-actions" / "SKILL.md",
    ROOT / ".claude" / "skills" / "forgejo-workflow" / "SKILL.md",
    ROOT / ".codex" / "README.md",
    ROOT / ".gitignore",
    ROOT / "scripts" / "project_manifest.py",
]


def validate() -> dict:
    missing = []
    for path in REQUIRED:
        if not path.exists():
            missing.append(str(path.relative_to(ROOT)))

    result = {
        "project": "agent-architecture-seed",
        "status": "pass" if not missing else "fail",
        "missing": missing,
        "required_files": [str(p.relative_to(ROOT)) for p in REQUIRED],
    }
    return result


def main() -> None:
    result = validate()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
