"""Read the go code of a system for the guard."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from tree_sitter import Node

from code_model import Code, Owner
from syntax_tree import name, parsed, place, text, walk

TEST_SUFFIX = "_test.go"
FLAG_PACKAGES = frozenset({"flag", "pflag"})
FLAG_SETS = frozenset({"Flags", "PersistentFlags"})
FLAG_KINDS = (
    "Bool", "Int", "Int64", "Uint", "Uint64", "String", "Float64", "Duration", "StringSlice", "StringArray",
    "Count", "Var", "Func", "BoolFunc", "TextVar",
)
FLAG_CALLS = frozenset(kind + suffix for kind in FLAG_KINDS for suffix in ("", "Var", "P", "VarP"))
ENVIRONMENT_CALLS = frozenset({"Getenv", "LookupEnv"})
STRINGS = frozenset({"interpreted_string_literal", "raw_string_literal"})
IDENTIFIERS = frozenset({"identifier", "type_identifier", "field_identifier", "package_identifier"})
DEFINITIONS = frozenset({"function_declaration", "method_declaration"})


@dataclass
class _Index:
    functions: dict[str, dict[str, int]] = field(default_factory=dict)
    specs: dict[str, list[tuple[str, Node]]] = field(default_factory=dict)
    methods: dict[str, dict[str, list[tuple[str, Node]]]] = field(default_factory=dict)


def _public(identifier: str) -> bool:
    return identifier[:1].isupper()


def _units(top: Path, files: list[str]) -> list[tuple[str, Node]]:
    return list(parsed(top, [rel for rel in files if not rel.endswith(TEST_SUFFIX)]))


def _type_name(node: Node | None) -> str:
    while node is not None:
        if node.type == "type_identifier":
            return text(node)
        if node.type == "pointer_type" and node.named_children:
            node = node.named_children[0]
        elif node.type == "generic_type":
            node = node.child_by_field_name("type")
        else:
            return ""
    return ""


def _parameters(node: Node) -> dict[str, int]:
    found: dict[str, int] = {}
    listed = node.child_by_field_name("parameters")
    for child in listed.named_children if listed is not None else []:
        if child.type in {"parameter_declaration", "variadic_parameter_declaration"}:
            for one in child.children_by_field_name("name"):
                found.setdefault(text(one), one.start_point[0] + 1)
    return found


def _receiver(node: Node) -> str:
    receiver = node.child_by_field_name("receiver")
    declared = receiver.named_children[0] if receiver is not None and receiver.named_children else None
    return _type_name(declared.child_by_field_name("type")) if declared is not None else ""


def _index(units: list[tuple[str, Node]]) -> _Index:
    index = _Index()
    for rel, root in units:
        for node in root.named_children:
            if node.type == "function_declaration":
                index.functions.setdefault(name(node), {}).update(_parameters(node))
            elif node.type == "method_declaration" and _receiver(node):
                index.methods.setdefault(_receiver(node), {}).setdefault(name(node), []).append((rel, node))
            elif node.type == "type_declaration":
                for spec in node.named_children:
                    if spec.type == "type_spec":
                        index.specs.setdefault(name(spec), []).append((rel, spec))
    return index


def _struct(spec: Node) -> Node | None:
    body = spec.child_by_field_name("type")
    return body if body is not None and body.type == "struct_type" else None


def _fields(spec: Node) -> tuple[dict[str, int], list[str]]:
    exported: dict[str, int] = {}
    embedded: list[str] = []
    struct = _struct(spec)
    for node in walk(struct) if struct is not None else []:
        if node.type != "field_declaration":
            continue
        names = node.children_by_field_name("name")
        if names:
            exported.update({text(one): one.start_point[0] + 1 for one in names if _public(text(one))})
        else:
            embedded.append(_type_name(node.child_by_field_name("type")))
    return exported, embedded


def _interface_methods(spec: Node) -> frozenset[str]:
    body = spec.child_by_field_name("type")
    if body is None or body.type != "interface_type":
        return frozenset()
    return frozenset(text(node.child_by_field_name("name")) for node in body.named_children if node.type == "method_elem")


def _method_set(type_name: str, spec: Node, index: _Index, seen: frozenset[str]) -> frozenset[str]:
    found = _interface_methods(spec) | frozenset(index.methods.get(type_name, {}))
    found = frozenset(method for method in found if _public(method))
    for parent in _fields(spec)[1]:
        if parent and parent not in seen:
            for _, base in index.specs.get(parent, []):
                if _struct(base) is not None:
                    found |= _method_set(parent, base, index, seen | {type_name})
    return found


def _type_parameters(type_name: str, spec: Node, index: _Index) -> frozenset[str]:
    if _struct(spec) is None:
        return frozenset()
    constructor = index.functions.get(f"New{type_name}")
    return frozenset(constructor) if constructor is not None else frozenset(_fields(spec)[0])


def _unquote(node: Node) -> str:
    return text(node)[1:-1]


def _first_string(call: Node) -> str | None:
    arguments = call.child_by_field_name("arguments")
    for argument in arguments.named_children if arguments is not None else []:
        if argument.type in STRINGS:
            return _unquote(argument)
    return None


def _assigned(node: Node) -> list[tuple[Node, Node]]:
    if node.type == "var_spec":
        right = node.child_by_field_name("value")
        return list(zip(node.children_by_field_name("name"), right.named_children, strict=False)) if right is not None else []
    if node.type in {"short_var_declaration", "assignment_statement"}:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is not None and right is not None:
            return list(zip(left.named_children, right.named_children, strict=False))
    return []


def _flag_source(node: Node) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function")
    if function is None or function.type != "selector_expression":
        return False
    called = text(function.child_by_field_name("field"))
    package = text(function.child_by_field_name("operand"))
    return called in FLAG_SETS or (called == "NewFlagSet" and package in FLAG_PACKAGES)


def _flag_variables(root: Node) -> set[str]:
    return {text(left) for node in walk(root) for left, right in _assigned(node) if left.type == "identifier" and _flag_source(right)}


def _surface(call: Node, where: str, variables: set[str], code: Code) -> None:
    function = call.child_by_field_name("function")
    literal = _first_string(call)
    if function is None or function.type != "selector_expression" or literal is None:
        return
    operand, called = function.child_by_field_name("operand"), text(function.child_by_field_name("field"))
    if operand is None:
        return
    if called in ENVIRONMENT_CALLS and text(operand) == "os":
        code.environment.setdefault(literal, where)
    elif called in FLAG_CALLS and (text(operand) in FLAG_PACKAGES or text(operand) in variables or _flag_source(operand)):
        code.flags.setdefault(f"--{literal}", where)


def _read_file(rel: str, root: Node, code: Code) -> None:
    variables = _flag_variables(root)
    for node in walk(root):
        if node.type in IDENTIFIERS:
            code.names.add(text(node))
        elif node.type in STRINGS:
            code.literals.add(_unquote(node))
        elif node.type == "call_expression":
            _surface(node, place(rel, node), variables, code)
        elif node.type in DEFINITIONS:
            code.callables.setdefault(name(node), []).append((place(rel, node), frozenset(_parameters(node))))


def read(top: Path, files: list[str], code: Code) -> None:
    units = _units(top, files)
    for rel, root in units:
        _read_file(rel, root, code)
    index = _index(units)
    for type_name, defined in index.specs.items():
        for rel, spec in defined:
            where = place(rel, spec)
            code.callables.setdefault(type_name, []).append((where, _type_parameters(type_name, spec, index)))
            code.methods[where] = _method_set(type_name, spec, index, frozenset())


def _own(owned: dict[str, Owner], key: str, kind: Literal["class", "function", "method"], rel: str, parameters: dict[str, int]) -> None:
    if not all(_public(part) for part in key.split(".")):
        return
    known = owned.setdefault(key, Owner(kind, rel, {}))
    known.parameters.update({one: line for one, line in parameters.items() if not one.startswith("_")})


def owners(top: Path, files: list[str]) -> dict[str, Owner]:
    units = _units(top, files)
    index = _index(units)
    owned: dict[str, Owner] = {}
    for rel, root in units:
        for node in root.named_children:
            if node.type == "function_declaration":
                _own(owned, name(node), "function", rel, _parameters(node))
    for type_name, defined in index.specs.items():
        for rel, spec in defined:
            fields = _fields(spec)[0] if _struct(spec) is not None else {}
            _own(owned, type_name, "class", rel, {**index.functions.get(f"New{type_name}", {}), **fields})
    for type_name, methods in index.methods.items():
        if type_name in index.specs:
            for method, defined in methods.items():
                for rel, node in defined:
                    _own(owned, f"{type_name}.{method}", "method", rel, _parameters(node))
    return owned


def _uses(root: Node) -> set[str]:
    found: set[str] = set()
    for node in walk(root):
        if node.type != "keyed_element":
            continue
        key, value = node.child_by_field_name("key"), node.child_by_field_name("value")
        if key is None or value is None or text(key) != "Use" or not value.named_children:
            continue
        literal = value.named_children[0]
        if literal.type in STRINGS and _unquote(literal).split():
            found.add(_unquote(literal).split()[0])
    return found


def _package(root: Node) -> str:
    for node in root.named_children:
        if node.type == "package_clause":
            return text(node.named_children[0]) if node.named_children else ""
    return ""


def commands(top: Path, listed: list[str], files: list[str]) -> set[str]:
    found: set[str] = set()
    for rel, root in _units(top, files):
        folder = Path(rel).parent
        if _package(root) == "main" and folder != Path("."):
            found.add(folder.name)
        found |= _uses(root)
    return found
