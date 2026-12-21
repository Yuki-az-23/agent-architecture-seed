# Project agents and architecture contract

This repository is a clean architecture seed for a modular project.

## Architecture invariants

- The core contract is stable and should not be rewritten for provider-specific logic.
- Adapters and plugins register through a registry.
- Data, execution, portfolio, and audit concerns remain separate.
- Each milestone is a major architecture step.
- Every subsystem must have its own tests and QA gate.

## Agent roles

- `core-architect`
- `kernel-engineer`
- `data-engineer`
- `execution-engineer`
- `portfolio-reconciler`
- `journal-auditor`
- `adapter-specialist`
- `plugin-specialist`
- `qa-regression`
- `infra-release`
- `docs-maintainer`
- `orchestrator`
- `validator`
- `researcher`

## Platform operations skills

- `argocd` — deploy via GitOps, never direct cluster mutation
- `argo-workflows` — long-running jobs and batch execution
- `forgejo-api` — repo, issue, PR, and release operations via the LAN API
- `forgejo-actions` — CI workflow rules and runner selection
- `forgejo-workflow` — Git push/clone/key and repository conventions

## Operating rules

- Read the project interface contract before making changes.
- Keep subsystem boundaries intact.
- Every task must have a milestone and subsystem label.
- Every implementation requires a verification step.

## Agent loop

`agent_loop/` works through the milestones in `loop.json`. See `docs/agent-loop.md`.

- Run `python3 -m agent_loop check` before finishing any work, because the loop and CI accept work only when it passes.
- Run `python3 -m agent_loop search "a few words"` to find a fact in the code, the docs, the saved papers or earlier lessons.
- Back every architecture change with a research paper in `docs/research/` or a person's decision, because later work is built on it.

## Deliverable expectation

Each task should produce: scope, affected subsystem, milestone, verification plan, and evidence summary.

## Recursive self-update loop

The project uses a lightweight recursive loop to keep its metadata aligned with the working tree:

- `scripts/project_manifest.py` creates the canonical manifest
- `scripts/validate_project.py` confirms required files and gates exist
- `scripts/orchestrator.py` selects the responsible subsystem owner
- `scripts/self_update.py` detects drift and repairs missing project metadata before work continues

This lets the seed self-heal whenever a required task, milestone, validation, or platform skill is absent.
