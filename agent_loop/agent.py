"""One headless Claude Code call, played by one role with that role's model and tools."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from agent_loop import proc
from agent_loop.roles import Role

INSIDE = "AGENT_LOOP_INSIDE"  # set for every agent, so an agent can't start a loop or answer for a person
ALWAYS_ALLOWED = ("python3 -m agent_loop search *", "python3 -m agent_loop check")


class AgentDown(Exception):
    """Claude Code can't be used at all right now, so trying again would not help."""


@dataclass
class Reply:
    data: dict
    usd: float
    session: str = ""
    error: str = ""


def call(root: Path, role: Role, prompt: str, schema: dict, model: str, usd: float, minutes: float, commands: list[str]) -> Reply:
    allowed = [f"Bash({command})" for command in (*ALWAYS_ALLOWED, *commands)]
    if "WebSearch" in role.tools:
        allowed.append("WebSearch")
    command = [
        "claude", "-p",
        "--model", model,
        "--append-system-prompt", role.prompt,
        "--output-format", "json",
        "--json-schema", json.dumps(schema),
        "--max-budget-usd", f"{usd:.2f}",
        "--permission-mode", "acceptEdits" if role.can_edit else "manual",
        "--setting-sources", "project",
        "--strict-mcp-config",
        "--disallowedTools", "Edit(.loop/**)",  # covers every way to write there, so no agent can leave an answer in a person's name
        "--tools", ",".join(role.tools),
        "--allowedTools", *allowed,
    ]
    try:
        done = proc.run(command, root, minutes, stdin=prompt, env={**os.environ, INSIDE: "1"})
    except FileNotFoundError as error:
        raise AgentDown("Claude Code is not installed: the `claude` command was not found.") from error
    if done.timed_out:
        return Reply({}, usd, error=f"The call was stopped after {minutes} minutes.")
    try:
        reply = json.loads(done.out)
    except ValueError as error:
        raise AgentDown((done.err or done.out).strip()[-1000:] or f"claude ended with exit code {done.code}") from error

    spent, session = reply.get("total_cost_usd") or 0.0, reply.get("session_id", "")
    if str(reply.get("subtype", "")).startswith("error_"):
        return Reply({}, spent, session, error="; ".join(reply.get("errors") or [reply["subtype"]]))
    if reply.get("is_error"):
        raise AgentDown(str(reply.get("result")))
    if not isinstance(reply.get("structured_output"), dict):
        return Reply({}, spent, session, error="The agent ended without an answer.")
    return Reply(reply["structured_output"], spent, session)
