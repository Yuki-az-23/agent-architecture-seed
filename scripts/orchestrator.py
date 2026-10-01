#!/usr/bin/env python3
"""Simple orchestrator for the project.

This lightweight coordinator chooses the right subsystem agent based on a
simple module heuristic and prints the recommended task flow.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.self_update import SelfUpdatePlanner

ROOT = Path(__file__).resolve().parents[1]

AGENT_MAP = {
    "core": "core-architect",
    "kernel": "kernel-engineer",
    "data": "data-engineer",
    "execution": "execution-engineer",
    "portfolio": "portfolio-reconciler",
    "journal": "journal-auditor",
    "adapters": "adapter-specialist",
    "plugins": "plugin-specialist",
    "infra": "infra-release",
    "docs": "docs-maintainer",
    "qa": "qa-regression",
}


def choose_agent(module_name: str) -> dict:
    key = module_name.lower().strip()
    return {
        "requested_module": module_name,
        "selected_agent": AGENT_MAP.get(key, "core-architect"),
        "validation": ["unit-tests", "contract-tests"],
        "milestone_gate": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Route work to the correct subsystem and optionally self-heal repo drift.")
    parser.add_argument("--repair", action="store_true", help="Refresh the project manifest and repair missing metadata.")
    args = parser.parse_args()

    planner = SelfUpdatePlanner(ROOT)
    if args.repair:
        plan = planner.sync_missing_files()
        print(json.dumps({"repair": plan}, indent=2))
        return

    modules = ["core", "data", "execution", "portfolio", "infra", "docs"]
    result = {"agents": [choose_agent(m) for m in modules]}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
