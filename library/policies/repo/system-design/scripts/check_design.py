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


def main() -> int:
    manifest = GUARD / "hook.yml"
    if not manifest.is_file():
        return 0
    command = manifest.read_text(encoding="utf-8").split("command:", 1)[1].splitlines()[0].replace("{dir}", str(GUARD))
    return subprocess.run([*shlex.split(command), "--commit"], check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
