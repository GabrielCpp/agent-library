"""The goal a session pursues, read from its transcript."""

from __future__ import annotations

import re
from pathlib import Path

from hookkit.values import as_list, as_object, parse_json

GOAL_SKILL = "pursue-goal"
GOAL_COMMAND = f"<command-name>/{GOAL_SKILL}</command-name>"
AGY_GOAL_COMMAND = re.compile(r"(?:^|[\s<\"'`])/pursue-goal\b")
AGY_GOAL_SKILL_PATH = re.compile(r"/pursue-goal/SKILL\.md\b")
GOAL_PATH = re.compile(r"(/[^\s'\"`]+/GOAL\.md)\b")


def _unquote(raw: str) -> str:
    try:
        parsed = parse_json(raw)
        if isinstance(parsed, str):
            return parsed
    except ValueError:
        pass
    return raw


class GoalTrail:
    """Follows a transcript's entries for the pursue-goal skill and the last GOAL.md they name."""

    def __init__(self) -> None:
        self.pursuing = False
        self.named: str | None = None

    def see(self, entry: dict[str, object]) -> None:
        kind = entry.get("type")
        if kind == "USER_INPUT":
            content = entry.get("content")
            if isinstance(content, str):
                self.pursuing = self.pursuing or GOAL_COMMAND in content or bool(AGY_GOAL_COMMAND.search(content))
                if found := GOAL_PATH.findall(content):
                    self.named = found[-1]
            return
        if kind == "PLANNER_RESPONSE":
            for item in as_list(entry.get("tool_calls")):
                call = as_object(item) or {}
                for raw in (as_object(call.get("args")) or {}).values():
                    if not isinstance(raw, str):
                        continue
                    value = _unquote(raw)
                    if AGY_GOAL_SKILL_PATH.search(value):
                        self.pursuing = True
                    if match := GOAL_PATH.search(value):
                        self.named = match.group(1)
            return
        message = as_object(entry.get("message")) or {}
        blocks = message.get("content")
        if isinstance(blocks, str):
            if kind == "user":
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


def sections(text: str, heading: str) -> list[str]:
    """Every body under a `## heading` of *text*, in order."""
    return [
        match.group(1).strip()
        for match in re.finditer(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    ]


def section(text: str, heading: str) -> str | None:
    """The body under the `## heading` of *text*, None when the heading is missing."""
    found = sections(text, heading)
    return found[0] if found else None


def bullets(text: str, heading: str) -> list[str]:
    """The list items under the `## heading` of *text*, in order."""
    found = []
    for line in (section(text, heading) or "").splitlines():
        item = re.match(r"\s*(?:[-*]|\d+[.)])\s+(.*\S)", line)
        if item:
            found.append(item.group(1))
    return found
