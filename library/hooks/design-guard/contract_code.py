"""Hold the contract items of a design to the Python they name.

A contract item is headed by a name and its arguments. `read_code` reads every Python file under the
folders mapped to a system, outside tests, and `item_findings` judges one item against it:

- `claim(count, kind=None)` names a function, a method or a class. Its arguments are the parameters
  of one definition of that name, no more and no fewer. A class is read by its `__init__`, or by its
  annotated fields when it has none.
- `rewind --to STATE` names a command. The command and each `--flag` are string literals of the code.
  A flag written as a placeholder, such as `--<input>`, is not looked up.
- `WorkflowFailed` or `WORKHORSE_OTEL`, with no arguments, is a definition, a module constant or a
  string literal of the code.

Folders that hold no Python are not judged.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Code:
    callables: dict[str, list[tuple[str, frozenset[str]]]] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)
    literals: set[str] = field(default_factory=set)


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    spec = function.args
    named = [*spec.posonlyargs, *spec.args, *spec.kwonlyargs, *filter(None, (spec.vararg, spec.kwarg))]
    return frozenset(a.arg for a in named) - {"self", "cls"}


def _class_parameters(node: ast.ClassDef) -> frozenset[str]:
    for child in node.body:
        if isinstance(child, ast.FunctionDef) and child.name == "__init__":
            return _parameters(child)
    return frozenset(
        child.target.id
        for child in node.body
        if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name) and not child.target.id.startswith("_")
    )


def read_code(top: Path, files: list[str]) -> Code:
    code = Code()
    for rel in files:
        try:
            module = ast.parse((top / rel).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for node in ast.walk(module):
            where = f"{rel}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                code.callables.setdefault(node.name, []).append((where, _parameters(node)))
            elif isinstance(node, ast.ClassDef):
                code.callables.setdefault(node.name, []).append((where, _class_parameters(node)))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                code.literals.add(node.value)
            elif isinstance(node, ast.Name):
                code.names.add(node.id)
    return code


def _listed(names: set[str] | frozenset[str]) -> str:
    return ", ".join(f"`{n}`" for n in sorted(names))


def item_findings(page: str, name: str, signature: str, arguments: list[str], code: Code) -> list[str]:
    signature = signature.strip()
    if signature.startswith("("):
        found = code.callables.get(name)
        if not found:
            return [f"`{page}` states `{name}{signature}`, and the code defines no function or class `{name}`."]
        stated = frozenset(arguments)
        if any(parameters == stated for _, parameters in found):
            return []
        where, parameters = min(found, key=lambda one: len(one[1] ^ stated))
        parts = []
        if stated - parameters:
            parts.append(f"names {_listed(stated - parameters)}, which `{where}` does not take")
        if parameters - stated:
            parts.append(f"leaves out {_listed(parameters - stated)}, which `{where}` takes")
        return [f"`{page}` states `{name}` and {' and '.join(parts)}."]
    known = code.literals | code.names | set(code.callables)
    if not signature:
        return [] if name in known else [f"`{page}` states `{name}`, and the code never names it."]
    findings = [] if name in known else [f"`{page}` states the command `{name}`, and the code never names it."]
    missing = {a for a in arguments if a.startswith("--") and "<" not in a and a not in code.literals}
    if missing:
        findings.append(f"`{page}` states `{name}` with {_listed(missing)}, and the code holds no such flag.")
    return findings
