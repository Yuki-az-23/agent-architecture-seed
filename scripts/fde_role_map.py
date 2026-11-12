#!/usr/bin/env python3
"""Validate and render the Forward Deployed Engineer role and skill map.

The data lives in ``docs/fde/role-skill-map.json``. It maps every node of the
roadmap.sh Forward Deployed Engineer roadmap to skills, responsibilities, FDE
tiers, entry backgrounds, and the agent roles of this repository.

Usage:
    python scripts/fde_role_map.py            # rewrite docs/fde/README.md
    python scripts/fde_role_map.py --check    # validate data, fail on drift

All counts and node lists in the rendered document are computed here from the
node data, so they cannot disagree with it.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "docs" / "fde" / "role-skill-map.json"
DOC = ROOT / "docs" / "fde" / "README.md"

TIERS = [
    ("ai_lab", "AI lab"),
    ("enterprise_software", "Enterprise software"),
    ("consulting", "Consulting"),
]
BACKGROUNDS = [
    ("software_engineer", "Software engineer"),
    ("consultant", "Consultant"),
    ("product_manager", "Product manager"),
]
LEVELS = ("core", "important", "situational")
FITS = ("direct", "partial", "gap", "not-applicable")
PHASES = ("discovery", "design", "implementation", "verification", "review", "done")
MILESTONES = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "cross-cutting")
PLATFORM_SKILLS = ("argocd", "argo-workflows", "forgejo-api", "forgejo-actions", "forgejo-workflow")
NODE_FIELDS = (
    "id", "label", "type", "section", "url", "skill_summary", "skills",
    "responsibilities", "evidence", "tier_ai_lab", "tier_enterprise_software",
    "tier_consulting", "gap_for_backgrounds", "engagement_phases",
    "primary_agent", "supporting_agents", "agent_fit", "fit_rationale",
    "proposed_owner_if_gap", "project_label", "milestone", "platform_skills",
)
ROLE_GROUPS = ("tier_profiles", "background_transition_plans", "agent_charters", "proposed_roles")


def load(path: Path = DATA) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def repo_agents(root: Path = ROOT) -> List[str]:
    """Agent names defined as files under .claude/agents/."""
    return sorted(p.stem for p in (root / ".claude" / "agents").glob("*.md") if p.stem != "README")


def project_labels(root: Path = ROOT) -> List[str]:
    text = (root / "docs" / "task-taxonomy.md").read_text(encoding="utf-8")
    return sorted({w.strip("`") for w in text.split() if w.strip("`").startswith("project:")})


def validate(data: dict, root: Path = ROOT) -> List[str]:
    """Return a list of problems. An empty list means the map is consistent."""
    errors: List[str] = []
    agents = set(repo_agents(root))
    labels = set(project_labels(root))
    nodes = data.get("nodes", [])
    sections = {s["key"] for s in data.get("sections", [])}
    ids = [n.get("id") for n in nodes]

    if len(ids) != len(set(ids)):
        errors.append("duplicate node ids")
    expected = data.get("source", {}).get("node_ids", [])
    if sorted(expected) != sorted(ids):
        missing = sorted(set(expected) - set(ids))
        extra = sorted(set(ids) - set(expected))
        errors.append(f"node coverage mismatch: missing={missing} extra={extra}")

    for n in nodes:
        where = f"{n.get('label')} ({n.get('id')})"
        for field in NODE_FIELDS:
            if field not in n:
                errors.append(f"{where}: missing field {field}")
        if any(f not in n for f in NODE_FIELDS):
            continue
        if n["section"] not in sections:
            errors.append(f"{where}: unknown section {n['section']}")
        for key, _ in TIERS:
            if n[f"tier_{key}"] not in LEVELS:
                errors.append(f"{where}: bad tier rating for {key}")
        if n["agent_fit"] not in FITS:
            errors.append(f"{where}: bad agent_fit {n['agent_fit']}")
        if n["primary_agent"] not in agents:
            errors.append(f"{where}: primary agent {n['primary_agent']} is not defined in .claude/agents")
        for a in n["supporting_agents"]:
            if a not in agents:
                errors.append(f"{where}: supporting agent {a} is not defined in .claude/agents")
        if n["primary_agent"] in n["supporting_agents"]:
            errors.append(f"{where}: primary agent also listed as supporting")
        if (n["agent_fit"] == "gap") != bool(n["proposed_owner_if_gap"]):
            errors.append(f"{where}: proposed owner must be set exactly when agent_fit is gap")
        if n["project_label"] not in labels:
            errors.append(f"{where}: project label {n['project_label']} is not in docs/task-taxonomy.md")
        if n["milestone"] not in MILESTONES:
            errors.append(f"{where}: bad milestone {n['milestone']}")
        for p in n["engagement_phases"]:
            if p not in PHASES:
                errors.append(f"{where}: bad phase {p}")
        for s in n["platform_skills"]:
            if s not in PLATFORM_SKILLS or not (root / ".claude" / "skills" / s / "SKILL.md").exists():
                errors.append(f"{where}: platform skill {s} does not exist")
        for b in n["gap_for_backgrounds"]:
            if b not in dict(BACKGROUNDS):
                errors.append(f"{where}: bad background {b}")
        if not n["skills"] or not n["responsibilities"]:
            errors.append(f"{where}: skills and responsibilities must not be empty")

    roles = data.get("roles", {})
    proposed = {n["proposed_owner_if_gap"] for n in nodes if n.get("proposed_owner_if_gap")}
    want = {
        "tier_profiles": {k for k, _ in TIERS},
        "background_transition_plans": {k for k, _ in BACKGROUNDS},
        "agent_charters": agents,
        "proposed_roles": proposed,
    }
    for group, names in want.items():
        got = {r.get("role") for r in roles.get(group, [])}
        if got != names:
            errors.append(f"roles.{group}: expected {sorted(names)}, got {sorted(x or '' for x in got)}")
    if proposed & agents:
        errors.append(f"proposed roles already exist as agents: {sorted(proposed & agents)}")

    idset = set(ids)
    staged = set()
    for stage in roles.get("engagement_raci", []):
        for i in stage.get("roadmap_node_ids", []):
            if i not in idset:
                errors.append(f"RACI stage {stage.get('stage')}: unknown node id {i}")
            staged.add(i)
    unstaged = [n["label"] for n in nodes if n.get("agent_fit") != "not-applicable" and n["id"] not in staged]
    if roles.get("engagement_raci") and unstaged:
        errors.append(f"nodes not exercised in any RACI stage: {unstaged}")
    return errors


# --- rendering -------------------------------------------------------------

def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _bullets(items: List[str]) -> str:
    return "<br>".join(f"• {_cell(i)}" for i in items)


def _node_link(n: dict) -> str:
    return f"[{_cell(n['label'])}]({n['url']})"


def _names(nodes: List[dict]) -> str:
    return ", ".join(n["label"] for n in nodes) if nodes else "none"


def _charter(role: dict, title: str) -> List[str]:
    out = [f"### {title}", "", role["mission"], "", "Responsibilities:", ""]
    out += [f"- {r}" for r in role["responsibilities"]]
    out += ["", "Must-have skills: " + "; ".join(role["must_have_skills"]) + "."]
    if role.get("hands_off_to"):
        out += ["", "Hands off to: " + ", ".join(role["hands_off_to"]) + "."]
    if role.get("notes"):
        out += ["", f"Notes: {role['notes']}"]
    return out + [""]


def render(data: dict, root: Path = ROOT) -> str:
    nodes: List[dict] = data["nodes"]
    roles: Dict[str, list] = data["roles"]
    src = data["source"]
    agents = repo_agents(root)
    scored = [n for n in nodes if n["agent_fit"] != "not-applicable"]
    fit = Counter(n["agent_fit"] for n in nodes)
    L: List[str] = []
    add = L.append

    add("# Forward Deployed Engineer: role and skill map")
    add("")
    add("<!-- Generated by scripts/fde_role_map.py from docs/fde/role-skill-map.json. Do not edit by hand. -->")
    add("")
    add(f"This document maps every node of the [roadmap.sh {src['title']} roadmap]({src['url']}) "
        "to the skills it names, the responsibilities it implies, and the roles that carry them.")
    add("")
    add(f"- Source: {src['url']} ({len(nodes)} topic and subtopic nodes, roadmap last updated {src['roadmap_updated_at'][:10]}, retrieved {src['retrieved']}).")
    add("- Data: [role-skill-map.json](role-skill-map.json). Edit the data, then run `python scripts/fde_role_map.py`.")
    add("- Check: `python scripts/fde_role_map.py --check` fails if a roadmap node is unmapped, a role does not exist, or this file is stale.")
    add("")
    add("## How to read this map")
    add("")
    add("Each roadmap node is mapped along three role dimensions:")
    add("")
    add("1. **FDE tier.** The roadmap describes three job-market tiers: AI lab, enterprise software, and consulting. "
        "Each node is rated core, important, or situational for each tier.")
    add("2. **Entry background.** The roadmap names three backgrounds that move into the role: software engineer, consultant, and product manager. "
        "Each node lists the backgrounds that usually must learn it from scratch.")
    add("3. **Repository agent.** Each node has one primary agent from `.claude/agents/`, supporting agents, and a fit rating.")
    add("")
    add("Fit ratings:")
    add("")
    add("- `direct`: the agent's written definition covers the skill.")
    add("- `partial`: the skill is adjacent to the agent's definition.")
    add("- `gap`: no agent owns the skill. The node is parked on the closest agent, and a new role is proposed.")
    add("- `not-applicable`: career guidance for the learner, not an engagement duty.")
    add("")
    add("**What comes from the roadmap and what does not.** The node list, the skills, and the evidence column come from the roadmap text. "
        "The tier ratings and background flags are this mapping's inference from two roadmap paragraphs (FDE Tiers and From X to FDE); "
        "the roadmap gives no per-node ratings. The agent ownership, fit ratings, proposed roles, and the engagement RACI are this mapping's judgement.")
    add("")

    add("## Coverage summary")
    add("")
    add(f"Of {len(nodes)} roadmap nodes, {fit['direct']} are a direct fit for an existing agent, {fit['partial']} are a partial fit, "
        f"{fit['gap']} are gaps, and {fit['not-applicable']} are career guidance.")
    add("")
    add("| Agent | Owns (direct) | Owns (partial) | Parked (gap) | Supports |")
    add("|---|---|---|---|---|")
    for a in agents:
        mine = [n for n in scored if n["primary_agent"] == a]
        c = Counter(n["agent_fit"] for n in mine)
        sup = sum(1 for n in scored if a in n["supporting_agents"])
        add(f"| `{a}` | {c['direct']} | {c['partial']} | {c['gap']} | {sup} |")
    add("")
    add("| Proposed role | Gap nodes it would take over | Currently parked on |")
    add("|---|---|---|")
    for p, count in Counter(n["proposed_owner_if_gap"] for n in nodes if n["proposed_owner_if_gap"]).most_common():
        parked = Counter(n["primary_agent"] for n in nodes if n["proposed_owner_if_gap"] == p)
        add(f"| `{p}` | {count} | " + ", ".join(f"`{a}` ({k})" for a, k in parked.most_common()) + " |")
    add("")
    add("| FDE tier | Core | Important | Situational | Core nodes that are gaps |")
    add("|---|---|---|---|---|")
    for key, title in TIERS:
        c = Counter(n[f"tier_{key}"] for n in nodes)
        gaps = sum(1 for n in nodes if n[f"tier_{key}"] == "core" and n["agent_fit"] == "gap")
        add(f"| {title} | {c['core']} | {c['important']} | {c['situational']} | {gaps} |")
    add("")
    add("| Entry background | Nodes to learn from scratch |")
    add("|---|---|")
    for key, title in BACKGROUNDS:
        add(f"| {title} | {sum(1 for n in nodes if key in n['gap_for_backgrounds'])} |")
    add("")

    add("## Key findings")
    add("")
    for f in roles["key_findings"]:
        add(f"- {f}")
    add("")

    add("## Engagement lifecycle and RACI")
    add("")
    add("R = responsible, A = accountable, C = consulted, I = informed. Roles marked `(proposed)` do not exist in the agent registry yet.")
    add("")
    by_id = {n["id"]: n for n in nodes}
    for s in roles["engagement_raci"]:
        add(f"### {s['stage']}")
        add("")
        add(s["description"])
        add("")
        add(f"- **R:** {', '.join(s['responsible'])}")
        add(f"- **A:** {s['accountable']}")
        add(f"- **C:** {', '.join(s['consulted']) or 'none'}")
        add(f"- **I:** {', '.join(s['informed']) or 'none'}")
        add(f"- **Roadmap nodes:** {_names([by_id[i] for i in s['roadmap_node_ids']])}")
        add(f"- **Exit gate:** {s['exit_gate']}")
        add("")

    add("## Roles: existing repository agents")
    add("")
    charters = {r["role"]: r for r in roles["agent_charters"]}
    for a in agents:
        L.extend(_charter(charters[a], f"`{a}`"))
        mine = [n for n in scored if n["primary_agent"] == a]
        add(f"- Owns: {_names([n for n in mine if n['agent_fit'] != 'gap'])}.")
        parked: Dict[str, List[dict]] = {}
        for n in mine:
            if n["agent_fit"] == "gap":
                parked.setdefault(n["proposed_owner_if_gap"], []).append(n)
        for p, ns in parked.items():
            add(f"- Parked until `{p}` exists: {_names(ns)}.")
        add("")

    add("## Roles: proposed new agents")
    add("")
    add("These roles are proposals. Nothing in the agent registry changes until they are accepted.")
    add("")
    for r in roles["proposed_roles"]:
        L.extend(_charter(r, f"`{r['role']}` (proposed)"))
        add(f"- Would take over: {_names([n for n in nodes if n['proposed_owner_if_gap'] == r['role']])}.")
        add("")

    add("## Roles: FDE tiers")
    add("")
    titles = dict(TIERS)
    for r in roles["tier_profiles"]:
        L.extend(_charter(r, f"{titles[r['role']]} FDE"))
        add(f"- Rated core by this mapping: {_names([n for n in nodes if n['tier_' + r['role']] == 'core'])}.")
        add("")

    add("## Roles: entry backgrounds")
    add("")
    titles = dict(BACKGROUNDS)
    for r in roles["background_transition_plans"]:
        L.extend(_charter(r, f"From {titles[r['role']].lower()} to FDE"))
        add(f"- Flagged to learn from scratch: {_names([n for n in nodes if r['role'] in n['gap_for_backgrounds']])}.")
        add("")

    add("## Full node map")
    add("")
    add("Tier column: AI lab / enterprise software / consulting, each C (core), I (important), or S (situational). "
        "The JSON data also holds the evidence, fit rationale, phases, project label, and platform skills for every node.")
    add("")
    for sec in data["sections"]:
        add(f"### {sec['title']}")
        add("")
        add("| Node | Skills | Responsibilities | Tier | Owner | Fit | Milestone |")
        add("|---|---|---|---|---|---|---|")
        for n in nodes:
            if n["section"] != sec["key"]:
                continue
            tier = " / ".join(n[f"tier_{k}"][0].upper() for k, _ in TIERS)
            owner = f"`{n['primary_agent']}`"
            if n["supporting_agents"]:
                owner += "<br>with " + ", ".join(f"`{a}`" for a in n["supporting_agents"])
            fit_cell = n["agent_fit"]
            if n["proposed_owner_if_gap"]:
                fit_cell += f"<br>→ `{n['proposed_owner_if_gap']}`"
            add(f"| {_node_link(n)}<br>{_cell(n['skill_summary'])} | {_bullets(n['skills'])} | {_bullets(n['responsibilities'])} "
                f"| {tier} | {owner} | {fit_cell} | {n['milestone']} |")
        add("")
    return "\n".join(L).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate and render the FDE role and skill map.")
    parser.add_argument("--check", action="store_true", help="Validate the data and fail if docs/fde/README.md is stale.")
    args = parser.parse_args()

    data = load()
    errors = validate(data)
    if errors:
        print(json.dumps({"status": "fail", "errors": errors}, indent=2))
        return 1
    text = render(data)
    if args.check:
        stale = not DOC.exists() or DOC.read_text(encoding="utf-8") != text
        print(json.dumps({"status": "fail" if stale else "pass", "nodes": len(data["nodes"]), "stale_doc": stale}, indent=2))
        return 1 if stale else 0
    DOC.write_text(text, encoding="utf-8")
    print(f"wrote {DOC.relative_to(ROOT)} ({len(data['nodes'])} nodes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
