#!/usr/bin/env python3
"""Refuse a commit that raises a file-length ceiling.

The ceilings are the ``[check-file-length.ceilings]`` table of ``.agent-checks.toml``. The check
compares the table in the index with the one at ``$AGENT_CHECKS_BASE``, HEAD by default. A new entry may stand only when the
commit drops an entry at least as high, which is how a rename or a split moves a ceiling.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from typing import cast

CONFIG = ".agent-checks.toml"
BASE_ENV = "AGENT_CHECKS_BASE"


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout


def config_staged(pathspecs: list[str]) -> bool:
    base = os.environ.get(BASE_ENV)
    out = _git("diff", "--cached", "--name-only", "-z", *([base] if base else []), "--", *pathspecs)
    return CONFIG in out.decode("utf-8", errors="replace").split("\0")


def ceilings(ref: str) -> dict[str, object] | None:
    try:
        raw = _git("show", f"{ref}:{CONFIG}")
    except (OSError, subprocess.CalledProcessError):
        return None
    table = cast("dict[str, object]", tomllib.loads(raw.decode("utf-8"))).get("check-file-length")
    if not isinstance(table, dict):
        return None
    entries = cast("dict[str, object]", table).get("ceilings")
    if not isinstance(entries, dict):
        return None
    return cast("dict[str, object]", entries)


def main(argv: list[str]) -> int:
    if not config_staged(argv):
        return 0
    try:
        before = ceilings(os.environ.get(BASE_ENV) or "HEAD")
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return 0
    if before is None:
        return 0
    try:
        after = ceilings("")
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        print(f"The staged {CONFIG} does not parse: {error}", file=sys.stderr)
        return 1
    if after is None:
        return 0
    bad = [path for path, value in after.items() if type(value) is not int]
    if bad:
        print("A file-length ceiling must be an integer:", file=sys.stderr)
        for path in sorted(bad):
            print(f"  {path}: {after[path]!r}", file=sys.stderr)
        return 1
    old = {path: value for path, value in before.items() if type(value) is int}
    new = {path: value for path, value in after.items() if type(value) is int}
    raised = {path: (old[path], new[path]) for path in new if path in old and new[path] > old[path]}
    cover = max((old[path] for path in old if path not in new), default=0)
    uncovered = {path: new[path] for path in new if path not in old and new[path] > cover}
    if not raised and not uncovered:
        return 0
    print("The commit raises a file-length ceiling. A ceiling never rises:", file=sys.stderr)
    for path in sorted(raised):
        print(f"  {path}: {raised[path][0]} -> {raised[path][1]}", file=sys.stderr)
    for path in sorted(uncovered):
        print(f"  {path}: new at {uncovered[path]}, and the commit drops no entry that high", file=sys.stderr)
    print(
        "Split the file under its ceiling. A rename or a split may move a ceiling by dropping the old entry in the same commit.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
