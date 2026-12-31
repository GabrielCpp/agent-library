"""Parse a Go, Rust or TypeScript file and walk what the parser found.

The grammars are the ones `public_types.py` reads. A file that does not parse yields the nodes the
parser recovered around the error.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import tree_sitter_go
import tree_sitter_kotlin
import tree_sitter_rust
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

GRAMMARS = {
    ".go": tree_sitter_go.language,
    ".kt": tree_sitter_kotlin.language,
    ".rs": tree_sitter_rust.language,
    ".ts": tree_sitter_typescript.language_typescript,
    ".mts": tree_sitter_typescript.language_typescript,
    ".tsx": tree_sitter_typescript.language_tsx,
}
HUMP = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def parse(suffix: str, text: str) -> Node:
    return Parser(Language(GRAMMARS[suffix]())).parse(text.encode("utf-8")).root_node


def parsed(top: Path, files: list[str]) -> Iterator[tuple[str, Node]]:
    for rel in files:
        try:
            text = (top / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        yield rel, parse(Path(rel).suffix, text)


def text(node: Node | None) -> str:
    return node.text.decode("utf-8") if node is not None and node.text is not None else ""


def name(node: Node) -> str:
    return text(node.child_by_field_name("name"))


def walk(node: Node) -> Iterator[Node]:
    yield node
    for child in node.named_children:
        yield from walk(child)


def place(rel: str, node: Node) -> str:
    return f"{rel}:{node.start_point[0] + 1}"


def kebab(identifier: str) -> str:
    return HUMP.sub("-", identifier).replace("_", "-").lower()
