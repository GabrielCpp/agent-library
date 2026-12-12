"""The goal a session pursues, read from its transcript."""

from __future__ import annotations

import re
from pathlib import Path

from hookkit.values import as_list, as_object

GOAL_SKILL = "pursue-goal"
GOAL_COMMAND = f"<command-name>/{GOAL_SKILL}</command-name>"
GOAL_PATH = re.compile(r"(/[^\s'\"`]+/GOAL\.md)\b")


class GoalTrail:
    """Follows a transcript's entries for the pursue-goal skill and the last GOAL.md they name."""

    def __init__(self) -> None:
        self.pursuing = False
        self.named: str | None = None

    def see(self, entry: dict[str, object]) -> None:
        message = as_object(entry.get("message")) or {}
        blocks = message.get("content")
        if isinstance(blocks, str):
            if entry.get("type") == "user":
                self.pursuing = self.pursuing or GOAL_COMMAND in blocks
                self.named = (found := GOAL_PATH.findall(blocks)) and found[-1] or self.named
            return
        for item in as_list(blocks):
            block = as_object(item) or {}
            if block.get("type") != "tool_use":
                continue
            given = as_object(block.get("input")) or {}
            if block.get("name") == "Skill" and given.get("skill") == GOAL_SKILL:
                self.pursuing = True
            for value in given.values():
                if isinstance(value, str) and (match := GOAL_PATH.search(value)):
                    self.named = match.group(1)

    @property
    def path(self) -> Path | None:
        """The goal file, when the session pursues a goal and the file it named exists."""
        path = Path(self.named) if self.pursuing and self.named else None
        return path if path and path.is_file() else None


def section(text: str, heading: str) -> str | None:
    """The body under the `## heading` of *text*, None when the heading is missing."""
    match = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    return match.group(1).strip() if match else None


def bullets(text: str, heading: str) -> list[str]:
    """The list items under the `## heading` of *text*, in order."""
    found = []
    for line in (section(text, heading) or "").splitlines():
        item = re.match(r"\s*(?:[-*]|\d+[.)])\s+(.*\S)", line)
        if item:
            found.append(item.group(1))
    return found
