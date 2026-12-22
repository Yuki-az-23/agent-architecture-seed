#!/usr/bin/env python3
"""Generate a lightweight project manifest from the repository structure.

This manifest is intentionally minimal but gives every agent a fresh view of:
- project modules
- milestones
- workflow names
- validation requirements
- architecture invariants
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]

MODULES = [
    "core",
    "kernel",
    "registry",
    "data",
    "execution",
    "portfolio",
    "journal",
    "adapters",
    "plugins",
    "infra",
    "frontend",
    "docs",
]

MILESTONES = [
    "M1-kernel-runtime-shell",
    "M2-data-engine",
    "M3-execution-engine",
    "M4-portfolio-reconciliation",
    "M5-runtime-parity",
    "M6-journal-audit",
    "M7-qa-contract-hardening",
]

WORKFLOWS = [
    "task",
    "subsystem",
    "milestone",
    "release",
]

SKILLS = [
    "argocd",
    "argo-workflows",
    "forgejo-api",
    "forgejo-actions",
    "forgejo-workflow",
]

VALIDATORS = [
    "unit-tests",
    "contract-tests",
    "smoke-tests",
    "regression-tests",
    "milestone-gate",
]

INVARIANTS = [
    "core-remains-stable",
    "adapters-are-isolated",
    "plugins-are-registered",
    "data-and-execution-are-separated",
    "portfolio-and-journal-are-explicit",
    "qa-is-required-for-every-milestone",
]


def find_repo_dirs() -> List[str]:
    found = []
    for rel in MODULES:
        p = ROOT / rel
        # Git ignores compiled files, so they stay behind when it removes the source of a subsystem.
        if any(f.is_file() and "__pycache__" not in f.parts for f in p.rglob("*")):
            found.append(rel)
    return found


def build_manifest() -> Dict[str, object]:
    return {
        "project": "agent-architecture-seed",
        "architecture": {
            "core": "sealed-core",
            "pattern": "registry-driven-modules",
            "invariants": INVARIANTS,
        },
        "modules": find_repo_dirs(),
        "milestones": MILESTONES,
        "workflows": WORKFLOWS,
        "skills": SKILLS,
        "validators": VALIDATORS,
        "required_checks": {
            "task": ["unit-tests", "contract-tests"],
            "subsystem": ["unit-tests", "smoke-tests", "regression-tests"],
            "milestone": ["milestone-gate", "integration-tests"],
            "release": ["smoke-tests", "health-checks"],
        },
    }


def main() -> None:
    manifest = build_manifest()
    out = ROOT / ".project-manifest.json"
    out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"manifest written to {out}")


if __name__ == "__main__":
    main()
