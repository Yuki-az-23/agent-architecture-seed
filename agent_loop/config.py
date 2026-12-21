"""Settings from loop.json, the file a person edits to steer the loop."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("milestones", "checks", "guarded", "architecture", "commands", "last_try_model", "notify_command", "limits")
LIMITS = (
    "tries_per_task", "split_depth", "research_rounds", "check_minutes",
    "call_minutes", "call_usd", "run_minutes", "run_usd",
)


class SettingsError(Exception):
    pass


def load(root: Path = ROOT) -> dict:
    try:
        settings = json.loads((root / "loop.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SettingsError(f"loop.json can't be read: {error}") from error
    missing = [key for key in KEYS if key not in settings]
    missing += [f"limits.{key}" for key in LIMITS if key not in settings.get("limits", {})]
    if missing:
        raise SettingsError(f"loop.json is missing: {', '.join(missing)}")
    names = [milestone["id"].split("-")[0] for milestone in settings["milestones"] or []]
    if len(set(names)) < len(names):
        raise SettingsError("loop.json: the part of each milestone id before the first '-' has to be unique")
    return settings
