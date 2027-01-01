#!/usr/bin/env python3
"""Parse a repository's system design tree and say what it names.

The tree is the folder `systems/` beside the repository's service books. It holds one page per
system, such as `workhorse.md`, and a folder of the same name with one page per concept of that
system, such as `workhorse/run.md`. Concept pages sit side by side. A concept is an idea a person
meets, never a code package, so a concept page holds no folder of its own. Pages tie concepts
together with links, and a reader starts at the system page and follows them one level at a time.

A page reads:

    # Run

    One execution of a workflow, from launch to its end, under one id.

    ## Never knows

    What its workflow is for.

    ## Lexicon

    - **Dry Run**: a run that answers every step with a stub.
    - **Worktree**: a git checkout cut for the run.

A page starts at its `#` heading and holds no header. Every page of the tree binds the code from the day it is written: it states what the
code does, or what the code is to become, and no line says which. A system keeps the manuals that operate it in
its folder, `<system>/manuals/<slug>.md`, and a manual of many use cases keeps its parts in `<system>/manuals/<slug>/`. They are no pages of the tree. The `#` heading is the concept: one to three words, the first
capitalised, and the page is named after it, so `Work List` lives in `work-list.md`. The line under
it is its statement. The page is the concept's interface contract, and `Never knows` is required. `Contract` holds one `###` section per item,
headed by the item in a code span with its arguments, such as ### `claim(count, kind=None)`. The line under the heading says what the
item is for, and each argument the heading names has a line, `- `count`: what it is`. A line `For the operator.` under it says who uses the item. `Feature` lists the states of a workflow one of two ways: a table whose
first column is headed `State`, or list lines that open `The start state`. A page that lists a state lists every state. `Lexicon` defines names,
one per line, and a name is defined once in the tree. `Outside` defines, the same way, what lies
beyond the system and its pages cite, such as another tool or one workflow used as an example. A
system that builds on another system of the tree names it there with a link to its page, such as
`- **Workhorse**: the engine that runs it. See [Workhorse](workhorse.md).` Each of its pages that uses the name of a
concept of that system, singular or plural, links that concept's page at least once. A
page cites only what the system defines: a word in bold and the first word of a code span are each a defined name, and a link points at a page of the
tree. A value with a digit, such as `ACME-12`, is an example and no citation, and an environment
variable in capitals, such as `WORKHORSE_MAX_RUNTIME_S`, is an input from outside. Every concept page is reached by links
from its system page. A folder holds at most seven pages side by side. A system with more groups them: each group is a
folder under the system's, `<system>/<group>/<slug>.md`, and a `###` heading under the system page's `## Parts` whose slug is the
folder's name, with a link to each page of the folder below it. A system's folder and each group folder hold `index.md`, which is no page of the tree: its `#` heading
is the folder's name, the line under it says what the folder groups, and each page of the folder has a line
`- [Name](slug.md): what it is. Read it when ...`, so a reader picks a page before opening one. A system's index names each
group by its index, `owning/index.md`, and may name a manual, `manuals/slug.md`. A system page holds `## Interfaces`, a table with one row per boundary between two
parts. Each row links the page that states what crosses, and every concept page is named by a row.
A name a page shows in a code block, such as a field of a file, is citable in a code span, and a
name in a diagram is not. A page holds no `Rules` section: a rule is part of a `Contract` item or of nothing. It holds no `Relations` section either: the system page's table states each boundary once. A manual names no rule of
its own. A step of its flows links the contract item it relies on by the item's name, such as
`([run](../run.md#run))`, and the link reaches an item that page states. Any other `##` section is prose.

A system's **vocabulary** is the lowercase words of every name its pages define: the concepts, their
lexicon and their contract items, plus those of `index.md`. An `Outside` name is citable and stays out of it. A lexicon name with a page of its own is linked from the line
that names it, such as `- **Turn**: a step an agent takes. See [Turn](turn.md).` A code name is in the vocabulary when each of its
words is, read singular: `StepCheck`, `step_check` and `checks` split into words the same way.

    design_tree.py check TREE           # exit 1 and one line per finding when the tree is malformed
    design_tree.py outline TREE         # each system, then its concepts in reading order
    design_tree.py dump TREE            # every page as JSON
    design_tree.py words TREE NODE      # the vocabulary of a page's system, one word per line
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

REQUIRED = ("never knows",)
SYSTEM_REQUIRED = ("parts", "interfaces", "how it works")
FOLDER_PAGES = 7
MODIFIERS = frozenset({"mut", "ref", "readonly", "public", "private", "protected"})
RECEIVERS = frozenset({"", "/", "self", "this", "cls"})
INDEX_ENTRY = re.compile(r"^- \[[^\]]+\]\(([^)#\s]+)\): (.+)$")
DEFINING = ("lexicon", "outside")
RENAMED = {"words": "it is `## Lexicon`", "holds": "it is `## Feature`", "fails": "it is `## Failure modes`", "kinds": "a kind is a `## Lexicon` line", "relations": "the system page's `Interfaces` table states each one", "rules": "a rule is part of a `Contract` item"}
NAME = re.compile(r"^(?:[A-Z][a-z0-9]*|[A-Z]{2,})(?: (?:[A-Za-z][a-z0-9]*|[A-Z]{2,}))*$")
ITEM = re.compile(r"^### `([A-Za-z][A-Za-z0-9_-]*)([^`]*)`\s*$")
ARGUMENT = re.compile(r"^- `([^`]+)`:\s+\S")
AUDIENCE = re.compile(r"^For the [a-z][a-z ,]*\.$")
DEFINITION = re.compile(r"^- \*\*([^*]+)\*\*:\s*(\S.*)$")
LINK = re.compile(r"\]\(([^)\s]+)\)")
BOLD = re.compile(r"\*\*([^*]+)\*\*")
CODE = re.compile(r"`([^`]+)`")
LINKED = re.compile(r"\[[^\]]*\]\([^)]*\)")
LIST_MARK = re.compile(r"^\s*(?:[-*]|\d+\.|#+)\s+")
ITEM_LINK = re.compile(r"\]\(([^)#\s]+\.md)#([^)\s]+)\)")
ANCHOR = re.compile(r"<a id=\"[^\"]*\"></a>")
FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
TABLE_RULE = re.compile(r"^\|[\s:|-]+\|$")
STATE_LINE = re.compile(r"^\s*(?:\d+\.|[-*])\s+The ([a-z][a-z0-9_]*) state\b")
LINK_TEXT = re.compile(r"\[([^\]]*)\]\([^)]*\)")
WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\b|[0-9_])|[A-Z]?[a-z]+|[A-Z]+")


@dataclass
class Node:
    name: str
    path: str
    concept: str
    statement: str
    never_knows: str = ""
    lexicon: dict[str, str] = field(default_factory=dict)
    outside: dict[str, str] = field(default_factory=dict)
    operations: dict[str, str] = field(default_factory=dict)
    arguments: dict[str, list[str]] = field(default_factory=dict)
    audiences: dict[str, str] = field(default_factory=dict)
    signatures: dict[str, str] = field(default_factory=dict)
    links: list[str] = field(default_factory=list)
    bold: list[tuple[int, str]] = field(default_factory=list)
    cited: list[tuple[int, str]] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    interfaces: list[tuple[int, list[str]]] = field(default_factory=list)
    groups: dict[str, list[str]] = field(default_factory=dict)
    states: list[str] = field(default_factory=list)

    @property
    def system(self) -> str:
        return self.name.split("/")[0]

    def named(self) -> list[str]:
        return [n for n in (self.concept, *self.lexicon, *self.outside) if n]

    def owned(self) -> list[str]:
        return [n for n in (self.concept, *self.lexicon) if n]


@dataclass
class Tree:
    root: Path
    nodes: dict[str, Node]
    findings: list[str]

    def system_nodes(self, name: str) -> list[str]:
        system = name.split("/")[0]
        return [n for n in self.nodes if n.split("/")[0] in (system, "index")]

    def vocabulary(self, name: str) -> set[str]:
        return {
            w for n in self.system_nodes(name) for named in (*self.nodes[n].owned(), *self.nodes[n].operations)
            for w in split_words(named)
        }

    def citable(self, name: str) -> set[str]:
        return {
            w for n in self.system_nodes(name) for named in (*self.nodes[n].named(), *self.nodes[n].operations)
            for w in split_words(named)
        }

    def ties(self, name: str, head: str) -> bool:
        words = split_words(head)
        owned = [split_words(named) for n in self.system_nodes(name) for named in (*self.nodes[n].owned(), *self.nodes[n].operations)]
        return any(one and (words[: len(one)] == one or "".join(words) == "".join(one)) for one in owned)

    def fields(self, name: str) -> set[str]:
        return {f for n in self.system_nodes(name) for f in self.nodes[n].fields}

    def reading_order(self, system: str) -> list[str]:
        order = [system]
        for name in order:
            for link in self.nodes[name].links:
                if link in self.nodes and link not in order and link.split("/")[0] == system:
                    order.append(link)
        return order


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


def slug(name: str) -> str:
    return name.lower().replace(" ", "-")


def _key(name: str) -> str:
    return " ".join(split_words(name))


def _sections(lines: list[str], start: int) -> dict[str, list[tuple[int, str]]]:
    sections: dict[str, list[tuple[int, str]]] = {"": []}
    current = sections[""]
    fenced = False
    for number, line in enumerate(lines[start:], start + 1):
        if line.startswith("```"):
            fenced = not fenced
        elif fenced:
            continue
        elif line.startswith("## "):
            current = sections.setdefault(line[3:].strip().lower(), [])
        elif line.strip():
            current.append((number, line.rstrip()))
    return sections


def _fields(lines: list[str]) -> list[str]:
    fields: dict[str, None] = {}
    fence = ""
    for line in lines:
        if line.startswith("```"):
            fence = "" if fence else line[3:].strip() or "text"
        elif fence and fence != "mermaid":
            fields.update(dict.fromkeys(FIELD.findall(line)))
    return list(fields)


def _states(body: list[tuple[int, str]]) -> list[str]:
    states: dict[str, None] = {}
    column: bool | None = None
    for _, line in body:
        plain = LINK_TEXT.sub(r"\1", line).strip()
        if not plain.startswith("|"):
            column = None
            named = STATE_LINE.match(plain)
            if named:
                states[named.group(1)] = None
            continue
        first = plain.strip("|").split("|")[0].strip()
        if column is None:
            column = first.lower() == "state"
        elif column and FIELD.fullmatch(first):
            states[first] = None
    return list(states)


def _argument_name(part: str) -> str:
    words = [w.lstrip("*&.").rstrip("?") for w in re.split(r"[=:\s]", part.strip())]
    return next((w for w in words if w and w not in MODIFIERS), "")


def _arguments(signature: str) -> list[str]:
    signature = signature.strip()
    if signature.startswith("("):
        depth, parts, part = 0, [], ""
        for char in signature[1 : signature.rfind(")")]:
            arrow = char == ">" and part[-1:] in ("=", "-")
            depth += (char in "([{<") - (char in ")]}>" and not arrow)
            if char == "," and depth == 0:
                parts.append(part)
                part = ""
            else:
                part += char
        names = [_argument_name(p) for p in [*parts, part]]
        return list(dict.fromkeys(n for n in names if n and n not in RECEIVERS))
    names, before = [], ""
    for token in re.sub(r"[\[\]|]", " ", signature).split():
        if token.startswith("--"):
            names.append(token.split("=")[0])
        elif token.isupper() and not before.startswith("--"):
            names.append(token)
        before = token
    return list(dict.fromkeys(names))


def _contract(rel: str, body: list[tuple[int, str]], node: Node) -> list[str]:
    findings: list[str] = []
    items: list[tuple[int, str, str, list[str]]] = []
    for number, line in body:
        match = ITEM.match(line)
        if match:
            items.append((number, match.group(1), match.group(2), []))
        elif line.startswith("### "):
            findings.append(f"{rel}:{number}: a `Contract` heading is ### `operation(arguments)`")
        elif items:
            items[-1][3].append(line)
        elif line.startswith("- "):
            findings.append(f"{rel}:{number}: a `Contract` item is its own section, headed ### `operation(arguments)`")
    for number, name, signature, lines in items:
        if name in node.operations:
            findings.append(f"{rel}:{number}: `{name}` already has a section on this page")
            continue
        purpose = lines[0] if lines and not LIST_MARK.match(lines[0]) else ""
        if not purpose:
            findings.append(f"{rel}:{number}: the line under `{name}` says what it is for")
        audience = next((line for line in lines if AUDIENCE.match(line)), "")
        if not audience:
            findings.append(f"{rel}:{number}: `{name}` has no line saying who it is for, such as `For the operator.`")
        node.audiences[name] = audience[8:-1]
        described = {re.split(r"[\s=:(]", m.group(1).lstrip("*"))[0] for m in map(ARGUMENT.match, lines) if m}
        node.operations[name] = f"{name}{signature}: {purpose}"
        node.arguments[name] = _arguments(signature)
        node.signatures[name] = signature.strip()
        for argument in node.arguments[name]:
            if argument not in described:
                findings.append(f"{rel}:{number}: `{name}` takes `{argument}`, and no line - `{argument}`: says what it is")
        node.fields += [a for a in node.arguments[name] if a[0].isalpha() and a not in node.fields]
    return findings


def _page(root: Path, path: Path, link: str) -> str:
    target = (path.parent / link.split("#")[0]).resolve()
    if target.suffix != ".md" or not target.is_relative_to(root.resolve()):
        return ""
    return target.relative_to(root.resolve()).as_posix().removesuffix(".md")


def parse_node(root: Path, path: Path, text: str) -> tuple[Node, list[str]]:
    rel = path.relative_to(root).as_posix()
    findings: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines) and lines[i].strip() and not lines[i].startswith("#"):
        findings.append(f"{rel}:{i + 1}: a page starts at its `# ` heading and holds no header, since every page binds the code: `{lines[i]}`")
        i += 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    concept = lines[i][2:].strip() if i < len(lines) and lines[i].startswith("# ") else ""
    statement = ""
    if not concept:
        findings.append(f"{rel}: the `# ` heading that opens the page names the concept")
    else:
        i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1
        statement = lines[i].strip() if i < len(lines) and not lines[i].startswith("#") else ""
        if not NAME.match(concept) or len(concept.split()) > 3:
            findings.append(f"{rel}: a concept is one to three words, the first capitalised: `{concept}`")
        if path.stem != slug(concept):
            findings.append(f"{rel}: the concept `{concept}` lives in `{slug(concept)}.md`")
        if not statement:
            findings.append(f"{rel}: the line under `# {concept}` is its statement")
    node = Node(
        name=rel.removesuffix(".md"),
        path=rel,
        concept=concept,
        statement=statement,
    )
    node.fields = _fields(lines)
    sections = _sections(lines, i)
    for required in REQUIRED:
        if not sections.get(required):
            findings.append(f"{rel}: `## {required.capitalize()}` is required and holds text")
    if "/" in node.name and not (sections.get("contract") or sections.get("feature")):
        findings.append(f"{rel}: a concept states its interface under `## Contract`, `## Feature` or both")
    if "/" not in node.name and node.name != "index":
        for needed in SYSTEM_REQUIRED:
            if not sections.get(needed):
                findings.append(f"{rel}: a system page needs `## {needed.capitalize()}`")
        if not any(line.startswith("```mermaid") for line in lines):
            findings.append(f"{rel}: a system page draws its parts in a ```mermaid diagram")
    if "/" not in node.name and node.name != "index":
        rows = [(n, row.strip()) for n, row in sections.get("interfaces", []) if row.startswith("|")]
        for (number, row), (_, after) in zip(rows, [*rows[1:], (0, "")]):
            if TABLE_RULE.match(row) or TABLE_RULE.match(after):
                continue
            pages = [page for page in (_page(root, path, link) for link in LINK.findall(row)) if page]
            if not pages:
                findings.append(f"{rel}:{number}: an `Interfaces` row links the page that states what crosses")
            node.interfaces.append((number, pages))
        group = ""
        for _, line in sections.get("parts", []):
            if line.startswith("### "):
                group = slug(line[4:].strip())
                node.groups.setdefault(group, [])
            elif group:
                node.groups[group] += [page for page in (_page(root, path, link) for link in LINK.findall(line)) if page]
    findings += _contract(rel, sections.get("contract", []), node)
    node.states = _states(sections.get("feature", []))
    node.never_knows = " ".join(line.strip() for _, line in sections.get("never knows", []))
    for section in DEFINING:
        for number, line in sections.get(section, []):
            match = DEFINITION.match(line)
            if not match or not NAME.match(match.group(1)) or len(match.group(1).split()) > 3:
                findings.append(f"{rel}:{number}: a `{section.capitalize()}` line is `- **Name**: what it means`, one to three words")
                continue
            getattr(node, section)[match.group(1)] = match.group(2)
    for old, now in RENAMED.items():
        if old in sections:
            findings.append(f"{rel}: no page holds `## {old.capitalize()}`: {now}")
    for section, body in sections.items():
        for number, line in body:
            for link in LINK.findall(line):
                if link.startswith("#"):
                    continue
                target = (path.parent / link.split("#")[0]).resolve()
                if _is_manual(root, target):
                    if not target.is_file():
                        findings.append(f"{rel}:{number}: `{link}` is no manual of the system")
                    continue
                if _is_group_index(root, target):
                    if not target.is_file():
                        findings.append(f"{rel}:{number}: `{link}` is no index of a group folder")
                    continue
                if _is_product_page(root, target):
                    if not target.is_file():
                        findings.append(f"{rel}:{number}: `{link}` is no product page on disk")
                    continue
                if target.suffix != ".md" or not target.is_relative_to(root.resolve()):
                    findings.append(f"{rel}:{number}: `{link}` is no page of the tree")
                    continue
                node.links.append(target.relative_to(root.resolve()).as_posix().removesuffix(".md"))
            if section == "shape":
                continue
            node.cited += [(number, c) for c in _cited(line)]
            if section in DEFINING or section == "invariants":
                continue
            node.bold += [(number, b) for b in BOLD.findall(line) if not b.endswith(".")]
    return node, findings


def _is_manual(root: Path, path: Path) -> bool:
    parts = path.resolve().relative_to(root.resolve()).parts if path.resolve().is_relative_to(root.resolve()) else ()
    return len(parts) in (3, 4) and parts[1] == "manuals" and path.suffix == ".md"


def _is_group_index(root: Path, path: Path) -> bool:
    parts = path.resolve().relative_to(root.resolve()).parts if path.resolve().is_relative_to(root.resolve()) else ()
    return len(parts) in (2, 3) and parts[-2] != "manuals" and parts[-1] == "index.md"


def _is_product_page(root: Path, path: Path) -> bool:
    """True for a product page, manual, milestone doc, or HTML mockup under a sibling `products/` tree."""
    target = path.resolve()
    if target.suffix not in (".md", ".html"):
        return False
    for ancestor in root.resolve().parents[:4]:
        products = ancestor / "products"
        if products.is_dir() and target.is_relative_to(products):
            return True
    return False


def _is_technical_spec(root: Path, path: Path) -> bool:
    """True for promoted milestone `target/systems/` specs carrying YAML `kind: technical` frontmatter."""
    parts = path.resolve().relative_to(root.resolve()).parts if path.resolve().is_relative_to(root.resolve()) else ()
    if len(parts) < 2 or path.suffix != ".md":
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return False
    for line in lines[1:25]:
        stripped = line.strip()
        if stripped == "---":
            return False
        if stripped == "kind: technical":
            return True
    return False


def _cited(line: str) -> list[str]:
    match = DEFINITION.match(line)
    text = match.group(2) if match else ANCHOR.sub("", LIST_MARK.sub("", line))
    cited: list[str] = []
    for code in CODE.findall(text):
        head = re.split(r"[\s(:]", code.strip())[0].strip("\"'),;")
        if head and head[0].isalpha() and not head.isupper() and not any(c in head for c in "./=<>{}[]$0123456789"):
            cited.append(head)
    return cited


def _shape_findings(tree: Tree) -> list[str]:
    findings: list[str] = []
    defined: dict[str, str] = {}
    pages = {_key(node.concept): name for name, node in tree.nodes.items()}
    for name, node in tree.nodes.items():
        parts = name.split("/")
        if len(parts) > 3:
            findings.append(f"{node.path}: a concept page sits in its system's folder or in one group folder under it")
        elif len(parts) >= 2 and parts[0] not in tree.nodes:
            findings.append(f"{node.path}: the folder `{parts[0]}/` has no system page `{parts[0]}.md`")
        elif len(parts) == 3 and parts[1] not in tree.nodes[parts[0]].groups:
            findings.append(f"{node.path}: the folder `{parts[1]}/` has no `###` heading under `## Parts` of `{parts[0]}.md`")
        elif len(parts) == 3 and name not in tree.nodes[parts[0]].groups[parts[1]]:
            findings.append(f"{node.path}: `{parts[0]}.md` links it under no `###` heading of its folder `{parts[1]}/`")
        for group, listed in node.groups.items():
            for page in listed:
                if page in tree.nodes and page.split("/")[:-1] != [name, group]:
                    findings.append(f"{node.path}: `{page}.md` is listed under the group `{group}` and lives outside `{name}/{group}/`")
    folders: dict[str, int] = {}
    for name in tree.nodes:
        if "/" in name:
            folders[name.rsplit("/", 1)[0]] = folders.get(name.rsplit("/", 1)[0], 0) + 1
    for folder, count in sorted(folders.items()):
        if count > FOLDER_PAGES:
            findings.append(f"{folder}/: {count} pages side by side, and a reader holds {FOLDER_PAGES}: group them in folders named under `## Parts`")
    for name, node in tree.nodes.items():
        for named in node.named():
            if named != node.concept and pages.get(_key(named)) in node.links:
                continue
            if _key(named) in defined:
                findings.append(f"{node.path}: `{named}` is already defined in `{defined[_key(named)]}`")
            defined.setdefault(_key(named), name)
    for name, node in tree.nodes.items():
        for link in node.links:
            if link not in tree.nodes:
                findings.append(f"{node.path}: it links `{link}.md`, a page the tree lacks")
        known = {_key(n) for other in tree.system_nodes(name) for n in tree.nodes[other].named()}
        citable = tree.citable(name)
        fields = tree.fields(name)
        for number, cited in dict.fromkeys(node.cited):
            if cited not in fields and unknown_words(cited, citable):
                findings.append(f"{node.path}:{number}: `{cited}` is cited and no `{node.system}` page defines it")
        for number, bold in node.bold:
            if _key(bold) not in known:
                findings.append(f"{node.path}:{number}: **{bold}** is no name the `{node.system}` pages define")
    for system in {n.split("/")[0] for n in tree.nodes if n.split("/")[0] in tree.nodes}:
        reached = set(tree.reading_order(system))
        crossed = {page for _, pages in tree.nodes[system].interfaces for page in pages}
        for name in tree.nodes:
            if name.split("/")[0] == system and name != system and name not in crossed:
                findings.append(f"{tree.nodes[name].path}: no row of `{system}.md`'s `Interfaces` names it")
            if name.split("/")[0] == system and name not in reached:
                findings.append(f"{tree.nodes[name].path}: no link from `{system}.md` reaches it")
    return findings


def _built_on(tree: Tree, system: str) -> list[str]:
    node = tree.nodes[system]
    outside = {_key(name) for name in node.outside}
    return [k for k in dict.fromkeys(node.links) if "/" not in k and k != system and k in tree.nodes and _key(tree.nodes[k].concept) in outside]


def _prose(text: str) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            lines.append((number, LINKED.sub(" ", CODE.sub(" ", line))))
    return lines


def _borrowed_findings(tree: Tree) -> list[str]:
    findings: list[str] = []
    systems = [name for name in tree.nodes if "/" not in name]
    for system in systems:
        lent = [tree.nodes[n] for base in _built_on(tree, system) for n in tree.nodes if n.startswith(f"{base}/")]
        if not lent:
            continue
        uses = {n.name: re.compile(r"\b" + r"\s+".join(map(re.escape, n.concept.split())) + r"s?\b", re.IGNORECASE) for n in lent}
        for name, node in tree.nodes.items():
            if name.split("/")[0] != system:
                continue
            prose = _prose((tree.root / node.path).read_text(encoding="utf-8"))
            for other in lent:
                if other.name in node.links:
                    continue
                number = next((n for n, line in prose if uses[other.name].search(line)), None)
                if number is not None:
                    findings.append(f"{node.path}:{number}: `{other.concept}` is a concept of `{other.system}`, and the page links `{other.path}` nowhere")
    return findings


def _manual_findings(tree: Tree) -> list[str]:
    findings: list[str] = []
    for path in sorted(tree.root.glob("*/manuals/**/*.md")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for link, anchor in ITEM_LINK.findall(line):
                target = (path.parent / link).resolve()
                page = target.relative_to(tree.root.resolve()).as_posix().removesuffix(".md") if target.is_relative_to(tree.root.resolve()) else ""
                if page in tree.nodes and anchor not in {name.lower() for name in tree.nodes[page].operations}:
                    where = f"{path.relative_to(tree.root).as_posix()}:{number}"
                    findings.append(f"{where}: `{link}#{anchor}` reaches no `Contract` item of `{tree.nodes[page].path}`")
    return findings


def _index_findings(tree: Tree) -> list[str]:
    findings: list[str] = []
    folders: dict[str, list[str]] = {}
    for name in tree.nodes:
        parts = name.split("/")
        if len(parts) == 2:
            folders.setdefault(parts[0], []).append(parts[1])
        elif len(parts) == 3:
            folders.setdefault(parts[0], [])
            if f"{parts[1]}/index" not in folders[parts[0]]:
                folders[parts[0]].append(f"{parts[1]}/index")
            folders.setdefault(f"{parts[0]}/{parts[1]}", []).append(parts[2])
    manuals = {f"{path.parts[-3]}/manuals/{path.name}" for path in tree.root.glob("*/manuals/*.md")}
    for folder, pages in sorted(folders.items()):
        rel = f"{folder}/index.md"
        path = tree.root / rel
        if not path.is_file():
            findings.append(f"{rel}: a folder holds an index that says what it groups and when to read each page")
            continue
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not lines or not lines[0].startswith("# ") or slug(lines[0][2:].strip()) != folder.rsplit("/", 1)[-1]:
            findings.append(f"{rel}: its `#` heading is the folder's name, the system's or the one `## Parts` gives the group")
        if len(lines) < 2 or lines[1].startswith(("#", "-")):
            findings.append(f"{rel}: the line under the heading says what the folder groups")
        entries = {match.group(1): match.group(2) for match in map(INDEX_ENTRY.match, lines) if match}
        for page in sorted(pages):
            if f"{page}.md" not in entries:
                findings.append(f"{rel}: `{page}.md` has no line `- [Name]({page}.md): what it is. Read it when ...`")
            elif "Read it when " not in entries[f"{page}.md"]:
                findings.append(f"{rel}: the line of `{page}.md` says `Read it when ...`, so a reader picks a page before opening one")
        for entry in sorted(set(entries) - {f"{page}.md" for page in pages} - {m.removeprefix(f"{folder}/") for m in manuals}):
            findings.append(f"{rel}: `{entry}` is no page, group or manual of the folder")
    return findings


def parse_tree(root: Path) -> Tree:
    nodes: dict[str, Node] = {}
    findings: list[str] = []
    for path in sorted(root.rglob("*.md")):
        if _is_manual(root, path) or _is_group_index(root, path) or _is_technical_spec(root, path):
            continue
        node, found = parse_node(root, path, path.read_text(encoding="utf-8"))
        nodes[node.name] = node
        findings += found
    tree = Tree(root, nodes, findings)
    tree.findings += _shape_findings(tree) + _manual_findings(tree) + _index_findings(tree) + _borrowed_findings(tree)
    return tree


def outline(tree: Tree) -> str:
    lines: list[str] = []
    for system in sorted(n for n in tree.nodes if "/" not in n):
        lines.append(f"{tree.nodes[system].concept}: {tree.nodes[system].statement}")
        lines += [f"  {tree.nodes[n].concept}: {tree.nodes[n].statement}" for n in tree.reading_order(system)[1:]]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    commands = ("check", "outline", "dump", "words")
    if len(argv) < 2 or argv[0] not in commands or (argv[0] == "words" and len(argv) < 3):
        print(__doc__, file=sys.stderr)
        return 2
    tree = parse_tree(Path(argv[1]))
    if argv[0] == "check":
        print("\n".join(tree.findings) or f"ok: {len(tree.nodes)} pages")
        return 1 if tree.findings else 0
    if argv[0] == "outline":
        print(outline(tree))
        return 0
    if argv[0] == "dump":
        print(json.dumps({name: asdict(node) for name, node in tree.nodes.items()}, indent=2))
        return 0
    if argv[2] not in tree.nodes:
        print(f"no page `{argv[2]}` in {argv[1]}", file=sys.stderr)
        return 1
    print("\n".join(sorted(tree.vocabulary(argv[2]))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
