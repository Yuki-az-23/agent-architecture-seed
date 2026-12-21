"""What the loop remembers between steps and between runs, kept in .loop/."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class Task:
    id: str
    title: str
    detail: str = ""
    done_when: list[str] = field(default_factory=list)
    status: str = "new"  # new, ready, waiting (for its steps), blocked (needs a person), done, dropped
    owner: str = ""
    kind: str = "change"  # or architecture
    needs: list[str] = field(default_factory=list)
    tries: int = 0
    error: str = ""
    advice: list[str] = field(default_factory=list)
    papers: list[str] = field(default_factory=list)
    decision: str = ""
    summary: str = ""
    why: str = ""
    question: str = ""

    @property
    def parent(self) -> str:
        return self.id.rpartition(".")[0]

    @property
    def depth(self) -> int:
        return self.id.count(".")

    @property
    def closed(self) -> bool:
        return self.status in ("done", "dropped")


class State:
    def __init__(self, root: Path):
        self.folder = root / ".loop"
        self.inbox = self.folder / "inbox"
        self.tasks: dict[str, Task] = {}
        self.spent = 0.0
        self.read_disk()

    def read_disk(self) -> None:
        path = self.folder / "state.json"
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.spent = saved["spent_usd"]
            self.tasks = {task["id"]: Task(**task) for task in saved["tasks"]}

    def save(self) -> None:
        self.folder.mkdir(exist_ok=True)
        saved = {"spent_usd": round(self.spent, 4), "tasks": [asdict(task) for task in self.tasks.values()]}
        draft = self.folder / "state.json.new"
        draft.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(draft, self.folder / "state.json")

    def children(self, task: Task) -> list[Task]:
        return [other for other in self.tasks.values() if other.parent == task.id]

    def family(self, root: str) -> list[Task]:
        """A task and everything below it, in the order the plan gave."""
        members = [task for task in self.tasks.values() if f"{task.id}.".startswith(f"{root}.")]
        return sorted(members, key=lambda task: [int(n) for n in task.id.split(".")[1:]])

    def own_evidence(self, task: Task) -> list[str]:
        """Papers and decisions behind this task or behind a task it was split from."""
        found = [*task.papers, *([f"A person decided: {task.decision}"] if task.decision else [])]
        parent = self.tasks.get(task.parent)
        return found + (self.own_evidence(parent) if parent else [])

    def evidence(self, task: Task) -> list[str]:
        """Own evidence, plus what stands behind the earlier steps this task builds on."""
        found = self.own_evidence(task)
        for needed in task.needs:
            found += self.evidence(self.tasks[needed])
        return list(dict.fromkeys(found))

    def patch(self, task: Task) -> Path:
        return self.folder / "patches" / f"{task.id}.patch"

    def log(self, **event) -> None:
        self.folder.mkdir(exist_ok=True)
        line = json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **event}, ensure_ascii=False)
        with (self.folder / "journal.jsonl").open("a", encoding="utf-8") as journal:
            journal.write(line + "\n")

    def remember(self, lesson: str) -> None:
        path = self.folder / "lessons.md"
        heading = "" if path.exists() else "# Lessons from earlier tasks\n\n"
        with path.open("a", encoding="utf-8") as lessons:
            lessons.write(f"{heading}- {lesson}\n")

    def post(self, **message) -> None:
        """Leave a message for the loop. It has its own file, so it is safe while a run is going on."""
        self.inbox.mkdir(parents=True, exist_ok=True)
        draft = self.inbox / f"{time.time_ns()}.new"
        draft.write_text(json.dumps(message, ensure_ascii=False), encoding="utf-8")
        os.replace(draft, draft.with_suffix(".json"))

    def take_messages(self) -> list[dict]:
        messages = []
        for path in sorted(self.inbox.glob("*.json")):
            messages.append(json.loads(path.read_text(encoding="utf-8")))
            path.unlink()
        return messages
