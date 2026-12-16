#!/usr/bin/env python3
"""Refuse a commit whose code leaves the system design.

The judgement is `guard/design_guard.py`, run from the repo root in the guard's own uv project.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

GUARD = Path(__file__).resolve().parents[1] / "guard"


def run_guard(script: str, arguments: list[str]) -> int:
    command = ["uv", "run", "--quiet", "--isolated", "--frozen", "--no-dev", "--project", str(GUARD), "python", "-B", str(GUARD / script)]
    return subprocess.run([*command, *arguments], check=False).returncode


if __name__ == "__main__":
    sys.exit(run_guard("design_guard.py", []))
