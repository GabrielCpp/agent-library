"""Reading a session transcript, one JSON entry per line."""

from __future__ import annotations

from collections.abc import Iterator

from hookkit.values import as_list, as_object, parse_json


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
    if entry.get("type") != "user" or entry.get("isMeta") is True or entry.get("isSidechain") is True:
        return False
    message = as_object(entry.get("message")) or {}
    content = message.get("content")
    if isinstance(content, str):
        return True
    items = as_list(content)
    return bool(items) and not any((as_object(item) or {}).get("type") == "tool_result" for item in items)
