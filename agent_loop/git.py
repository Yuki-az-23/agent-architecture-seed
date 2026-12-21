"""Git steps that keep the working tree clean between tasks and never lose an agent's work."""

from __future__ import annotations

import subprocess
from pathlib import Path

NOT_LOOP = (".", ":(exclude).loop")


class GitError(Exception):
    pass


class Git:
    def __init__(self, root: Path):
        self.root = root

    def __call__(self, *args: str) -> bytes:
        done = subprocess.run(["git", *args], cwd=self.root, capture_output=True)
        if done.returncode:
            raise GitError((done.stderr + done.stdout).decode(errors="replace").strip())
        return done.stdout

    def branch(self) -> str:
        return self("branch", "--show-current").decode().strip()

    def unsaved(self) -> str:
        return self("status", "--porcelain", "--", *NOT_LOOP).decode(errors="replace").rstrip()

    def head(self) -> str:
        return self("rev-parse", "HEAD").decode().strip()

    def stage(self, start: str) -> None:
        """Stage all work since `start`, also when an agent committed some of it."""
        self("reset", "-q", "--soft", start)
        self("add", "-A", "--", *NOT_LOOP)

    def changed(self, paths: list[str]) -> list[str]:
        if not paths:
            return []
        listed = self("diff", "--cached", "--name-only", "--no-renames", "-z", "HEAD", "--", *paths)
        return [name for name in listed.decode(errors="replace").split("\0") if name]

    def save_patch(self, patch: Path, leave_out: list[str]) -> bool:
        work = self("diff", "--cached", "--binary", "HEAD", "--", ".", *(f":(exclude){path}" for path in leave_out))
        if work:
            patch.parent.mkdir(parents=True, exist_ok=True)
            patch.write_bytes(work)
        return bool(work)

    def apply(self, patch: Path) -> bool:
        try:
            self("apply", "--whitespace=nowarn", str(patch))
        except GitError:
            return False
        return True

    def clean(self) -> None:
        """Back to the last commit. The loop's own files stay as they are."""
        self("reset", "-q")
        self("checkout", "-q", "HEAD", "--", *NOT_LOOP)
        self("clean", "-fdq", "--", *NOT_LOOP)

    def commit(self, message: str, *paths: str) -> None:
        """Commit what is staged together with the loop's own files."""
        self("add", "-A", "--", ".loop", *paths)
        if self("diff", "--cached", "--name-only"):
            self("commit", "-q", "-m", message)
