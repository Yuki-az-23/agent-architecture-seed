# Agent Architecture Seed

This repository is a clean-start blueprint for building modular, milestone-driven software projects using a sealed-core architecture.

## Core ideas

- Keep the core stable and protected.
- Use registry-driven module loading.
- Keep adapters, plugins, execution, and storage isolated.
- Define milestone-based progress instead of monolithic feature work.
- Use subsystem-specific QA, CI, and smoke tests.
- Use a unified issue taxonomy and milestone gate model.

## Project layout

- `AGENTS.md` — project-wide agent contract and architecture invariants
- `.claude/agents/` — Claude agent definitions
- `.claude/skills/` — platform operations skills for Forgejo, Argo CD, and Argo Workflows
- `.codex/README.md` — Codex guidance
- `docs/` — project architecture, tasks, issues, and milestone rules
- `scripts/` — generator and validation utilities

## Default milestone flow

1. M1 — kernel/runtime shell
2. M2 — data engine
3. M3 — execution engine
4. M4 — portfolio and reconciliation
5. M5 — runtime parity
6. M6 — journal and audit
7. M7 — QA and contract hardening

## Core project documents

- [docs/task-taxonomy.md](docs/task-taxonomy.md)
- [docs/issue-template.md](docs/issue-template.md)
- [docs/milestone-checklist.md](docs/milestone-checklist.md)
- [docs/project-checklist.md](docs/project-checklist.md)

## Recursive project coordinator

The project includes a self-healing coordination loop:

- `scripts/project_manifest.py` writes the manifest
- `scripts/validate_project.py` checks required gates
- `scripts/orchestrator.py` routes work to the correct subsystem owner
- `scripts/self_update.py` repairs project metadata drift and keeps the seed aligned with the repo state

## Quick start

1. Define the core contract.
2. Define module boundaries.
3. Register adapters and plugins through the registry.
4. Add subsystem-specific tests.
5. Validate each milestone via integration tests.

This repository is intended as a reusable seed for a new project.
