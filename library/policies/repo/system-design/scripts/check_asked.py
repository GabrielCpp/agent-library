#!/usr/bin/env python3
"""Refuse a commit that adds a parameter or a field that no page of the system design asks for.

The judgement is `guard/asked.py`, run from the repo root in the guard's own uv project.
"""

from __future__ import annotations

import sys

from check_design import run_guard

if __name__ == "__main__":
    sys.exit(run_guard("asked.py", sys.argv[1:]))
