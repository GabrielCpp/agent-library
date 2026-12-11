#!/usr/bin/env python3
"""Refuse a commit that touches the folders of two systems.

The folders come from ``[design-guard]`` in the ``.agent-checks.toml`` the index holds. A
folder maps to a system, the first part of its value. A path under no mapped folder, or under
a ``_vendor`` folder, belongs to no system.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from typing import cast

CONFIG = ".agent-checks.toml"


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


def staged_paths(pathspecs: list[str]) -> list[str]:
    out = _git("diff", "--cached", "--name-only", "--no-renames", "-z", "--", *pathspecs)
    return [path for path in out.decode("utf-8", errors="replace").split("\0") if path]


def system_of(rel: str, folders: dict[str, str]) -> str | None:
    if "_vendor" in rel.split("/"):
        return None
    matches = [folder for folder in folders if rel.startswith(folder + "/")]
    if not matches:
        return None
    return folders[max(matches, key=len)].split("/")[0]


def main(argv: list[str]) -> int:
    mapped = folders()
    if not mapped:
        return 0
    systems: dict[str, list[str]] = {}
    for rel in staged_paths(argv):
        if rel == CONFIG:
            continue
        system = system_of(rel, mapped)
        if system is not None:
            systems.setdefault(system, []).append(rel)
    if len(systems) < 2:
        return 0
    print(f"The commit touches {len(systems)} systems. One commit changes one system:", file=sys.stderr)
    for system in sorted(systems):
        print(f"  {system}:", file=sys.stderr)
        for rel in sorted(systems[system]):
            print(f"    {rel}", file=sys.stderr)
    print("Split it: stage each system's files by path and commit each system on its own.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
