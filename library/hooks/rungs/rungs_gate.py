#!/usr/bin/env python3
"""Refuse a costly run while something it depends on is known not to work.

The gate reads one PreToolUse call on stdin and the `rungs.toml` of the repo the call runs in.
`hookkit.rungs` describes that file. A shell command that a rung names under ``before`` runs only
when that rung and every rung below it hold. The gate runs the checks itself, so nothing the agent
writes about the result counts. A refusal shows one failing case and says to trace it.

The operator owns `rungs.toml` and the files it lists under ``owned``. The gate refuses to change
them once they exist. It reads the shell command as text, so a script that hides the run or the
write gets past it. ``RUNGS_OFF=1`` in the environment of the harness disables the gate. A repo with
no `rungs.toml`, and any failure of the gate itself, lets the call through.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from hookkit import rungs
from hookkit.values import as_object, parse_json

PARTS = re.compile(r"&&|\|\||[;|\n]")
READERS = re.compile(
    r"^\s*(?:grep|egrep|rg|cat|head|tail|less|sed\s+-n|ls|find|wc|echo|printf|awk|git)\b"
)
WRITERS = re.compile(r"(?:^|[\s;&|])(?:rm|mv|cp|tee|truncate|ln|sed\s+(?:\S+\s+)*-i|git\s+(?:checkout|restore|rm|mv))\b|>")
OWNED = (
    "{path} belongs to the operator, because it decides whether the work holds. Leave it as it is and "
    "make the product pass. If the check itself is wrong, say so in your final message with the one "
    "case that shows it."
)


def refusal(call: dict[str, object]) -> str | None:
    if os.environ.get("RUNGS_OFF") == "1":
        return None
    given = as_object(call.get("tool_input")) or {}
    cwd = call.get("cwd")
    target = given.get("file_path")
    if isinstance(target, str):
        path = Path(str(cwd or "/"), target).resolve()
        ladder = rungs.find(str(path.parent))
        if ladder and path.exists() and path in {owned.resolve() for owned in ladder.owned}:
            return OWNED.format(path=path.name)
        return None
    command = given.get("command")
    ladder = rungs.find(cwd)
    if ladder is None or not isinstance(command, str):
        return None
    for part in PARTS.split(command):
        for owned in ladder.owned:
            if owned.name in part and owned.exists() and WRITERS.search(part):
                return OWNED.format(path=owned.name)
    active = "\n".join(part for part in PARTS.split(command) if not READERS.match(part))
    needed = rungs.up_to(ladder, active)
    failure = rungs.failing(ladder, needed) if needed else None
    return f"Refused, because the run cannot teach anything yet. {failure.message()}" if failure else None


def main() -> int:
    try:
        call = as_object(parse_json(sys.stdin.read() or "{}"))
        reason = refusal(call) if call else None
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return 0
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
