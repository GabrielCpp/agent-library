"""How a hook reads its call and gives its answer."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable

from hookkit.values import as_object, parse_json


def harness(argv: list[str]) -> str:
    """The harness `--harness` names, Claude when it names none."""
    return argv[argv.index("--harness") + 1] if "--harness" in argv[:-1] else "claude"


def answer_stop(verdict: Callable[[dict[str, object]], dict[str, str] | None]) -> int:
    """Answer a Stop call with *verdict*'s decision, and let the turn end on input it cannot read."""
    try:
        call = as_object(parse_json(sys.stdin.read() or "{}"))
        decision = verdict(call) if call else None
    except (OSError, ValueError, TypeError):
        return 0
    if decision is not None:
        print(json.dumps(decision))
    return 0
