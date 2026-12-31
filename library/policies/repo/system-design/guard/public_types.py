"""The public types a source file declares, read by a parser for its language.

Python goes through `ast`. Go, TypeScript and Rust go through tree-sitter grammars, which the guard
command installs with `uv run --with`. A file that does not parse yields the types the parser
recovered around the error.

- Python: a top-level class whose name has no leading underscore.
- Go: a top-level type whose name starts upper case, inside a `type ( ... )` group too.
- TypeScript: a class, interface, type alias or enum under `export`, `export default` included.
- Rust: a struct, enum, trait, type alias or union with a `pub` visibility, at the top of the file
  or inside a module, except a module under `#[cfg(test)]`.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

import tree_sitter_go
import tree_sitter_kotlin
import tree_sitter_rust
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

KOTLIN_KINDS = frozenset({"class_declaration", "object_declaration", "type_alias"})
KOTLIN_NON_PUBLIC = frozenset({"private", "protected"})

TS_KINDS = frozenset(
    {
        "class_declaration",
        "abstract_class_declaration",
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
    }
)
RUST_KINDS = frozenset({"struct_item", "enum_item", "trait_item", "type_item", "union_item"})


def _parse(language: object, text: str) -> Node:
    return Parser(Language(language)).parse(text.encode("utf-8")).root_node


def _name(node: Node) -> str | None:
    found = node.child_by_field_name("name")
    return found.text.decode("utf-8") if found is not None and found.text is not None else None


def _go(root: Node) -> Iterator[str]:
    for declaration in root.named_children:
        if declaration.type != "type_declaration":
            continue
        for spec in declaration.named_children:
            name = _name(spec)
            if name and name[0].isupper():
                yield name


def _typescript(root: Node) -> Iterator[str]:
    for statement in root.named_children:
        if statement.type != "export_statement":
            continue
        for declaration in statement.named_children:
            name = _name(declaration) if declaration.type in TS_KINDS else None
            if name:
                yield name


def _is_test_module(previous: Node | None) -> bool:
    text = previous.text.decode("utf-8") if previous is not None and previous.text is not None else ""
    return previous is not None and previous.type == "attribute_item" and "cfg(test)" in text.replace(" ", "")


def _rust(scope: Node) -> Iterator[str]:
    previous: Node | None = None
    for item in scope.named_children:
        if item.type == "mod_item" and not _is_test_module(previous):
            body = item.child_by_field_name("body")
            if body is not None:
                yield from _rust(body)
        elif item.type in RUST_KINDS and any(c.type == "visibility_modifier" for c in item.named_children):
            name = _name(item)
            if name:
                yield name
        previous = item


def _python(text: str) -> set[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    return {node.name for node in tree.body if isinstance(node, ast.ClassDef) and not node.name.startswith("_")}


def _kotlin(root: Node) -> Iterator[str]:
    for item in root.named_children:
        if item.type not in KOTLIN_KINDS:
            continue
        visibility = "public"
        for child in item.named_children:
            if child.type == "modifiers":
                for mod in child.named_children:
                    if mod.type == "visibility_modifier" and mod.text is not None:
                        visibility = mod.text.decode("utf-8").strip()
        if visibility in KOTLIN_NON_PUBLIC:
            continue
        for child in item.named_children:
            if child.type == "identifier" and child.text is not None:
                yield child.text.decode("utf-8")
                break


def public_types(suffix: str, text: str) -> set[str]:
    if suffix == ".py":
        return _python(text)
    if suffix == ".go":
        return set(_go(_parse(tree_sitter_go.language(), text)))
    if suffix == ".kt":
        return set(_kotlin(_parse(tree_sitter_kotlin.language(), text)))
    if suffix in (".ts", ".mts"):
        return set(_typescript(_parse(tree_sitter_typescript.language_typescript(), text)))
    if suffix == ".tsx":
        return set(_typescript(_parse(tree_sitter_typescript.language_tsx(), text)))
    if suffix == ".rs":
        return set(_rust(_parse(tree_sitter_rust.language(), text)))
    return set()
