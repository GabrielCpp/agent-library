"""Read the rust code of a system for the guard."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from tree_sitter import Node

from code_model import Code, Owner
from syntax_tree import kebab, name, parsed, place, text

FUNCTIONS = frozenset({"function_item", "function_signature_item"})
TYPES = frozenset({"struct_item", "enum_item", "trait_item"})
IDENTIFIERS = frozenset({"identifier", "type_identifier", "field_identifier"})
COMMENTS = frozenset({"line_comment", "block_comment"})
PARSER_ATTRIBUTES = frozenset({"arg", "clap"})
TEST_ATTRIBUTES = frozenset({"test", "tokio::test"})
CONSTRUCTOR = "new"
ENVIRONMENT_MACROS = frozenset({"env", "option_env"})
ENVIRONMENT_CALLS = frozenset({"var", "var_os"})
Kind = Literal["class", "function", "method"]
SUBCOMMAND = re.compile(r"\bSubcommand\b")


@dataclass
class _Found:
    types: list[tuple[str, Node]] = field(default_factory=list)
    impls: list[tuple[str, Node]] = field(default_factory=list)
    functions: list[tuple[str, Node]] = field(default_factory=list)


def _attribute_text(item: Node) -> str:
    return text(item).replace(" ", "")


def _attribute_name(item: Node) -> str:
    return _attribute_text(item).removeprefix("#[").split("(")[0].rstrip("]")


def _skipped(child: Node, attributes: list[Node]) -> bool:
    if child.type == "mod_item":
        return any("cfg(test)" in _attribute_text(item) for item in attributes)
    if child.type == "function_item":
        return any(_attribute_name(item) in TEST_ATTRIBUTES for item in attributes)
    return False


def _live(node: Node) -> Iterator[tuple[Node, list[Node]]]:
    pending: list[Node] = []
    for child in node.named_children:
        if child.type in COMMENTS:
            continue
        if not _skipped(child, pending):
            yield child, pending
        pending = [*pending, child] if child.type == "attribute_item" else []


def _each(node: Node) -> Iterator[tuple[Node, list[Node]]]:
    for child, attributes in _live(node):
        yield child, attributes
        yield from _each(child)


def _public(node: Node) -> bool:
    return any(child.type == "visibility_modifier" for child in node.named_children)


def _literal(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "string_literal":
        return text(node)[1:-1]
    if node.type == "raw_string_literal":
        return "".join(text(child) for child in node.named_children if child.type == "string_content")
    return None


def _parameters(function: Node) -> dict[str, int]:
    found: dict[str, int] = {}
    holder = function.child_by_field_name("parameters")
    for parameter in holder.named_children if holder is not None else []:
        pattern = parameter.child_by_field_name("pattern") if parameter.type == "parameter" else None
        if pattern is not None and pattern.type == "identifier" and text(pattern) != "self":
            found[text(pattern)] = parameter.start_point[0] + 1
    return found


def _type_name(node: Node | None) -> str:
    if node is None:
        return ""
    if node.type == "generic_type":
        return _type_name(node.child_by_field_name("type"))
    if node.type == "scoped_type_identifier":
        return name(node)
    return text(node) if node.type == "type_identifier" else ""


def _is_trait_impl(impl: Node) -> bool:
    return impl.child_by_field_name("trait") is not None


def _functions_in(node: Node) -> list[Node]:
    body = node.child_by_field_name("body")
    return [child for child, _ in _live(body) if child.type in FUNCTIONS] if body is not None else []


def _by_type(impls: list[tuple[str, Node]]) -> dict[str, list[tuple[str, Node]]]:
    grouped: dict[str, list[tuple[str, Node]]] = {}
    for rel, impl in impls:
        grouped.setdefault(_type_name(impl.child_by_field_name("type")), []).append((rel, impl))
    return grouped


def _constructor(type_name: str, impls: dict[str, list[tuple[str, Node]]]) -> dict[str, int] | None:
    for _, impl in impls.get(type_name, []):
        if not _is_trait_impl(impl):
            for function in _functions_in(impl):
                if name(function) == CONSTRUCTOR:
                    return _parameters(function)
    return None


def _public_fields(node: Node) -> dict[str, int]:
    body = node.child_by_field_name("body")
    fields = body.named_children if node.type == "struct_item" and body is not None else []
    return {
        name(one): one.start_point[0] + 1
        for one in fields
        if one.type == "field_declaration" and _public(one) and name(one)
    }


def _type_parameters(node: Node, impls: dict[str, list[tuple[str, Node]]]) -> frozenset[str]:
    if node.type != "struct_item":
        return frozenset()
    built = _constructor(name(node), impls)
    return frozenset(built if built is not None else _public_fields(node))


def _type_methods(node: Node, impls: dict[str, list[tuple[str, Node]]]) -> frozenset[str]:
    if node.type == "trait_item":
        return frozenset(name(function) for function in _functions_in(node))
    found: set[str] = set()
    for _, impl in impls.get(name(node), []):
        found.update(name(f) for f in _functions_in(impl) if _is_trait_impl(impl) or (_public(f) and name(f) != CONSTRUCTOR))
    return frozenset(found)


def _settings(item: Node) -> dict[str, str | None]:
    attribute = next((c for c in item.named_children if c.type == "attribute"), None)
    tree = attribute.child_by_field_name("arguments") if attribute is not None else None
    if attribute is None or tree is None or _attribute_name(item) not in PARSER_ATTRIBUTES:
        return {}
    settings: dict[str, str | None] = {}
    children = tree.children
    for index, child in enumerate(children):
        if child.type != "identifier":
            continue
        assigned = index + 2 < len(children) and children[index + 1].type == "="
        settings.setdefault(text(child), _literal(children[index + 2]) if assigned else None)
    return settings


def _flag_of(child: Node, attributes: list[Node]) -> str | None:
    for item in attributes:
        settings = _settings(item)
        if "long" in settings:
            return "--" + (settings["long"] or name(child).replace("_", "-"))
    return None


def _call_surface(rel: str, call: Node, code: Code) -> None:
    function = call.child_by_field_name("function")
    arguments = call.child_by_field_name("arguments")
    if function is None or arguments is None or not arguments.named_children:
        return
    value = _literal(arguments.named_children[0])
    if value is None:
        return
    where = place(rel, call)
    if function.type == "scoped_identifier" and name(function) in ENVIRONMENT_CALLS:
        if text(function.child_by_field_name("path")).split("::")[-1] == "env":
            code.environment.setdefault(value, where)
    elif function.type == "field_expression" and text(function.child_by_field_name("field")) == "long":
        code.flags.setdefault("--" + value, where)


def _macro_surface(rel: str, macro: Node, code: Code) -> None:
    called = text(macro.child_by_field_name("macro")).split("::")[-1]
    tree = next((c for c in macro.named_children if c.type == "token_tree"), None)
    if called in ENVIRONMENT_MACROS and tree is not None and tree.named_children:
        value = _literal(tree.named_children[0])
        if value is not None:
            code.environment.setdefault(value, place(rel, macro))


def _note(rel: str, child: Node, attributes: list[Node], found: _Found, code: Code) -> None:
    kind = child.type
    if kind in IDENTIFIERS:
        code.names.add(text(child))
    elif kind in ("string_literal", "raw_string_literal"):
        value = _literal(child)
        if value is not None:
            code.literals.add(value)
    elif kind in FUNCTIONS:
        code.callables.setdefault(name(child), []).append((place(rel, child), frozenset(_parameters(child))))
    elif kind in TYPES:
        found.types.append((rel, child))
    elif kind == "impl_item":
        found.impls.append((rel, child))
    elif kind in ("field_declaration", "enum_variant"):
        flag = _flag_of(child, attributes)
        if flag is not None:
            code.flags.setdefault(flag, place(rel, child))
    elif kind == "attribute_item":
        variable = _settings(child).get("env")
        if variable is not None:
            code.environment.setdefault(variable, place(rel, child))
    elif kind == "call_expression":
        _call_surface(rel, child, code)
    elif kind == "macro_invocation":
        _macro_surface(rel, child, code)


def read(top: Path, files: list[str], code: Code) -> None:
    found = _Found()
    for rel, root in parsed(top, files):
        for child, attributes in _each(root):
            _note(rel, child, attributes, found, code)
    impls = _by_type(found.impls)
    for rel, node in found.types:
        where = place(rel, node)
        code.callables.setdefault(name(node), []).append((where, _type_parameters(node, impls)))
        code.methods[where] = _type_methods(node, impls)


def _items(rel: str, scope: Node, found: _Found) -> None:
    for child, _ in _live(scope):
        body = child.child_by_field_name("body")
        if child.type == "mod_item" and body is not None:
            _items(rel, body, found)
        elif child.type in FUNCTIONS:
            found.functions.append((rel, child))
        elif child.type in TYPES:
            found.types.append((rel, child))
        elif child.type == "impl_item":
            found.impls.append((rel, child))


def _own(owned: dict[str, Owner], key: str, kind: Kind, where: str, parameters: dict[str, int]) -> None:
    if key.rsplit(".", 1)[-1].startswith("_"):
        return
    known = owned.setdefault(key, Owner(kind, where, {}))
    known.parameters.update({k: v for k, v in parameters.items() if not k.startswith("_")})


def _own_type(owned: dict[str, Owner], rel: str, node: Node, impls: dict[str, list[tuple[str, Node]]]) -> None:
    fields = _public_fields(node) if node.type == "struct_item" else {}
    built = _constructor(name(node), impls) if node.type == "struct_item" else None
    _own(owned, name(node), "class", rel, {**fields, **(built or {})})
    if node.type == "trait_item":
        for function in _functions_in(node):
            _own(owned, f"{name(node)}.{name(function)}", "method", rel, _parameters(function))


def _own_methods(owned: dict[str, Owner], type_name: str, impls: list[tuple[str, Node]]) -> None:
    for rel, impl in impls:
        for function in _functions_in(impl):
            if _is_trait_impl(impl) or (_public(function) and name(function) != CONSTRUCTOR):
                _own(owned, f"{type_name}.{name(function)}", "method", rel, _parameters(function))


def owners(top: Path, files: list[str]) -> dict[str, Owner]:
    found = _Found()
    for rel, root in parsed(top, files):
        _items(rel, root, found)
    impls = _by_type(found.impls)
    owned: dict[str, Owner] = {}
    for rel, function in found.functions:
        if _public(function):
            _own(owned, name(function), "function", rel, _parameters(function))
    public: set[str] = set()
    for rel, node in found.types:
        if _public(node):
            public.add(name(node))
            _own_type(owned, rel, node, impls)
    for type_name in sorted(public & set(impls)):
        _own_methods(owned, type_name, impls[type_name])
    return owned


def _variants(enum: Node) -> Iterator[str]:
    body = enum.child_by_field_name("body")
    for variant, _ in _live(body) if body is not None else []:
        if variant.type == "enum_variant":
            yield kebab(name(variant))


def _manifest_commands(top: Path, rel: str, files: list[str]) -> set[str]:
    folder = Path(rel).parent
    if not any(Path(one).is_relative_to(folder) for one in files):
        return set()
    try:
        manifest = tomllib.loads((top / rel).read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError):
        return set()
    found = {b["name"] for b in manifest.get("bin", []) if isinstance(b, dict) and isinstance(b.get("name"), str)}
    package = manifest.get("package", {}).get("name")
    if isinstance(package, str) and (folder / "src" / "main.rs").as_posix() in files:
        found.add(package)
    return found


def commands(top: Path, listed: list[str], files: list[str]) -> set[str]:
    found: set[str] = set()
    for _, root in parsed(top, files):
        for child, attributes in _each(root):
            derives = [a for a in attributes if _attribute_name(a) == "derive" and SUBCOMMAND.search(text(a))]
            if child.type == "enum_item" and derives:
                found.update(_variants(child))
    for rel in listed:
        if Path(rel).name == "Cargo.toml":
            found |= _manifest_commands(top, rel, files)
    return found
