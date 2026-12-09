#!/usr/bin/env python3
"""Hold a session to its product's system design and manuals when it stops.

A system design is a page under `<product>/system-design/<slug>.md` in the artifacts folder,
beside the product's `manuals/`. Its header names the manuals it builds and the code it governs:

    date: 2026-12-09
    status: current
    manuals: coder-steps
    code: stablemate:workflows/src/workhorse_workflows/coder

`code:` takes `repo:path` entries separated by commas. The repo is the name of the origin remote,
or the checkout's folder name when there is none. Its `## Concepts` table carries a `Rules`
column citing manual rules such as `coder-steps R2`, or `R2` when it names one manual, and a
`Code` column of `path: Name, Name` entries separated by `;`, relative to the code root.

The hook judges the worktree against HEAD, as the session leaves it:

1. A new source file under a code root that no `Code` cell lists is refused.
2. A source file under a code root that gains a public top-level type no `Code` cell names is
   refused. A public type is a Python class with no leading underscore, a Go type whose name
   starts upper case, a TypeScript class, interface, type or enum under `export`, and a Rust
   `pub` struct, enum, trait, type or union at the top of the file. A Go type inside a
   `type (` group is not read.
3. A changed design whose concept cites a rule its manuals lack, or no rule, is refused.
4. A changed design that leaves a rule of its manuals cited by no concept is refused.
5. A concept row new to a current design is refused, so the reply names it to the operator.

Only a design with `status: current` governs code. A proposed design is checked for 3 and 4 alone.
Test files and private types stay free. Functions and variables stay free too: they are the
inside of a concept, and a design that lists them is the code written twice.

The hook refuses a stop once. A stop the hook already sent back passes, so a session never loops.
The product folder comes from `ostler -C <cwd> path manual`. With no ostler, no product or no
system design, the stop passes.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

SOURCE_SUFFIXES = frozenset(
    {".py", ".ts", ".tsx", ".js", ".jsx", ".mts", ".go", ".rs", ".kt", ".java", ".svelte"}
)
TEST_FOLDERS = frozenset({"tests", "test", "__tests__", "e2e", "spec", "specs", "integration_test"})
TS_TYPE = re.compile(
    r"^export\s+(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:class|interface|type|enum)\s+(\w+)", re.MULTILINE
)
PUBLIC_TYPES = {
    ".go": re.compile(r"^type\s+([A-Z]\w*)\b", re.MULTILINE),
    ".ts": TS_TYPE,
    ".tsx": TS_TYPE,
    ".mts": TS_TYPE,
    ".rs": re.compile(r"^pub(?:\([^)]*\))?\s+(?:struct|enum|trait|type|union)\s+(\w+)", re.MULTILINE),
}
RULE_LINE = re.compile(r"^\s*-\s+\*\*(R\d+)\.\*\*", re.MULTILINE)
RULE_CITE = re.compile(r"(?:([a-z0-9][a-z0-9-]*)\s+)?\b(R\d+)\b")


@dataclass(frozen=True)
class Concept:
    name: str
    rules: tuple[str, ...]
    code: tuple[tuple[str, tuple[str, ...]], ...]


@dataclass
class Design:
    path: Path
    status: str
    manuals: tuple[str, ...]
    roots: tuple[tuple[str, str], ...]
    concepts: list[Concept] = field(default_factory=list)

    def files(self) -> set[str]:
        return {path for concept in self.concepts for path, _ in concept.code}

    def classes(self) -> set[str]:
        return {name for concept in self.concepts for _, names in concept.code for name in names}


def _git(cwd: str | Path, *args: str) -> str | None:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    return done.stdout if done.returncode == 0 else None


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _rules(cell: str, manuals: tuple[str, ...]) -> tuple[str, ...]:
    found = []
    for manual, rule in RULE_CITE.findall(cell):
        owner = manual or (manuals[0] if len(manuals) == 1 else "")
        found.append(f"{owner} {rule}".strip())
    return tuple(found)


def parse_design(path: Path, text: str) -> Design:
    header: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            break
        key, _, value = line.partition(":")
        header[key.strip()] = value.strip()
    roots = []
    for entry in header.get("code", "").split(","):
        repo, _, sub = entry.strip().partition(":")
        if repo and sub:
            roots.append((repo, sub.strip().strip("/")))
    manuals = tuple(m.strip() for m in header.get("manuals", "").split(",") if m.strip())
    design = Design(path, header.get("status", "proposed"), manuals, tuple(roots))
    columns: list[str] = []
    in_concepts = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_concepts = line[3:].strip().lower() == "concepts"
            columns = []
            continue
        if not in_concepts or not line.lstrip().startswith("|"):
            continue
        cells = _cells(line)
        if not columns:
            columns = [cell.lower() for cell in cells]
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        row = dict(zip(columns, cells, strict=False))
        code = []
        for entry in row.get("code", "").replace("`", "").split(";"):
            file, _, names = entry.partition(":")
            if file.strip():
                code.append((file.strip(), tuple(n.strip() for n in names.split(",") if n.strip())))
        name = row.get("concept", "").strip("*` ")
        design.concepts.append(Concept(name, _rules(row.get("rules", ""), manuals), tuple(code)))
    return design


def manual_rules(product: Path, manual: str) -> set[str] | None:
    path = product / "manuals" / f"{manual}.md"
    if not path.is_file():
        return None
    return set(RULE_LINE.findall(path.read_text(encoding="utf-8")))


def product_folder(cwd: str) -> Path | None:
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
    return Path(done.stdout.strip()).parent.parent


def repo_name(top: str) -> str:
    url = (_git(top, "remote", "get-url", "origin") or "").strip()
    if url:
        return url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    return Path(top).name


def is_test_file(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    return (
        any(part in TEST_FOLDERS for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith(("_test.py", "_test.go", ".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx", ".test.js", ".spec.js"))
        or name == "conftest.py"
    )


def public_types(suffix: str, text: str) -> set[str]:
    if suffix == ".py":
        return top_classes(text)
    pattern = PUBLIC_TYPES.get(suffix)
    return set(pattern.findall(text)) if pattern else set()


def top_classes(text: str) -> set[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    return {node.name for node in tree.body if isinstance(node, ast.ClassDef) and not node.name.startswith("_")}


def code_findings(cwd: str, designs: list[Design]) -> list[str]:
    top = (_git(cwd, "rev-parse", "--show-toplevel") or "").strip()
    if not top:
        return []
    repo = repo_name(top)
    governing = [(d, sub) for d in designs if d.status == "current" for r, sub in d.roots if r == repo]
    if not governing:
        return []
    changed = _git(top, "diff", "--name-only", "-z", "HEAD") or ""
    fresh = _git(top, "ls-files", "-o", "--exclude-standard", "-z") or ""
    findings = []
    for rel in sorted(set((changed + fresh).split("\0")) - {""}):
        disk = Path(top) / rel
        if Path(rel).suffix not in SOURCE_SUFFIXES or is_test_file(rel) or not disk.is_file():
            continue
        for design, sub in governing:
            if not rel.startswith(sub + "/"):
                continue
            inner = rel[len(sub) + 1 :]
            before = _git(top, "show", f"HEAD:{rel}")
            name = design.path.name
            if before is None and inner not in design.files():
                findings.append(
                    f"`{rel}` is a new file no concept of the system design `{name}` lists. "
                    "Put its work inside the concept that owns it, or add the concept to the design."
                )
            suffix = Path(rel).suffix
            gained = public_types(suffix, disk.read_text(encoding="utf-8")) - public_types(suffix, before or "")
            for cls in sorted(gained - design.classes()):
                findings.append(
                    f"`{rel}` gains the type `{cls}`, which no concept of the system design `{name}` "
                    "names. Fold it into the concept that owns its work, or add it to the design."
                )
    return findings


def design_findings(product: Path, design: Design, before: Design | None) -> list[str]:
    findings = []
    name = design.path.name
    rules: dict[str, set[str]] = {}
    for manual in design.manuals:
        found = manual_rules(product, manual)
        if found is None:
            findings.append(f"The system design `{name}` names the manual `{manual}`, which `manuals/` lacks.")
        else:
            rules[manual] = found
    cited: dict[str, set[str]] = {manual: set() for manual in rules}
    for concept in design.concepts:
        if not concept.rules:
            findings.append(f"The concept `{concept.name}` in `{name}` cites no manual rule. Name the rules it builds.")
        for cite in concept.rules:
            manual, _, rule = cite.rpartition(" ")
            if manual not in rules:
                findings.append(
                    f"The concept `{concept.name}` in `{name}` cites `{cite}`, outside the manuals the design names."
                )
            elif rule not in rules[manual]:
                findings.append(f"The concept `{concept.name}` in `{name}` cites `{cite}`, a rule the manual lacks.")
            else:
                cited[manual].add(rule)
    for manual, found in rules.items():
        for rule in sorted(found - cited[manual], key=lambda r: int(r[1:])):
            findings.append(
                f"The rule `{manual} {rule}` is built by no concept of `{name}`. Name its owner, or cut the rule."
            )
    if design.status == "current":
        known = {c.name for c in before.concepts} if before else set()
        added = [c.name for c in design.concepts if c.name not in known]
        if added:
            findings.append(
                f"The system design `{name}` gains the concepts {', '.join(f'`{a}`' for a in added)}. "
                "A new concept changes the design the operator approved. Name each one and the rules it "
                "builds in your reply, under the heading `New concepts`."
            )
    return findings


def changed_designs(folder: Path) -> list[tuple[Design, Design | None]]:
    top = (_git(folder, "rev-parse", "--show-toplevel") or "").strip()
    out = []
    for path in sorted(folder.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        old = _git(folder, "show", f"HEAD:{os.path.relpath(path, top)}") if top else None
        if old == text:
            continue
        out.append((parse_design(path, text), parse_design(path, old) if old is not None else None))
    return out


def stop_decision(payload: dict[str, object]) -> str | None:
    cwd = payload.get("cwd")
    if payload.get("stop_hook_active") or not isinstance(cwd, str):
        return None
    product = product_folder(cwd)
    if product is None or not (product / "system-design").is_dir():
        return None
    folder = product / "system-design"
    designs = [parse_design(p, p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.md"))]
    findings = code_findings(cwd, designs)
    for design, before in changed_designs(folder):
        findings += design_findings(product, design, before)
    if not findings:
        return None
    lines = "\n".join(f"{n}. {f}" for n, f in enumerate(findings, 1))
    return f"The work leaves the system design of `{product.name}`:\n{lines}"


def main() -> int:
    payload = json.load(sys.stdin)
    reason = stop_decision(payload) if isinstance(payload, dict) else None
    if reason is not None:
        print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
