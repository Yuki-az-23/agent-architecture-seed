"""Read the roles in .claude/agents/, which say who does what with which model and tools."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MODELS = ("haiku", "sonnet", "opus", "fable")  # weakest to strongest
NEEDED = ("orchestrator", "validator", "researcher")  # the loop itself calls these
TOOLS = ("Read", "Grep", "Glob", "Edit", "Write", "Bash", "WebSearch", "WebFetch")


@dataclass(frozen=True)
class Role:
    name: str
    description: str
    model: str
    tools: tuple[str, ...]
    prompt: str

    @property
    def can_edit(self) -> bool:
        return "Edit" in self.tools


def files(root: Path) -> list[Path]:
    return sorted(p for p in (root / ".claude" / "agents").glob("*.md") if p.stem != "README")


def read(path: Path) -> Role:
    head, _, body = path.read_text(encoding="utf-8").removeprefix("---\n").partition("\n---\n")
    fields = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
    return Role(
        name=fields.get("name", ""),
        description=fields.get("description", ""),
        model=fields.get("model", ""),
        tools=tuple(t.strip() for t in fields.get("tools", "").split(",") if t.strip()),
        prompt=body.strip(),
    )


def load(root: Path) -> dict[str, Role]:
    return {role.name: role for role in map(read, files(root))}


def problems(root: Path) -> list[str]:
    names = [path.stem for path in files(root)]
    found = [f".claude/agents/{name}.md: is missing, and the loop needs it" for name in NEEDED if name not in names]
    for path in files(root):
        role = read(path)
        where = path.relative_to(root)
        if role.name != path.stem:
            found.append(f"{where}: name is '{role.name}', expected '{path.stem}'")
        if not role.description or not role.prompt:
            found.append(f"{where}: needs a description and a body")
        if role.model not in MODELS:
            found.append(f"{where}: model is '{role.model}', expected one of {', '.join(MODELS)}")
        if not role.tools or set(role.tools) - set(TOOLS):
            found.append(f"{where}: tools must be chosen from {', '.join(TOOLS)}")
    return found
