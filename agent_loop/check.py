"""Run every check in loop.json and give one honest pass or fail."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from agent_loop import config, proc

OUTPUT_LIMIT = 4000


@dataclass
class Result:
    ok: bool
    tests: int
    report: str


def count_tests(output: str) -> int:
    """Tests that really ran: skipped ones prove nothing, so they don't count."""
    ran = sum(int(n) for n in re.findall(r"^Ran (\d+) tests?", output, re.MULTILINE))
    return ran - sum(int(n) for n in re.findall(r"skipped=(\d+)", output))


def run(root: Path) -> Result:
    settings = config.load(root)
    minutes = settings["limits"]["check_minutes"]
    ok, tests, report = True, 0, []
    for name, command in settings["checks"].items():
        try:
            done = proc.run(shlex.split(command), root, minutes)
        except OSError as error:
            done = proc.Done(1, "", str(error))
        output = (done.out + done.err).strip()
        tests += count_tests(output)
        if done.timed_out:
            reason = f"took longer than {minutes} minutes"
        elif done.code:
            reason = f"exit code {done.code}"
        elif "Ran 0 tests" in output:
            reason = "no tests ran"
        else:
            report.append(f"pass  {name}")
            continue
        ok = False
        report.append(f"FAIL  {name}: `{command}` ({reason})\n{output[-OUTPUT_LIMIT:]}")
    report.append(f"{tests} tests ran")
    return Result(ok, tests, "\n".join(report))
