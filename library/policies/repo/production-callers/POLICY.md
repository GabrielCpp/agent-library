---
name: production-callers
description: "The rule for new code: an agent commit check refuses a commit that adds or leaves code only a test calls."
commit_checks:
  - run: scripts/check_callers.py
    budget: 10
---

## A test is not a caller

Code that no production code calls is dead weight. A test that calls it proves the code
runs. It does not prove anything needs it.

The check refuses a commit that adds a function, a method or a class that only a test
reaches. It refuses a commit that removes the last production caller of a definition and
leaves a test calling it. Delete the code, or wire it to its production caller in the
same commit.

A reference is a name, an attribute, a keyword, an import, an identifier inside a string,
an identifier in a `pyproject.toml`, or an identifier in a backtick span or a fenced
block of a Markdown file. A definition's own lines never count, so recursion is not a
caller. A reference in a test file never counts.

A dunder name, a `pytest_` hook and a definition under a decorator that registers it are
exempt. A method named by `hooks` under `[check-production-callers]` in
`.agent-checks.toml` is exempt when its class inherits from a class outside the repo.

A name that callers outside the repo use goes in backticks in the Markdown that tells
them. That mention counts as a caller.
