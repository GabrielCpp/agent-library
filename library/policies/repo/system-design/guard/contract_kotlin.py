"""Read the kotlin code of a system for the guard."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from tree_sitter import Node

from code_model import Code, Owner
from syntax_tree import parsed, place, text, walk

TEST_SUFFIXES = ("Test.kt", "Tests.kt")
TYPE_DECLARATIONS = frozenset({"class_declaration", "object_declaration"})
NON_PUBLIC = frozenset({"private", "protected"})
ENVIRONMENT_CALLS = frozenset({"getenv"})
FLAG_CALLS = frozenset({"option", "flag"})
Kind = Literal["class", "function", "method"]


@dataclass
class _Index:
    types: dict[str, list[tuple[str, Node]]] = field(default_factory=dict)


def _line(node: Node) -> int:
    return node.start_point[0] + 1


def _direct_name(node: Node) -> str:
    for child in node.named_children:
        if child.type == "identifier":
            return text(child)
    return ""


def _visibility(node: Node) -> str:
    for child in node.named_children:
        if child.type == "modifiers":
            for mod in child.named_children:
                if mod.type == "visibility_modifier":
                    return text(mod).strip()
    return "public"


def _is_public(node: Node) -> bool:
    return _visibility(node) not in NON_PUBLIC


def _units(top: Path, files: list[str]) -> list[tuple[str, Node]]:
    return list(parsed(top, [rel for rel in files if not rel.endswith(TEST_SUFFIXES)]))


def _string(node: Node | None) -> str | None:
    if node is None or node.type != "string_literal":
        return None
    if any(c.type == "interpolation" for c in node.named_children):
        return None
    return "".join(text(c) for c in node.named_children if c.type == "string_content")


def _function_parameters(node: Node) -> dict[str, int]:
    found: dict[str, int] = {}
    for child in node.named_children:
        if child.type == "function_value_parameters":
            for param in child.named_children:
                if param.type == "parameter":
                    ident = next((c for c in param.named_children if c.type == "identifier"), None)
                    if ident is not None and not text(ident).startswith("_"):
                        found.setdefault(text(ident), _line(ident))
    return found


def _primary_parameters(node: Node) -> dict[str, int]:
    found: dict[str, int] = {}
    for child in node.named_children:
        if child.type == "primary_constructor":
            for params in child.named_children:
                if params.type == "class_parameters":
                    for param in params.named_children:
                        if param.type == "class_parameter":
                            ident = next((c for c in param.named_children if c.type == "identifier"), None)
                            if ident is not None and not text(ident).startswith("_"):
                                found.setdefault(text(ident), _line(ident))
    return found


def _class_body(node: Node) -> Node | None:
    for child in node.named_children:
        if child.type in {"class_body", "enum_class_body"}:
            return child
    return None


def _public_properties(node: Node) -> dict[str, int]:
    body = _class_body(node)
    if body is None:
        return {}
    found: dict[str, int] = {}
    for child in body.named_children:
        if child.type != "property_declaration" or not _is_public(child):
            continue
        for part in child.named_children:
            if part.type == "variable_declaration":
                ident = next((c for c in part.named_children if c.type == "identifier"), None)
                if ident is not None and not text(ident).startswith("_"):
                    found.setdefault(text(ident), _line(ident))
    return found


def _public_methods(node: Node) -> dict[str, Node]:
    body = _class_body(node)
    if body is None:
        return {}
    found: dict[str, Node] = {}
    for child in body.named_children:
        if child.type == "function_declaration" and _is_public(child):
            method_name = _direct_name(child)
            if method_name and not method_name.startswith("_"):
                found[method_name] = child
    return found


def _bases(node: Node) -> list[str]:
    found: list[str] = []
    for child in node.named_children:
        if child.type != "delegation_specifiers":
            continue
        for spec in child.named_children:
            if spec.type != "delegation_specifier":
                continue
            for item in walk(spec):
                if item.type == "user_type":
                    ident = next((c for c in item.named_children if c.type == "identifier"), None)
                    if ident is not None:
                        found.append(text(ident))
                    break
    return found


def _method_set(type_name: str, node: Node, index: _Index, seen: frozenset[str]) -> frozenset[str]:
    found = frozenset(_public_methods(node))
    for parent in _bases(node):
        if parent and parent not in seen:
            for _, base in index.types.get(parent, []):
                found |= _method_set(parent, base, index, seen | {type_name})
    return found


def _first_string(call: Node) -> str | None:
    for child in call.named_children:
        if child.type == "value_arguments":
            for arg in child.named_children:
                if arg.type == "value_argument":
                    for part in arg.named_children:
                        value = _string(part)
                        if value is not None:
                            return value
    return None


def _surface(call: Node, where: str, code: Code) -> None:
    if not call.named_children:
        return
    target = call.named_children[0]
    literal = _first_string(call)
    if literal is None:
        return
    if target.type == "navigation_expression":
        parts = [text(c) for c in target.named_children if c.type == "identifier"]
        if len(parts) >= 2 and parts[-1] in ENVIRONMENT_CALLS and parts[-2] == "System":
            code.environment.setdefault(literal, where)
        elif parts and parts[-1] in FLAG_CALLS and literal.startswith("--"):
            code.flags.setdefault(literal, where)
    elif target.type == "identifier":
        called = text(target)
        if called in ENVIRONMENT_CALLS:
            code.environment.setdefault(literal, where)
        elif called in FLAG_CALLS and literal.startswith("--"):
            code.flags.setdefault(literal, where)


def _index(units: list[tuple[str, Node]]) -> _Index:
    index = _Index()
    for rel, root in units:
        for node in root.named_children:
            if node.type in TYPE_DECLARATIONS:
                type_name = _direct_name(node)
                if type_name:
                    index.types.setdefault(type_name, []).append((rel, node))
    return index


def _read_file(rel: str, root: Node, code: Code) -> None:
    for node in walk(root):
        if node.type == "identifier":
            code.names.add(text(node))
        elif node.type == "string_literal":
            value = _string(node)
            if value is not None:
                code.literals.add(value)
        elif node.type == "call_expression":
            _surface(node, place(rel, node), code)
        elif node.type == "function_declaration":
            func_name = _direct_name(node)
            if func_name:
                code.callables.setdefault(func_name, []).append((place(rel, node), frozenset(_function_parameters(node))))


def read(top: Path, files: list[str], code: Code) -> None:
    units = _units(top, files)
    for rel, root in units:
        _read_file(rel, root, code)
    index = _index(units)
    for type_name, defined in index.types.items():
        for rel, node in defined:
            where = place(rel, node)
            params = _primary_parameters(node) or _public_properties(node)
            code.callables.setdefault(type_name, []).append((where, frozenset(params)))
            code.methods[where] = _method_set(type_name, node, index, frozenset())


def _own(owned: dict[str, Owner], key: str, kind: Kind, rel: str, parameters: dict[str, int]) -> None:
    if key.rsplit(".", 1)[-1].startswith("_"):
        return
    known = owned.setdefault(key, Owner(kind, rel, {}))
    known.parameters.update({one: line for one, line in parameters.items() if not one.startswith("_")})


def owners(top: Path, files: list[str]) -> dict[str, Owner]:
    owned: dict[str, Owner] = {}
    for rel, root in _units(top, files):
        for node in root.named_children:
            if node.type == "function_declaration" and _is_public(node):
                func_name = _direct_name(node)
                if func_name:
                    _own(owned, func_name, "function", rel, _function_parameters(node))
            elif node.type in TYPE_DECLARATIONS and _is_public(node):
                type_name = _direct_name(node)
                if not type_name:
                    continue
                _own(owned, type_name, "class", rel, {**_primary_parameters(node), **_public_properties(node)})
                for method_name, method_node in _public_methods(node).items():
                    _own(owned, f"{type_name}.{method_name}", "method", rel, _function_parameters(method_node))
    return owned


def commands(top: Path, listed: list[str], files: list[str]) -> set[str]:
    del top, listed, files
    return set()
