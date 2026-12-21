"""Command line for the agent loop."""

from __future__ import annotations

import argparse
import sys

from agent_loop import check, config


def main() -> int:
    parser = argparse.ArgumentParser(prog="python3 -m agent_loop", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="run every check and exit with 1 if one fails")
    parser.parse_args()

    try:
        result = check.run(config.ROOT)
    except config.SettingsError as error:
        print(error)
        return 1
    print(result.report)
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
