"""Command line for the agent loop. docs/agent-loop.md explains how to use it."""

from __future__ import annotations

import argparse
import fcntl
import os
import signal
import sys

from agent_loop import agent, check, config, search
from agent_loop.git import GitError
from agent_loop.runner import Refused, Runner, notice
from agent_loop.state import State

ROOT = config.ROOT


def parse() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python3 -m agent_loop", description="Plan, build, check and review the milestones.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="run every check and exit with 1 if one fails")
    commands.add_parser("search", help="search the project's own text").add_argument("words", nargs="+")
    commands.add_parser("run", help="work through the milestones").add_argument("--steps", type=int, help="stop after this many steps")
    commands.add_parser("status", help="show every task and what needs a person")
    commands.add_parser("add", help="give the loop a task of your own").add_argument("text")
    answer = commands.add_parser("answer", help="answer a notice, so its task goes on")
    answer.add_argument("task")
    answer.add_argument("text")
    commands.add_parser("retry", help="let a task that needs a person try again as it is").add_argument("task")
    commands.add_parser("drop", help="leave a task out").add_argument("task")
    return parser.parse_args()


def run(steps: int | None) -> int:
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    (ROOT / ".loop").mkdir(exist_ok=True)
    with (ROOT / ".loop" / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("The loop is already running here.") from None
        return Runner(ROOT, say=lambda text: print(text, flush=True)).run(steps)


def status() -> int:
    state = State(ROOT)
    if not state.tasks:
        print("The loop has not run yet. Start it with: python3 -m agent_loop run")
        return 0
    for milestone in config.load(ROOT)["milestones"]:
        for task in state.family(milestone["id"].split("-")[0]):
            owner = f"  [{task.owner}]" if task.owner else ""
            print(f"{'  ' * task.depth}{task.id}  {task.status}  {task.title}{owner}")
    for task in state.tasks.values():
        if task.status == "blocked":
            print("\n" + notice(task))
    unread = len(list(state.inbox.glob("*.json")))
    print(f"\nSpent ${state.spent:.2f} in total." + (f" The next step will read {unread} message(s) from you." if unread else ""))
    return 0


def tell(command: str, task: str = "", text: str = "") -> int:
    state = State(ROOT)
    if command in ("answer", "retry") and (task not in state.tasks or state.tasks[task].status != "blocked"):
        raise Refused(f"{task} is not waiting for a person. See: python3 -m agent_loop status")
    if command == "drop" and (task not in state.tasks or state.tasks[task].closed):
        raise Refused(f"{task} is not an open task. See: python3 -m agent_loop status")
    state.post(do=command, task=task, text=text)
    print("Noted. A running loop reads it before its next step; otherwise start one with: python3 -m agent_loop run")
    return 0


def main() -> int:
    args = parse()
    try:
        if args.command == "check":
            result = check.run(ROOT)
            print(result.report)
            return 0 if result.ok else 1
        if args.command == "search":
            query = " ".join(args.words)
            print("\n\n".join(search.show(chunk, query) for chunk in search.search(ROOT, query)) or "Nothing found. Try other words.")
            return 0
        if args.command == "status":
            return status()
        if os.environ.get(agent.INSIDE):
            raise Refused("Only a person can use this command, because the loop would be steering itself.")
        if args.command == "run":
            return run(args.steps)
        return tell(args.command, getattr(args, "task", ""), getattr(args, "text", ""))
    except (Refused, config.SettingsError, GitError, agent.AgentDown) as problem:
        print(problem)
        return 1
    except KeyboardInterrupt:
        print("Stopped by you. Progress is saved.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
