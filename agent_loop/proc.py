"""Run one command with a time limit that also stops everything it started."""

from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Done:
    code: int
    out: str
    err: str
    timed_out: bool = False


def run(command: list[str], cwd: Path, minutes: float, stdin: str = "", env: dict | None = None) -> Done:
    # Git ignores compiled files, so they would keep the folders of undone work alive.
    env = {**(env or os.environ), "PYTHONDONTWRITEBYTECODE": "1"}
    with subprocess.Popen(
        command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace", start_new_session=True,
    ) as process:
        try:
            out, err = process.communicate(stdin, timeout=minutes * 60)
            return Done(process.returncode, out, err)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            out, err = process.communicate()
            return Done(process.returncode, out, err, timed_out=True)
        except KeyboardInterrupt:
            os.killpg(process.pid, signal.SIGKILL)
            raise
