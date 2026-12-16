"""Read the typescript code of a system for the guard."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Literal

from tree_sitter import Node

from code_model import Code, Owner
from syntax_tree import name, parsed, place, text, walk

CLASS_KINDS = frozenset({"class_declaration", "abstract_class_declaration"})
FUNCTION_KINDS = frozenset({"function_declaration", "generator_function_declaration", "function_signature"})
FUNCTION_VALUES = frozenset({"arrow_function", "function_expression", "function", "generator_function"})
METHOD_KINDS = frozenset({"method_definition", "abstract_method_signature"})
IDENTIFIERS = frozenset(
    {
        "identifier",
        "type_identifier",
        "property_identifier",
        "private_property_identifier",
        "shorthand_property_identifier",
        "shorthand_property_identifier_pattern",
    }
)
OPTION_CALLS = frozenset({"option", "requiredOption"})
ENVIRONMENT_ROOTS = frozenset({"process", "Bun"})
FLAG = re.compile(r"(?<![\w-])--[A-Za-z0-9][\w-]*")
WORD = re.compile(r"[A-Za-z][\w-]*")

Classes = dict[str, list[tuple[str, Node]]]
Kind = Literal["class", "function", "method"]


def _string(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "string" or (node.type == "template_string" and not any(c.type == "template_substitution" for c in node.named_children)):
        return text(node)[1:-1]
    return None


def _line(node: Node) -> int:
    return node.start_point[0] + 1


def _binding(node: Node | None) -> Node | None:
    if node is None:
        return None
    if node.type in {"assignment_pattern", "object_assignment_pattern"}:
        return _binding(node.child_by_field_name("left"))
    if node.type in {"identifier", "shorthand_property_identifier_pattern"}:
        return node
    return None


def _pattern_names(pattern: Node) -> dict[str, int]:
    found: dict[str, int] = {}
    for child in pattern.named_children:
        if child.type == "pair_pattern":
            bound = _binding(child.child_by_field_name("value"))
        elif child.type == "rest_pattern":
            bound = _binding(child.named_children[0]) if child.named_children else None
        else:
            bound = _binding(child)
        if bound is not None:
            found[text(bound)] = _line(bound)
    return found


def _parameter(node: Node) -> dict[str, int]:
    if node.type == "identifier":
        return {text(node): _line(node)}
    pattern = node.child_by_field_name("pattern")
    if pattern is None:
        return {}
    if pattern.type == "identifier":
        return {text(pattern): _line(pattern)}
    if pattern.type == "rest_pattern" and pattern.named_children and pattern.named_children[0].type == "identifier":
        return {text(pattern.named_children[0]): _line(pattern)}
    if pattern.type == "object_pattern":
        return _pattern_names(pattern)
    return {}


def _parameters(node: Node) -> dict[str, int]:
    single = node.child_by_field_name("parameter")
    if single is not None:
        return _parameter(single)
    found: dict[str, int] = {}
    listed = node.child_by_field_name("parameters")
    for child in listed.named_children if listed is not None else []:
        found.update(_parameter(child))
    return found


def _member_name(node: Node) -> str:
    member = node.child_by_field_name("name")
    if member is None:
        return ""
    return _string(member) or text(member)


def _hidden(node: Node) -> bool:
    member = node.child_by_field_name("name")
    if member is not None and member.type == "private_property_identifier":
        return True
    return any(c.type == "accessibility_modifier" and text(c) in {"private", "protected"} for c in node.children)


def _members(cls: Node) -> list[Node]:
    body = cls.child_by_field_name("body")
    return list(body.named_children) if body is not None else []


def _constructor(cls: Node) -> Node | None:
    return next((m for m in _members(cls) if m.type == "method_definition" and _member_name(m) == "constructor"), None)


def _static(node: Node) -> bool:
    return any(c.type == "static" for c in node.children)


def _public_fields(cls: Node) -> dict[str, int]:
    return {
        _member_name(m): _line(m)
        for m in _members(cls)
        if m.type == "public_field_definition" and not _hidden(m) and not _static(m)
    }


def _signature_fields(body: Node | None) -> dict[str, int]:
    members = body.named_children if body is not None else []
    return {_member_name(m): _line(m) for m in members if m.type == "property_signature"}


def _base_names(cls: Node) -> list[str]:
    found: list[str] = []
    for heritage in cls.named_children:
        if heritage.type != "class_heritage":
            continue
        for clause in heritage.named_children:
            value = clause.child_by_field_name("value") if clause.type == "extends_clause" else None
            if value is not None:
                found.append(text(value.child_by_field_name("property")) if value.type == "member_expression" else text(value))
    return found


def _bases(cls: Node, classes: Classes, seen: frozenset[str]) -> list[Node]:
    return [node for base in _base_names(cls) if base not in seen for _, node in classes.get(base, [])]


def _class_parameters(cls: Node, classes: Classes, seen: frozenset[str] = frozenset()) -> dict[str, int]:
    constructor = _constructor(cls)
    if constructor is not None:
        return _parameters(constructor)
    inherited: dict[str, int] = {}
    for base in _bases(cls, classes, seen | {name(cls)}):
        inherited.update(_class_parameters(base, classes, seen | {name(cls)}))
    return {**inherited, **{n: line for n, line in _public_fields(cls).items() if not n.startswith("_")}}


def _public_methods(cls: Node) -> dict[str, Node]:
    return {_member_name(m): m for m in _members(cls) if m.type in METHOD_KINDS and not _hidden(m) and _member_name(m) != "constructor"}


def _class_methods(cls: Node, classes: Classes, seen: frozenset[str] = frozenset()) -> frozenset[str]:
    held = frozenset(_public_methods(cls))
    for base in _bases(cls, classes, seen | {name(cls)}):
        held |= _class_methods(base, classes, seen | {name(cls)})
    return held


def _collect(trees: list[tuple[str, Node]]) -> Classes:
    classes: Classes = {}
    for rel, root in trees:
        for node in walk(root):
            if node.type in CLASS_KINDS and name(node):
                classes.setdefault(name(node), []).append((place(rel, node), node))
    return classes


def _type_parameters(node: Node) -> dict[str, int] | None:
    if node.type == "interface_declaration":
        return _signature_fields(node.child_by_field_name("body"))
    if node.type == "enum_declaration":
        return {}
    value = node.child_by_field_name("value")
    if node.type == "type_alias_declaration" and value is not None and value.type == "object_type":
        return _signature_fields(value)
    return None


def _function_name(node: Node) -> str:
    if node.type == "variable_declarator":
        value = node.child_by_field_name("value")
        return name(node) if value is not None and value.type in FUNCTION_VALUES else ""
    if node.type in FUNCTION_KINDS:
        return name(node)
    if node.type in METHOD_KINDS or node.type == "method_signature":
        return "" if _member_name(node) == "constructor" else _member_name(node)
    return ""


def _function_parameters(node: Node) -> dict[str, int]:
    value = node.child_by_field_name("value") if node.type == "variable_declarator" else node
    return _parameters(value) if value is not None else {}


def _flag_names(first: str) -> list[str]:
    found = FLAG.findall(first)
    if found or first.startswith("-"):
        return found
    word = WORD.match(first)
    return [f"--{word.group(0)}"] if word else []


def _first_argument(call: Node) -> Node | None:
    arguments = call.child_by_field_name("arguments")
    return arguments.named_children[0] if arguments is not None and arguments.named_children else None


def _method(call: Node) -> str:
    function = call.child_by_field_name("function")
    if function is not None and function.type == "member_expression":
        return text(function.child_by_field_name("property"))
    return ""


def _environment_holder(node: Node | None, roots: frozenset[str]) -> bool:
    if node is None or node.type != "member_expression" or text(node.child_by_field_name("property")) != "env":
        return False
    root = node.child_by_field_name("object")
    return root is not None and (text(root) in roots or (root.type == "meta_property" and roots == ENVIRONMENT_ROOTS))


def _key(pair: Node) -> str:
    key = pair.child_by_field_name("key")
    return (_string(key) or text(key)) if key is not None else ""


def _parse_args_flags(call: Node, where: str, code: Code) -> None:
    first = _first_argument(call)
    if first is None or first.type != "object":
        return
    for pair in first.named_children:
        value = pair.child_by_field_name("value")
        if pair.type == "pair" and _key(pair) == "options" and value is not None and value.type == "object":
            for option in value.named_children:
                if option.type == "pair" and _key(option):
                    code.flags.setdefault(f"--{_key(option)}", where)


def _call_surface(node: Node, where: str, code: Code) -> None:
    function = node.child_by_field_name("function")
    method = _method(node)
    first = _string(_first_argument(node))
    if method in OPTION_CALLS and first is not None:
        for flag in _flag_names(first):
            code.flags.setdefault(flag, where)
    if method == "parseArgs" or text(function) == "parseArgs":
        _parse_args_flags(node, where, code)
    holder = function.child_by_field_name("object") if function is not None and function.type == "member_expression" else None
    if method == "get" and first is not None and _environment_holder(holder, frozenset({"Deno"})):
        code.environment.setdefault(first, where)


def _surface(node: Node, where: str, code: Code) -> None:
    if node.type == "call_expression":
        _call_surface(node, where, code)
    elif node.type == "new_expression":
        first = _string(_first_argument(node))
        if text(node.child_by_field_name("constructor")) == "Option" and first is not None:
            for flag in _flag_names(first):
                code.flags.setdefault(flag, where)
    elif node.type == "member_expression":
        prop = node.child_by_field_name("property")
        if _environment_holder(node.child_by_field_name("object"), ENVIRONMENT_ROOTS) and prop is not None:
            code.environment.setdefault(text(prop), where)
    elif node.type == "subscript_expression":
        key = _string(node.child_by_field_name("index"))
        if _environment_holder(node.child_by_field_name("object"), ENVIRONMENT_ROOTS) and key is not None:
            code.environment.setdefault(key, where)


def _visit(rel: str, node: Node, code: Code) -> None:
    where = place(rel, node)
    if node.type in IDENTIFIERS:
        code.names.add(text(node))
    literal = _string(node)
    if literal is not None:
        code.literals.add(literal)
    called = _function_name(node)
    if called:
        code.callables.setdefault(called, []).append((where, frozenset(_function_parameters(node))))
    parameters = _type_parameters(node)
    if parameters is not None and name(node):
        code.callables.setdefault(name(node), []).append((where, frozenset(parameters)))
    _surface(node, where, code)


def read(top: Path, files: list[str], code: Code) -> None:
    trees = list(parsed(top, files))
    classes = _collect(trees)
    for rel, root in trees:
        for node in walk(root):
            _visit(rel, node, code)
    for defined in classes.values():
        for where, node in defined:
            code.callables.setdefault(name(node), []).append((where, frozenset(_class_parameters(node, classes))))
            code.methods[where] = _class_methods(node, classes)


def _exported(root: Node) -> Iterator[Node]:
    for statement in root.named_children:
        declaration = statement.child_by_field_name("declaration") if statement.type == "export_statement" else None
        if declaration is not None:
            yield declaration


def _own(owned: dict[str, Owner], key: str, kind: Kind, rel: str, parameters: dict[str, int]) -> None:
    last = key.rsplit(".", 1)[-1]
    if not last or last.startswith("_"):
        return
    known = owned.setdefault(key, Owner(kind, rel, {}))
    known.parameters.update({n: line for n, line in parameters.items() if not n.startswith("_")})


def _own_class(owned: dict[str, Owner], rel: str, cls: Node) -> None:
    constructor = _constructor(cls)
    parameters = _public_fields(cls) | (_parameters(constructor) if constructor is not None else {})
    _own(owned, name(cls), "class", rel, parameters)
    for method, node in _public_methods(cls).items():
        _own(owned, f"{name(cls)}.{method}", "method", rel, _parameters(node))


def _own_declaration(owned: dict[str, Owner], rel: str, declaration: Node) -> None:
    if declaration.type in CLASS_KINDS:
        _own_class(owned, rel, declaration)
    elif declaration.type in FUNCTION_KINDS:
        _own(owned, name(declaration), "function", rel, _parameters(declaration))
    elif declaration.type == "lexical_declaration":
        for declarator in declaration.named_children:
            if declarator.type == "variable_declarator" and _function_name(declarator):
                _own(owned, name(declarator), "function", rel, _function_parameters(declarator))
    else:
        parameters = _type_parameters(declaration)
        if parameters is not None:
            _own(owned, name(declaration), "class", rel, parameters)


def owners(top: Path, files: list[str]) -> dict[str, Owner]:
    owned: dict[str, Owner] = {}
    for rel, root in parsed(top, files):
        for declaration in _exported(root):
            _own_declaration(owned, rel, declaration)
    return owned


def _first_word(call: Node) -> str:
    words = (_string(_first_argument(call)) or "").split()
    return words[0] if words else ""


def _manifest_commands(manifest: Path) -> set[str]:
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return set()
    if not isinstance(data, dict):
        return set()
    binary, package = data.get("bin"), data.get("name")
    if isinstance(binary, dict):
        return {key for key in binary if isinstance(key, str)}
    if isinstance(binary, str) and isinstance(package, str) and package:
        return {package.rsplit("/", 1)[-1]}
    return set()


def _holds(folder: PurePosixPath, files: list[str]) -> bool:
    return any(folder == PurePosixPath(".") or folder in PurePosixPath(rel).parents for rel in files)


def commands(top: Path, listed: list[str], files: list[str]) -> set[str]:
    found: set[str] = set()
    for _, root in parsed(top, files):
        for node in walk(root):
            if node.type == "call_expression" and _method(node) == "command":
                found.add(_first_word(node))
    for rel in listed:
        folder = PurePosixPath(rel).parent
        if PurePosixPath(rel).name == "package.json" and _holds(folder, files):
            found |= _manifest_commands(top / rel)
    return found - {""}
