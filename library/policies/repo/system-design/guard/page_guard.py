#!/usr/bin/env python3
"""Refuse a commit of system design pages that adds a defect to their tree.

A tree is the folder `systems/` beside service books, under `services/`. The check reads each tree
as HEAD holds it and as the commit leaves it, and refuses every finding of `design_tree.py` that
only the second one has. So a page another session left unstaged never refuses this commit, and
neither does a defect HEAD already held. A page the commit deletes is judged by the links it breaks.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from design_guard import LINE_NUMBER, base, unpack_head
from design_tree import parse_tree

PAGE = re.compile(r"((?:.*/)?services/(?:[^/]+/)?systems)/.+\.md")


def _git(top: str, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", top, *args], capture_output=True, check=False)


def staged_pages(top: str, pathspecs: list[str]) -> dict[str, list[str]]:
    done = _git(top, "diff", "--cached", "--name-only", "--no-renames", "-z", base(), "--", *pathspecs)
    if done.returncode != 0:
        done = _git(top, "diff", "--cached", "--name-only", "--no-renames", "-z", "--", *pathspecs)
    trees: dict[str, list[str]] = {}
    for rel in done.stdout.decode("utf-8", errors="replace").split("\0"):
        page = PAGE.fullmatch(rel)
        if page is not None:
            trees.setdefault(page.group(1), []).append(rel)
    return trees


def added_findings(top: str, folder: str, pages: list[str]) -> list[str]:
    with tempfile.TemporaryDirectory() as held:
        root = Path(held)
        unpack_head(top, [folder], root)
        before = Counter(LINE_NUMBER.sub("", f) for f in parse_tree(root / folder).findings)
        for rel in pages:
            staged = _git(top, "show", f":{rel}")
            path = root / rel
            if staged.returncode != 0:
                path.unlink(missing_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(staged.stdout)
        added: list[str] = []
        for finding in parse_tree(root / folder).findings:
            key = LINE_NUMBER.sub("", finding)
            if before[key]:
                before[key] -= 1
            else:
                added.append(finding)
        return added


def main(pathspecs: list[str]) -> int:
    top = _git(".", "rev-parse", "--show-toplevel").stdout.decode("utf-8").strip()
    if not top:
        return 0
    refused = False
    for folder, pages in sorted(staged_pages(top, pathspecs).items()):
        added = added_findings(top, folder, pages)
        if added:
            refused = True
            print(f"The commit adds these defects to the system design pages under `{folder}`:")
            print("\n".join(f"{number}. {finding}" for number, finding in enumerate(added, 1)))
    if refused:
        print("Fix the pages, stage them and commit again.")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
