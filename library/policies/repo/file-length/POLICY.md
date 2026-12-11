---
name: file-length
description: "The rule for a repo that freezes oversized files in `[check-file-length.ceilings]` of `.agent-checks.toml`: an agent commit check refuses a commit that raises a ceiling."
commit_checks:
  - run: scripts/check_ceilings.py
    budget: 2
---

## A file-length ceiling never rises

When a file grows past its ceiling, split the file and never raise the number.

A commit that raises the ceiling of an entry is refused. A commit that adds an entry is
refused unless it drops an entry with a ceiling at least as high. A rename or a split
moves a ceiling that way, by dropping the old entry in the same commit. A lowered or a
deleted entry always passes. A ceiling that is not an integer is refused.
