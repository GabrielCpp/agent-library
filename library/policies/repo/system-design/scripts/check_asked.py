#!/usr/bin/env python3
"""Refuse a commit that adds a parameter or a field that no page of the system design asks for.

The judgement is the design guard's `asked.py`, started with the command its `hook.yml` declares. A
library without the guard passes the commit.
"""

from __future__ import annotations

import subprocess
import sys

from check_design import guard_command


def main() -> int:
    command = guard_command("asked.py")
    if command is None:
        return 0
    return subprocess.run([*command, *sys.argv[1:]], check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
