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

When the session changed a file under a mapped folder or a page of the tree:

3. A contract item of a page that the code does not match is refused, so a design written ahead of its code is the list of what remains. `contract_code.py`
   says how an item is held to a function's parameters, a command's flags or a name.

In the tree, when the session changed a node file:

4. Every finding of `design_tree.py check` is refused.
5. A concept or term new to a node is refused, so the reply names it to the operator.

The hook refuses a stop once. A stop it already sent back passes, so a session never loops. The tree
comes from `ostler -C <cwd> path manual`: it is `system-design/` beside the product's `manuals/`. Each system keeps its own manuals in `<system>/manuals/`.
With no ostler, no tree or no `[design-guard]` table, the stop passes.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

from contract_code import item_findings, read_code
from design_tree import Tree, parse_node, parse_tree, unknown_words
from public_types import public_types

SOURCE_SUFFIXES = frozenset({".py", ".ts", ".tsx", ".mts", ".go", ".rs"})
TEST_FOLDERS = frozenset({"tests", "test", "__tests__", "e2e", "spec", "specs", "integration_test"})
TEST_ENDINGS = ("_test.py", "_test.go", ".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx")


def _git(cwd: str | Path, *args: str) -> str | None:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    return done.stdout if done.returncode == 0 else None


def tree_folder(cwd: str) -> Path | None:
    try:
        done = subprocess.run(
            ["ostler", "-C", cwd, "path", "manual", "design-guard"],
            capture_output=True,
            text=True,
            check=False,
            timeout=8,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0 or not done.stdout.strip():
        return None
    folder = Path(done.stdout.strip()).parent.parent / "system-design"
    return folder if folder.is_dir() else None


def mapping(top: str) -> dict[str, str]:
    path = Path(top) / ".agent-checks.toml"
    if not path.is_file():
        return {}
    table = tomllib.loads(path.read_text(encoding="utf-8")).get("design-guard", {})
    return {str(k).strip("/"): str(v) for k, v in table.items() if isinstance(v, str)}


def is_test_file(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    return (
        any(part in TEST_FOLDERS for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith(TEST_ENDINGS)
        or name == "conftest.py"
    )


def _path_words(inner: str) -> str:
    parts = inner.split("/")
    stem = Path(parts[-1]).stem
    named = [*parts[:-1], "" if stem.startswith("__") else stem]
    return "_".join(p for p in named if p)


def code_findings(top: str, tree: Tree, folders: dict[str, str]) -> list[str]:
    changed = _git(top, "diff", "--name-only", "-z", "HEAD") or ""
    fresh = _git(top, "ls-files", "-o", "--exclude-standard", "-z") or ""
    findings: list[str] = []
    for rel in sorted(set((changed + fresh).split("\0")) - {""}):
        disk = Path(top) / rel
        suffix = Path(rel).suffix
        if suffix not in SOURCE_SUFFIXES or is_test_file(rel) or not disk.is_file():
            continue
        folder = next((f for f in sorted(folders, key=len, reverse=True) if rel.startswith(f + "/")), None)
        if folder is None:
            continue
        node = tree.nodes.get(folders[folder])
        if node is None:
            findings.append(f"`.agent-checks.toml` maps `{folder}` to `{folders[folder]}`, a node the design tree lacks.")
            continue
        words = tree.vocabulary(node.name)
        before = _git(top, "show", f"HEAD:{rel}")
        reported: set[str] = set()
        if before is None:
            missing = unknown_words(_path_words(rel[len(folder) + 1 :]), words)
            reported = set(missing)
            if missing:
                findings.append(
                    f"`{rel}` is named with {', '.join(f'`{w}`' for w in missing)}, which the design node "
                    f"`{node.name}` never names. Put the work under a concept's name, or add the concept to the design."
                )
        gained = public_types(suffix, disk.read_text(encoding="utf-8")) - public_types(suffix, before or "")
        for name in sorted(gained):
            missing = unknown_words(name, words)
            if set(missing) - reported:
                findings.append(
                    f"`{rel}` gains the type `{name}`, and {', '.join(f'`{w}`' for w in missing)} is no word of the "
                    f"design node `{node.name}`. Fold it into the concept that owns its work, or add the concept."
                )
    return findings


def contract_findings(top: str, tree: Tree, folders: dict[str, str]) -> list[str]:
    changed = (_git(top, "diff", "--name-only", "-z", "HEAD") or "") + (_git(top, "ls-files", "-o", "--exclude-standard", "-z") or "")
    in_code = any(rel.startswith(f + "/") for rel in changed.split("\0") for f in folders)
    if not in_code and not (_git(tree.root, "status", "--porcelain", "--", ".") or "").strip():
        return []
    systems: dict[str, list[str]] = {}
    for folder, name in folders.items():
        if name in tree.nodes:
            systems.setdefault(tree.nodes[name].system, []).append(folder)
    listed = ((_git(top, "ls-files", "-z") or "") + (_git(top, "ls-files", "-o", "--exclude-standard", "-z") or "")).split("\0")
    findings: list[str] = []
    for system, mapped in systems.items():
        files = [
            rel for rel in listed
            if rel.endswith(".py") and not is_test_file(rel) and any(rel.startswith(f + "/") for f in mapped) and (Path(top) / rel).is_file()
        ]
        if not files:
            continue
        code = read_code(Path(top), files)
        for node in tree.nodes.values():
            if node.system == system:
                for item in node.operations:
                    findings += item_findings(node.path, item, node.signatures[item], node.arguments[item], code)
    return findings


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
    findings = (code_findings(top, tree, folders) + contract_findings(top, tree, folders) if folders else []) + tree_findings(tree)
    if not findings:
        return None
    lines = "\n".join(f"{n}. {f}" for n, f in enumerate(findings, 1))
    return f"The work leaves the system design tree at `{folder}`:\n{lines}"


def main() -> int:
    payload = json.load(sys.stdin)
    reason = stop_decision(payload) if isinstance(payload, dict) else None
    if reason is not None:
        print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
