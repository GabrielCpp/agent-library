#!/usr/bin/env python3
"""Refuse a commit that touches the folders of two systems.

The folders come from ``[design-guard]`` in the ``.agent-checks.toml`` the index holds. A
folder maps to a system, the first part of its value. A path under no mapped folder, or under
a ``_vendor`` folder, belongs to no system. It judges the staged files against HEAD, and each
commit since ``$AGENT_CHECKS_BASE`` on its own.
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


def folders() -> dict[str, str]:
    try:
        raw = _git("show", f":{CONFIG}")
    except (OSError, subprocess.CalledProcessError):
        return {}
    table = tomllib.loads(raw.decode("utf-8")).get("design-guard")
    if not isinstance(table, dict):
        return {}
    entries = cast("dict[str, object]", table)
    return {key.strip("/"): value for key, value in entries.items() if isinstance(value, str)}


def _paths(out: bytes) -> list[str]:
    return [path for path in out.decode("utf-8", errors="replace").split("\0") if path]


def changes(pathspecs: list[str]) -> list[tuple[str, list[str]]]:
    """The paths of each commit since the base, then the staged ones, each under the name a refusal gives it."""
    found: list[tuple[str, list[str]]] = []
    base = os.environ.get(BASE_ENV)
    if base:
        for commit in _git("rev-list", "--reverse", "--no-merges", f"{base}..HEAD").decode().split():
            listed = _git("diff-tree", "--root", "--no-commit-id", "--name-only", "--no-renames", "-r", "-z", commit, "--", *pathspecs)
            found.append((f"Commit {commit[:12]}", _paths(listed)))
    found.append(("The commit", _paths(_git("diff", "--cached", "--name-only", "--no-renames", "-z", "--", *pathspecs))))
    return found


def system_of(rel: str, folders: dict[str, str]) -> str | None:
    if "_vendor" in rel.split("/"):
        return None
    matches = [folder for folder in folders if rel.startswith(folder + "/")]
    if not matches:
        return None
    return folders[max(matches, key=len)].split("/")[0]


def refused(change: str, paths: list[str], mapped: dict[str, str]) -> bool:
    systems: dict[str, list[str]] = {}
    for rel in paths:
        if rel == CONFIG:
            continue
        system = system_of(rel, mapped)
        if system is not None:
            systems.setdefault(system, []).append(rel)
    if len(systems) < 2:
        return False
    print(f"{change} touches {len(systems)} systems. One commit changes one system:", file=sys.stderr)
    for system in sorted(systems):
        print(f"  {system}:", file=sys.stderr)
        for rel in sorted(systems[system]):
            print(f"    {rel}", file=sys.stderr)
    return True


def main(argv: list[str]) -> int:
    mapped = folders()
    if not mapped:
        return 0
    verdicts = [refused(change, paths, mapped) for change, paths in changes(argv)]
    if not any(verdicts):
        return 0
    print("Split it: stage each system's files by path and commit each system on its own.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
