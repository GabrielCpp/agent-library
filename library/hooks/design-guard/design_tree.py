#!/usr/bin/env python3
"""Parse a product's system design tree and say what it names.

The tree is the folder `<product>/system-design/` in the artifacts folder. Each `.md` file under it
is a node, named by its path without the suffix: `ostler.md` is `ostler`, `ostler/playing.md` is
`ostler/playing`. A node's parents are the nodes its name extends, and `index` is the parent of
every node.

A node file is a header, a blank line, a statement line, then sections:

    date: 2026-12-10
    status: current
    manuals: coder-steps

    The coder walks one story through steps, each a brief and a check.

    ## Concepts

    | Concept | Owns | Never knows | Rules |
    |---|---|---|---|
    | Step | one brief and one check | the run | R2, R5 |

    ## Terms

    | Term | Means |
    |---|---|
    | Error | a refusal a concept raises |

The header keys are `date`, `status` (`current` or `proposed`) and `manuals`, a comma list of manual
slugs in the product's `manuals/`. `## Concepts` and `## Terms` are tables with exactly those
columns. Any other `##` section is prose the parser keeps out of the vocabulary. A concept is one to
three words, the first capitalised, such as `Step` or `Agent CLI`. Its `Rules` cell cites rules of
the node's manuals: `R2` when it names one manual, `coder-steps R2` otherwise. A concept appears
once in the whole tree.

A node's **vocabulary** is the lowercase words of its concepts and terms, of every parent's and of
every child's. A part speaks its system's words, and a system speaks every part's. A code name is in
the vocabulary when each of its words is, read singular: `StepCheck`, `step_check` and `checks`
split into words the same way.

    design_tree.py check TREE           # exit 1 and one line per finding when the tree is malformed
    design_tree.py dump TREE            # every node, concept and term as JSON
    design_tree.py words TREE NODE      # the vocabulary of one node, one word per line
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

HEADER_KEYS = ("date", "status", "manuals")
STATUSES = ("current", "proposed")
TABLES = {"concepts": ("concept", "owns", "never knows", "rules"), "terms": ("term", "means")}
CONCEPT_NAME = re.compile(r"^[A-Z][a-z0-9]*(?: (?:[A-Za-z][a-z0-9]*|[A-Z]{2,}))*$")
TERM_NAME = re.compile(r"^[A-Z][a-z0-9]*$")
RULE_LINE = re.compile(r"^\s*-\s+\*\*(R\d+)\.\*\*", re.MULTILINE)
RULE_CITE = re.compile(r"^(?:([a-z0-9][a-z0-9-]*)\s+)?(R\d+)$")
WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\b|[0-9_])|[A-Z]?[a-z]+|[A-Z]+")


@dataclass
class Concept:
    name: str
    owns: str
    never_knows: str
    rules: list[str]


@dataclass
class Node:
    name: str
    path: str
    status: str
    manuals: list[str]
    statement: str
    concepts: list[Concept] = field(default_factory=list)
    terms: dict[str, str] = field(default_factory=dict)


@dataclass
class Tree:
    root: Path
    nodes: dict[str, Node]
    findings: list[str]

    def parents(self, name: str) -> list[str]:
        parts = name.split("/")
        chain = ["/".join(parts[:i]) for i in range(1, len(parts))]
        return [n for n in ("index", *chain) if n in self.nodes and n != name]

    def vocabulary(self, name: str) -> set[str]:
        words: set[str] = set()
        children = [n for n in self.nodes if n.startswith(f"{name}/") or (name == "index" and n != name)]
        for node_name in (*self.parents(name), name, *children):
            node = self.nodes[node_name]
            for concept in node.concepts:
                words |= set(split_words(concept.name))
            for term in node.terms:
                words |= set(split_words(term))
        return words


def singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def split_words(name: str) -> list[str]:
    return [singular(w.lower()) for w in WORD.findall(name.replace("-", "_"))]


def unknown_words(name: str, vocabulary: set[str]) -> list[str]:
    return sorted({w for w in split_words(name) if w not in vocabulary})


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _manual_rules(root: Path, manual: str) -> set[str] | None:
    path = root.parent / "manuals" / f"{manual}.md"
    return set(RULE_LINE.findall(path.read_text(encoding="utf-8"))) if path.is_file() else None


def parse_node(root: Path, path: Path, text: str) -> tuple[Node, list[str]]:
    rel = path.relative_to(root).as_posix()
    findings: list[str] = []
    lines = text.splitlines()
    header: dict[str, str] = {}
    i = 0
    while i < len(lines) and lines[i].strip():
        key, sep, value = lines[i].partition(":")
        if not sep or key.strip() not in HEADER_KEYS:
            findings.append(f"{rel}:{i + 1}: a header line is one of {', '.join(HEADER_KEYS)}: `{lines[i]}`")
        else:
            header[key.strip()] = value.strip()
        i += 1
    for key in HEADER_KEYS[:2]:
        if key not in header:
            findings.append(f"{rel}: the header lacks `{key}:`")
    status = header.get("status", "proposed")
    if status not in STATUSES:
        findings.append(f"{rel}: `status:` is current or proposed, not `{status}`")
    while i < len(lines) and not lines[i].strip():
        i += 1
    statement = lines[i].strip() if i < len(lines) and not lines[i].startswith("#") else ""
    if not statement:
        findings.append(f"{rel}: the line after the header is the node's statement")
    node = Node(
        name=rel.removesuffix(".md"),
        path=rel,
        status=status,
        manuals=[m.strip() for m in header.get("manuals", "").split(",") if m.strip()],
        statement=statement,
    )
    section = ""
    columns: tuple[str, ...] = ()
    for number, line in enumerate(lines, 1):
        if line.startswith("## "):
            section = line[3:].strip().lower()
            columns = ()
            continue
        if section not in TABLES or not line.lstrip().startswith("|"):
            continue
        cells = _cells(line)
        if not columns:
            columns = tuple(cell.lower() for cell in cells)
            if columns != TABLES[section]:
                findings.append(f"{rel}:{number}: the {section} table has the columns {' | '.join(TABLES[section])}")
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        if len(cells) != len(TABLES[section]):
            findings.append(f"{rel}:{number}: a {section} row has {len(TABLES[section])} cells")
            continue
        if section == "terms":
            if not TERM_NAME.match(cells[0]):
                findings.append(f"{rel}:{number}: a term is one capitalised word: `{cells[0]}`")
            node.terms[cells[0]] = cells[1]
            continue
        name, owns, never, rules = cells
        if not CONCEPT_NAME.match(name) or len(name.split()) > 3:
            findings.append(f"{rel}:{number}: a concept is one to three words, the first capitalised: `{name}`")
        if not owns or " and " in f" {owns} ":
            findings.append(f"{rel}:{number}: `{name}` owns one thing, written without `and`")
        cites = [c.strip() for c in rules.split(",") if c.strip()]
        node.concepts.append(Concept(name, owns, never, cites))
    return node, findings


def _check_rules(root: Path, node: Node) -> list[str]:
    findings: list[str] = []
    if not node.manuals:
        return findings
    rules: dict[str, set[str]] = {}
    for manual in node.manuals:
        found = _manual_rules(root, manual)
        if found is None:
            findings.append(f"{node.path}: the manual `{manual}` is not in `manuals/`")
        else:
            rules[manual] = found
    cited: dict[str, set[str]] = {m: set() for m in rules}
    for concept in node.concepts:
        if not concept.rules:
            findings.append(f"{node.path}: `{concept.name}` cites no rule of {', '.join(node.manuals)}")
        for cite in concept.rules:
            match = RULE_CITE.match(cite)
            manual = (match.group(1) or (node.manuals[0] if len(node.manuals) == 1 else "")) if match else ""
            rule = match.group(2) if match else cite
            if manual not in rules:
                findings.append(f"{node.path}: `{concept.name}` cites `{cite}`, outside the node's manuals")
            elif rule not in rules[manual]:
                findings.append(f"{node.path}: `{concept.name}` cites `{cite}`, a rule `{manual}` lacks")
            else:
                cited[manual].add(rule)
    for manual, found in rules.items():
        for rule in sorted(found - cited[manual], key=lambda r: int(r[1:])):
            findings.append(f"{node.path}: the rule `{manual} {rule}` is built by no concept")
    return findings


def parse_tree(root: Path) -> Tree:
    nodes: dict[str, Node] = {}
    findings: list[str] = []
    for path in sorted(root.rglob("*.md")):
        node, found = parse_node(root, path, path.read_text(encoding="utf-8"))
        nodes[node.name] = node
        findings += found
    owner: dict[str, str] = {}
    for node in nodes.values():
        findings += _check_rules(root, node)
        for concept in node.concepts:
            if concept.name in owner:
                findings.append(f"{node.path}: `{concept.name}` is already a concept of `{owner[concept.name]}`")
            owner.setdefault(concept.name, node.name)
    return Tree(root, nodes, findings)


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("check", "dump", "words") or (argv[0] == "words" and len(argv) < 3):
        print(__doc__, file=sys.stderr)
        return 2
    tree = parse_tree(Path(argv[1]))
    if argv[0] == "check":
        print("\n".join(tree.findings) or f"ok: {len(tree.nodes)} nodes")
        return 1 if tree.findings else 0
    if argv[0] == "dump":
        print(json.dumps({name: asdict(node) for name, node in tree.nodes.items()}, indent=2))
        return 0
    if argv[2] not in tree.nodes:
        print(f"no node `{argv[2]}` in {argv[1]}", file=sys.stderr)
        return 1
    print("\n".join(sorted(tree.vocabulary(argv[2]))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
