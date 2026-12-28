"""Reading a session transcript, one JSON entry per line."""

from __future__ import annotations

from collections.abc import Iterator
from typing import cast

from hookkit.values import as_list, as_object, parse_json

SYNTHETIC_PREFIXES = (
    "<task-notification>",
    "<system-reminder>",
    "<bash-stdout>",
    "<bash-stderr>",
    "<local-command-stdout>",
    "<local-command-stderr>",
    "<local-command-caveat>",
    "[Request interrupted by user",
    "This session is being continued from a previous conversation",
)


def _is_synthetic_text(text: str) -> bool:
    return text.lstrip().startswith(SYNTHETIC_PREFIXES)


def entries(transcript: object) -> Iterator[tuple[str, dict[str, object]]]:
    """Each entry of the main session with its raw line, nothing when the file cannot be read."""
    if not isinstance(transcript, str) or not transcript:
        return
    try:
        with open(transcript, encoding="utf-8", errors="ignore") as lines:
            for line in lines:
                try:
                    entry = as_object(parse_json(line))
                except ValueError:
                    continue
                if entry is not None and entry.get("isSidechain") is not True:
                    yield line, entry
    except OSError:
        return


def is_human_prompt(entry: dict[str, object]) -> bool:
    """True for a prompt a person typed, never a tool result or a harness note."""
    if entry.get("source") == "USER_EXPLICIT" and entry.get("type") == "USER_INPUT":
        return True
    origin = as_object(entry.get("origin"))
    if (
        entry.get("type") != "user"
        or entry.get("isMeta") is True
        or entry.get("isSidechain") is True
        or entry.get("isCompactSummary") is True
        or entry.get("isVisibleInTranscriptOnly") is True
        or entry.get("promptSource") == "system"
        or (origin is not None and origin.get("kind") not in (None, "human"))
    ):
        return False
    message = as_object(entry.get("message")) or {}
    content = message.get("content")
    if isinstance(content, str):
        return not _is_synthetic_text(content)
    items = as_list(content)
    if not items or any((as_object(item) or {}).get("type") == "tool_result" for item in items):
        return False
    text_blocks = [
        cast("str", block["text"])
        for item in items
        if (block := as_object(item)) is not None
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ]
    return not (text_blocks and len(text_blocks) == len(items) and all(_is_synthetic_text(t) for t in text_blocks))
