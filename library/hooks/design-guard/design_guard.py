#!/usr/bin/env python3
"""Keep a stopping session to the words of its product's system design tree.

`design_tree.py` owns the tree's format and its vocabulary. The repository says which code follows
which node, in `.agent-checks.toml`:

    [design-guard]
    "ostler/ostler" = "ostler"
    "workflows/src/workhorse_workflows/coder" = "coder"

The hook judges the worktree against HEAD, as the session leaves it. Every page of the tree binds: it states what the code does or what the code
is to become, and no header says which. Under a folder mapped to a node, outside test files:

1. A new source file whose folders or name use a word the node's vocabulary lacks is refused.
   `__init__.py`, `__main__.py` and other dunder names pass.
2. A source file that gains a public type whose name uses such a word is refused.
   `public_types.py` says what is public in each language and reads it with a parser.
3. A source file the session changed is refused when the folder or module it sits under, directly in
   the mapped folder, starts with no name the system owns: a page, a `Lexicon` term or a contract
   item. So code written under a name no page states is seen, whether the file is new or old.

When the session changed a file under a mapped folder or a page of the tree:

4. A contract item of a page that the code does not match is refused. `contract_code.py` says how an
   item is held to a function's parameters, a command's flags or a name, in Python, Go, Rust and
   TypeScript. The refusal lists what the work broke apart from what HEAD already lacked. The first
   list is to fix. The second is a design written ahead of its code: the session builds the items
   its task names and leaves the others.
5. A page that lists its states is held to the class its contract item names. A state the class has
   no public method for is refused. A public method the page lists as no state is refused, unless a
   contract item of the tree states it.

In the tree, when the session changed a node file:

6. Every finding of `design_tree.py check` is refused.
7. A concept or term new to a node is refused, so the reply names it to the operator.

`design_guard.py --commit` is the same judgement as a commit check, on the staged files. It refuses
rules 1 and 2, rule 3 for a file the commit adds, new code under no mapped folder when the table lists
`unmapped = [...]` folders, and a commit that widens the gap between the code and the contract: a
mismatch, a state, or an unstated flag or environment variable that HEAD did not have. A gap that was there before the commit passes, so the
code can reach a design written ahead of it one commit at a time. Nothing passes on a second try.

The hook refuses a stop once. A stop it already sent back passes, so a session never loops. The
refusal tells the session to name each finding it leaves in its reply, under the heading
`Design drift`, so the operator reads what the second stop let through. The tree
comes from `ostler -C <cwd> path systems`: it is `systems/` beside the repository's service books. A product that has not moved its pages there is read from `system-design/` beside its `manuals/`. Each system keeps its own manuals in `<system>/manuals/`.
With no ostler, no tree or no `[design-guard]` table, the stop passes.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from collections.abc import Collection
from pathlib import Path

from contract_code import (
    SOURCE_SUFFIXES,
    command_names,
    item_findings,
    read_code,
    state_findings,
    surface_findings,
)
from design_tree import Tree, parse_node, parse_tree, unknown_words
from public_types import public_types

TEST_FOLDERS = frozenset({"tests", "test", "__tests__", "e2e", "spec", "specs", "integration_test"})
LINE_NUMBER = re.compile(r":\d+")
STATED_ITEM = re.compile(r"`[^`]+` states (?:the command )?`[^`(]+")
TEST_ENDINGS = ("_test.py", "_test.go", "_test.rs", ".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx", ".test.mts", ".spec.mts")


def _git(cwd: str | Path, *args: str) -> str | None:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    return done.stdout if done.returncode == 0 else None


def asked_path(cwd: str, *what: str) -> Path | None:
    try:
        done = subprocess.run(
            ["ostler", "-C", cwd, "path", *what],
            capture_output=True,
            text=True,
            check=False,
            timeout=8,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0 or not done.stdout.strip():
        return None
    return Path(done.stdout.strip())


def tree_folder(cwd: str) -> Path | None:
    systems = asked_path(cwd, "systems")
    if systems is not None and systems.is_dir():
        return systems
    manual = asked_path(cwd, "manual", "design-guard")
    if manual is None:
        return None
    folder = manual.parent.parent / "system-design"
    return folder if folder.is_dir() else None


def mapping(top: str) -> dict[str, str]:
    path = Path(top) / ".agent-checks.toml"
    if not path.is_file():
        return {}
    table = tomllib.loads(path.read_text(encoding="utf-8")).get("design-guard", {})
    return {str(k).strip("/"): str(v) for k, v in table.items() if isinstance(v, str)}


def is_test_file(rel: str, concepts: Collection[str] = ()) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    return (
        any(part in TEST_FOLDERS and part not in concepts for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith(TEST_ENDINGS)
        or name == "conftest.py"
    )


def _path_words(inner: str) -> str:
    parts = inner.split("/")
    stem = Path(parts[-1]).stem
    named = [*parts[:-1], "" if stem.startswith("__") else stem]
    return "_".join(p for p in named if p)


def unmapped(top: str) -> list[str] | None:
    path = Path(top) / ".agent-checks.toml"
    if not path.is_file():
        return None
    listed = tomllib.loads(path.read_text(encoding="utf-8")).get("design-guard", {}).get("unmapped")
    return [str(f).strip("/") for f in listed] if isinstance(listed, list) else None


def changed_files(top: str, staged: bool) -> list[str]:
    if staged:
        names = _git(top, "diff", "--cached", "--name-only", "-z", "HEAD") or ""
    else:
        names = (_git(top, "diff", "--name-only", "-z", "HEAD") or "") + (_git(top, "ls-files", "-o", "--exclude-standard", "-z") or "")
    return sorted(set(names.split("\0")) - {""})


def held_types(top: str, folder: str) -> set[str]:
    listed = _git(top, "ls-tree", "-r", "--name-only", "-z", "HEAD", "--", folder) or ""
    held: set[str] = set()
    for rel in listed.split("\0"):
        suffix = Path(rel).suffix
        if suffix in SOURCE_SUFFIXES:
            held |= public_types(suffix, _git(top, "show", f"HEAD:{rel}") or "")
    return held


def code_findings(top: str, tree: Tree, folders: dict[str, str], staged: bool = False) -> list[str]:
    findings: list[str] = []
    loose: dict[tuple[str, str, str], list[str]] = {}
    free = unmapped(top)
    moved: dict[str, set[str]] = {}
    for rel in changed_files(top, staged):
        disk = Path(top) / rel
        suffix = Path(rel).suffix
        if suffix not in SOURCE_SUFFIXES or not disk.is_file():
            continue
        folder = next((f for f in sorted(folders, key=len, reverse=True) if rel.startswith(f + "/")), None)
        if folder is None:
            if is_test_file(rel):
                continue
            if free is not None and _git(top, "show", f"HEAD:{rel}") is None and not any(rel.startswith(f + "/") for f in free):
                findings.append(
                    f"`{rel}` is new code under no folder `.agent-checks.toml` maps to a design. "
                    "Put it under a mapped folder, or write the system's design and map its folder."
                )
            continue
        node = tree.nodes.get(folders[folder])
        if node is None:
            findings.append(f"`.agent-checks.toml` maps `{folder}` to `{folders[folder]}`, a node the design tree lacks.")
            continue
        words = tree.vocabulary(node.name)
        if is_test_file(rel, words):
            continue
        before = _git(top, "show", f"HEAD:{rel}")
        reported: set[str] = set()
        inner = rel[len(folder) + 1 :]
        if before is None:
            missing = unknown_words(_path_words(inner), words)
            reported = set(missing)
            if missing:
                findings.append(
                    f"`{rel}` is named with {', '.join(f'`{w}`' for w in missing)}, which the design node "
                    f"`{node.name}` never names. Put the work under a concept's name, or add the concept to the design."
                )
        head = Path(inner.split("/")[0]).stem
        if not reported and not (staged and before is not None) and not head.startswith("__") and not tree.ties(node.name, head):
            loose.setdefault((folder, head, node.system), []).append(inner)
        gained = public_types(suffix, disk.read_text(encoding="utf-8")) - public_types(suffix, before or "")
        if gained and before is None:
            if folder not in moved:
                moved[folder] = held_types(top, folder)
            gained -= moved[folder]
        for name in sorted(gained):
            missing = unknown_words(name, words)
            if set(missing) - reported:
                findings.append(
                    f"`{rel}` gains the type `{name}`, and {', '.join(f'`{w}`' for w in missing)} is no word of the "
                    f"design node `{node.name}`. Fold it into the concept that owns its work, or add the concept."
                )
    for (folder, head, system), files in loose.items():
        findings.append(
            f"`{folder}/{head}` holds changed code, {', '.join(f'`{f}`' for f in files)}, and no page, term or contract item of "
            f"`{system}` is named `{head}`. Move the work under the page that states it, or bring the missing concept to the operator."
        )
    return findings


def gap(root: Path, listed: list[str], tree: Tree, folders: dict[str, str]) -> list[str]:
    systems: dict[str, list[str]] = {}
    for folder, name in folders.items():
        if name in tree.nodes:
            systems.setdefault(tree.nodes[name].system, []).append(folder)
    findings: list[str] = []
    for system, mapped in systems.items():
        words = tree.vocabulary(system)
        files = [
            rel for rel in listed
            if Path(rel).suffix in SOURCE_SUFFIXES and not is_test_file(rel, words) and any(rel.startswith(f + "/") for f in mapped) and (root / rel).is_file()
        ]
        if not files:
            continue
        code = read_code(root, files)
        code.literals |= command_names(root, listed, files)
        pages = [node for node in tree.nodes.values() if node.system == system]
        stated = {item for node in tree.nodes.values() for item in node.operations}
        for node in pages:
            for item in node.operations:
                findings += item_findings(node.path, item, node.signatures[item], node.arguments[item], code)
            called = {item: node.arguments[item] for item in node.operations if node.signatures[item].startswith("(")}
            findings += state_findings(node.path, node.states, called, stated, code)
        findings += surface_findings(system, "\n".join((tree.root / node.path).read_text(encoding="utf-8") for node in pages), code)
    return findings


def contract_findings(top: str, tree: Tree, folders: dict[str, str]) -> list[str]:
    in_code = any(rel.startswith(f + "/") for rel in changed_files(top, staged=False) for f in folders)
    if not in_code and not (_git(tree.root, "status", "--porcelain", "--", ".") or "").strip():
        return []
    listed = ((_git(top, "ls-files", "-z") or "") + (_git(top, "ls-files", "-o", "--exclude-standard", "-z") or "")).split("\0")
    return gap(Path(top), listed, tree, folders)


def _item(finding: str) -> str:
    stated = STATED_ITEM.match(finding)
    return stated.group(0) if stated else LINE_NUMBER.sub("", finding)


def widened_gap(top: str, tree: Tree, folders: dict[str, str]) -> list[str]:
    if not any(rel.startswith(f + "/") for rel in changed_files(top, staged=True) for f in folders):
        return []
    after = gap(Path(top), (_git(top, "ls-files", "-z") or "").split("\0"), tree, folders)
    before = head_gap(top, tree, folders)
    return [f for f in after if _item(f) not in before]


def head_gap(top: str, tree: Tree, folders: dict[str, str]) -> set[str]:
    with tempfile.TemporaryDirectory() as before_dir:
        archive = subprocess.run(["git", "-C", top, "archive", "HEAD", "--", *folders], capture_output=True, check=False)
        if archive.returncode != 0:
            return set()
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(before_dir, filter="data")
        listed = (_git(top, "ls-tree", "-r", "-z", "--name-only", "HEAD") or "").split("\0")
        return {_item(f) for f in gap(Path(before_dir), listed, tree, folders)}


def commit_findings(cwd: str) -> list[str]:
    folder = tree_folder(cwd)
    top = (_git(cwd, "rev-parse", "--show-toplevel") or "").strip()
    folders = mapping(top) if top else {}
    if folder is None or not folders:
        return []
    tree = parse_tree(folder)
    return code_findings(top, tree, folders, staged=True) + widened_gap(top, tree, folders)


def tree_findings(tree: Tree) -> list[str]:
    top = (_git(tree.root, "rev-parse", "--show-toplevel") or "").strip()
    if not top:
        return []
    touched: list[str] = []
    new_concepts: list[str] = []
    for name, node in tree.nodes.items():
        path = tree.root / node.path
        old = _git(top, "show", f"HEAD:{path.relative_to(top).as_posix()}")
        if old == path.read_text(encoding="utf-8"):
            continue
        touched.append(node.path)
        before = parse_node(tree.root, path, old)[0] if old is not None else None
        known = set(before.named()) if before is not None else set()
        new_concepts += [f"`{n}` in `{name}`" for n in node.named() if n not in known]
    if not touched:
        return []
    findings = list(tree.findings)
    if new_concepts:
        findings.append(
            f"The design gains the words {', '.join(new_concepts)}. A new word changes the design the "
            "operator approved. Name each one in your reply, under the heading `New design words`, with the contract item that needs it."
        )
    return findings


def stop_decision(payload: dict[str, object]) -> str | None:
    cwd = payload.get("cwd")
    if payload.get("stop_hook_active") or not isinstance(cwd, str):
        return None
    folder = tree_folder(cwd)
    top = (_git(cwd, "rev-parse", "--show-toplevel") or "").strip()
    if folder is None or not top:
        return None
    tree = parse_tree(folder)
    folders = mapping(top)
    stated = contract_findings(top, tree, folders) if folders else []
    before = head_gap(top, tree, folders) if stated else set()
    waiting = list({_item(f): f for f in stated if _item(f) in before}.values())
    broken = [f for f in stated if _item(f) not in before]
    findings = (code_findings(top, tree, folders) if folders else []) + broken + tree_findings(tree)
    parts: list[str] = []
    if findings:
        lines = "\n".join(f"{n}. {f}" for n, f in enumerate(findings, 1))
        parts.append(
            f"The work leaves the system design tree at `{folder}`:\n{lines}\n"
            "Fix each one in the code. Name each one you leave in your reply, under the heading `Design drift`, "
            "because this stop passes the second time and the operator reads only your reply."
        )
    if waiting:
        lines = "\n".join(f"- {f}" for f in waiting)
        parts.append(
            f"The system design tree at `{folder}` states what the code did not hold before this work:\n{lines}\n"
            "Build each one your task names, and say in your reply which ones you built. The others wait for the work that owns them."
        )
    return "\n\n".join(parts) or None


def main() -> int:
    if sys.argv[1:2] == ["--commit"]:
        findings = commit_findings(str(Path.cwd()))
        for number, finding in enumerate(findings, 1):
            print(f"{number}. {finding}")
        if findings:
            print("The commit leaves the system design. Change the code to match it. A change to the design itself goes to the operator first.")
        return 1 if findings else 0
    payload = json.load(sys.stdin)
    reason = stop_decision(payload) if isinstance(payload, dict) else None
    if reason is not None:
        print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
