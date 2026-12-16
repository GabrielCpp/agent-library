#!/usr/bin/env python3
"""Refuse a commit of system design pages that adds a defect to their tree.

The judgement is `guard/page_guard.py`, run from the repo root in the guard's own uv project.
"""

from __future__ import annotations

import sys

from check_design import run_guard

if __name__ == "__main__":
    sys.exit(run_guard("page_guard.py", sys.argv[1:]))
