#!/usr/bin/env python3
"""Refuse a commit that leaves the system design.

The judgement is the design guard's, run as `design_guard.py --commit` from the repo root with the
command its `hook.yml` declares. The guard sits beside this policy in the library. A library without
it passes the commit.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

GUARD = Path(__file__).resolve().parents[4] / "hooks" / "design-guard"


def guard_command(script: str) -> list[str] | None:
    manifest = GUARD / "hook.yml"
    if not manifest.is_file():
        return None
    command = manifest.read_text(encoding="utf-8").split("command:", 1)[1].splitlines()[0].replace("{dir}", str(GUARD))
    return shlex.split(command.replace("design_guard.py", script))


def main() -> int:
    command = guard_command("design_guard.py")
    if command is None:
        return 0
    return subprocess.run([*command, "--commit"], check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
