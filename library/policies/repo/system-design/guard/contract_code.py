"""Hold the contract items of a design to the code they name.

A contract item is headed by a name and its arguments. `read_code` reads every source file under the
folders mapped to a system, outside tests, and `item_findings` judges one item against it. This file
reads Python. `contract_go.py`, `contract_rust.py` and `contract_typescript.py` read the other three,
and `code_model.py` says what every reader fills:

- `claim(count, kind=None)` names a function, a method or a class. Its arguments are the parameters
  of one definition of that name, no more and no fewer. A class is read by its `__init__`, or by its
  annotated fields when it has none. A field the class names in `injects` is a run setting it takes
  from its parent flow, so the item may leave it out.
- `rewind --to STATE` names a command. The command and each `--flag` are string literals of the code.
  A flag written as a placeholder, such as `--<input>`, is not looked up.
  A script name in `pyproject.toml` that starts a module of the code names its command. Each field of
  the class handed to `entry_point` is a flag of that command.
- `WorkflowFailed` or `WORKHORSE_OTEL`, with no arguments, is a definition, a module constant or a
  string literal of the code.

`state_findings` holds a page that lists its states to the class its item names. Each state is a
public method of the class or of a base the code defines. Each public method is a state the page
lists or a contract item of the tree, such as a hook the engine calls.

`surface_findings` reads the other way. A flag the code hands to an argument parser, or an environment
variable it reads by name, is part of what an operator must know. One that no page of the system writes
is refused, so the code grows no switch the design does not state.

Folders that hold no source in one of the four languages are not judged.
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path
from typing import Literal

import contract_go
import contract_kotlin
import contract_rust
import contract_typescript
from code_model import Code, Owner

PYTHON = (".py",)
READERS = {
    (".go",): contract_go,
    (".kt",): contract_kotlin,
    (".rs",): contract_rust,
    (".ts", ".tsx", ".mts"): contract_typescript,
}
SOURCE_SUFFIXES = frozenset(PYTHON).union(*READERS)


def _written_in(files: list[str], suffixes: tuple[str, ...]) -> list[str]:
    return [rel for rel in files if rel.endswith(suffixes)]


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    spec = function.args
    named = [*spec.posonlyargs, *spec.args, *spec.kwonlyargs, *filter(None, (spec.vararg, spec.kwarg))]
    return frozenset(a.arg for a in named) - {"self", "cls"}


PARSER_CALLS = frozenset({"add_argument", "add_option", "option", "Option"})


def _called(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def _reads_environment(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ") or (isinstance(node, ast.Name) and node.id == "environ")


def _surface(node: ast.AST, where: str, code: Code) -> None:
    if isinstance(node, ast.Call):
        texts = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        if _called(node) in PARSER_CALLS:
            for text in texts:
                if text.startswith("--"):
                    code.flags.setdefault(text, where)
        reads = _called(node) == "getenv" or (isinstance(node.func, ast.Attribute) and node.func.attr == "get" and _reads_environment(node.func.value))
        if reads and texts:
            code.environment.setdefault(texts[0], where)
    elif (
        isinstance(node, ast.Subscript)
        and _reads_environment(node.value)
        and isinstance(node.slice, ast.Constant)
        and isinstance(node.slice.value, str)
    ):
        code.environment.setdefault(node.slice.value, where)


def surface_findings(system: str, pages: str, code: Code) -> list[str]:
    findings = [
        f"`{where}` takes the flag `{flag}`, and no page of `{system}` states it."
        for flag, where in sorted(code.flags.items()) if flag not in pages
    ]
    findings += [
        f"`{where}` reads the environment variable `{name}`, and no page of `{system}` states it."
        for name, where in sorted(code.environment.items()) if name not in pages
    ]
    return findings


def _class_variable(annotation: ast.expr) -> bool:
    target = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return (isinstance(target, ast.Name) and target.id == "ClassVar") or (isinstance(target, ast.Attribute) and target.attr == "ClassVar")


def _camel(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_"))


def _class_parameters(node: ast.ClassDef, classes: dict[str, list[tuple[str, ast.ClassDef]]], seen: frozenset[str] = frozenset()) -> frozenset[str]:
    for child in node.body:
        if isinstance(child, ast.FunctionDef) and child.name == "__init__":
            return _parameters(child)
    bases = [base for name in _base_names(node) if name not in seen for _, base in classes.get(name, [])]
    return frozenset().union(*(_class_parameters(base, classes, seen | {node.name}) for base in bases)) | frozenset(
        child.target.id
        for child in node.body
        if isinstance(child, ast.AnnAssign)
        and isinstance(child.target, ast.Name)
        and not child.target.id.startswith("_")
        and not _class_variable(child.annotation)
    )


def _texts(value: ast.expr | None, tuples: dict[str, frozenset[str]]) -> frozenset[str]:
    if isinstance(value, ast.Tuple):
        return frozenset(e.value for e in value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
    if isinstance(value, ast.Name):
        return tuples.get(value.id, frozenset())
    if isinstance(value, ast.Attribute):
        return tuples.get(value.attr, frozenset())
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
        return _texts(value.left, tuples) | _texts(value.right, tuples)
    return frozenset()


def _assigned(node: ast.AST) -> tuple[str, ast.expr | None]:
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id, node.value
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id, node.value
    return "", None


def _injects(node: ast.ClassDef) -> ast.expr | None:
    return next((value for name, value in map(_assigned, node.body) if name == "injects"), None)


def _base_names(node: ast.ClassDef) -> list[str]:
    return [b.id if isinstance(b, ast.Name) else b.attr for b in node.bases if isinstance(b, ast.Name | ast.Attribute)]


def _taken(node: ast.ClassDef, classes: dict[str, list[tuple[str, ast.ClassDef]]], tuples: dict[str, frozenset[str]], seen: frozenset[str]) -> frozenset[str]:
    own = _injects(node)
    if own is not None:
        return _texts(own, tuples)
    bases = [base for name in _base_names(node) if name not in seen for _, base in classes.get(name, [])]
    return frozenset().union(*(_taken(base, classes, tuples, seen | {node.name}) for base in bases))


def _methods(node: ast.ClassDef, classes: dict[str, list[tuple[str, ast.ClassDef]]], seen: frozenset[str] = frozenset()) -> frozenset[str]:
    bases = [base for name in _base_names(node) if name not in seen for _, base in classes.get(name, [])]
    return frozenset().union(*(_methods(base, classes, seen | {node.name}) for base in bases)) | frozenset(
        child.name for child in node.body if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) and not child.name.startswith("_")
    )


def _inherited(code: Code, classes: dict[str, list[tuple[str, ast.ClassDef]]], tuples: dict[str, frozenset[str]]) -> None:
    for defined in classes.values():
        for where, node in defined:
            code.inherited[where] = _taken(node, classes, tuples, frozenset())
            code.methods[where] = _methods(node, classes)


def _read_python(top: Path, files: list[str], code: Code) -> None:
    classes: dict[str, list[tuple[str, ast.ClassDef]]] = {}
    tuples: dict[str, frozenset[str]] = {}
    entries: set[str] = set()
    for rel in files:
        try:
            module = ast.parse((top / rel).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for node in ast.walk(module):
            where = f"{rel}:{getattr(node, 'lineno', 0)}"
            _surface(node, where, code)
            if isinstance(node, ast.Call) and _called(node) == "entry_point":
                entries.update(a.id for a in node.args if isinstance(a, ast.Name))
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                code.callables.setdefault(node.name, []).append((where, _parameters(node)))
            elif isinstance(node, ast.ClassDef):
                classes.setdefault(node.name, []).append((where, node))
            elif isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(_assigned(node)[1], ast.Tuple | ast.BinOp):
                tuples[_assigned(node)[0]] = _texts(_assigned(node)[1], tuples)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                code.literals.add(node.value)
            elif isinstance(node, ast.Name):
                code.names.add(node.id)
    for name, defined in classes.items():
        code.callables.setdefault(name, []).extend((where, _class_parameters(node, classes)) for where, node in defined)
    _inherited(code, classes, tuples)
    for where, node in (one for name in sorted(entries) for one in classes.get(name, [])):
        for parameter in sorted(_class_parameters(node, classes)):
            code.flags.setdefault("--" + parameter.replace("_", "-"), where)


def read_code(top: Path, files: list[str]) -> Code:
    code = Code()
    _read_python(top, _written_in(files, PYTHON), code)
    for suffixes, reader in READERS.items():
        reader.read(top, _written_in(files, suffixes), code)
    return code


def command_names(top: Path, listed: list[str], files: list[str]) -> set[str]:
    python = _written_in(files, PYTHON)
    modules = {".".join(Path(rel).with_suffix("").parts[cut:]) for rel in python for cut in range(len(Path(rel).parts))}
    found: set[str] = set()
    for rel in listed:
        if Path(rel).name == "pyproject.toml" and (top / rel).is_file():
            found |= script_names((top / rel).read_text(encoding="utf-8"), modules)
    for suffixes, reader in READERS.items():
        found |= reader.commands(top, listed, _written_in(files, suffixes))
    return found


def script_names(text: str, modules: set[str]) -> set[str]:
    try:
        scripts = tomllib.loads(text).get("project", {}).get("scripts", {})
    except tomllib.TOMLDecodeError:
        return set()
    return {name for name, target in scripts.items() if isinstance(target, str) and target.split(":")[0] in modules}


def _listed(names: set[str] | frozenset[str]) -> str:
    return ", ".join(f"`{n}`" for n in sorted(names))


def _defined(name: str, arguments: list[str], code: Code) -> list[tuple[str, frozenset[str]]]:
    found = code.callables.get(name, [])
    if _camel(name) != name:
        found = found + code.callables.get(_camel(name), [])
    stated = frozenset(arguments)
    return [(where, parameters - (code.inherited.get(where, frozenset()) - stated)) for where, parameters in found]


def state_findings(page: str, states: list[str], items: dict[str, list[str]], stated: set[str], code: Code) -> list[str]:
    classes = sorted(
        {
            where
            for name, arguments in items.items()
            for where, parameters in _defined(name, arguments, code)
            if parameters == frozenset(arguments) and where in code.methods
        }
    )
    if not states or not classes:
        return []
    held = frozenset().union(*(code.methods[where] for where in classes))
    findings = [f"`{page}` names the state `{state}`, and `{classes[0]}` has no public method `{state}`." for state in states if state not in held]
    for where in classes:
        for method in sorted(code.methods[where] - set(states) - stated):
            findings.append(
                f"`{where}` has the public method `{method}`, and `{page}` lists no state `{method}`. "
                "Make it private, or bring the state to the operator."
            )
    return findings


def item_findings(page: str, name: str, signature: str, arguments: list[str], code: Code) -> list[str]:
    signature = signature.strip()
    if signature.startswith("("):
        found = _defined(name, arguments, code)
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
    missing = {a for a in arguments if a.startswith("--") and "<" not in a and a not in code.literals and a not in code.flags}
    if missing:
        findings.append(f"`{page}` states `{name}` with {_listed(missing)}, and the code holds no such flag.")
    return findings


def _named_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, int]:
    spec = function.args
    named = [*spec.posonlyargs, *spec.args, *spec.kwonlyargs, *filter(None, (spec.vararg, spec.kwarg))]
    return {a.arg: a.lineno for a in named if a.arg not in {"self", "cls"} and not a.arg.startswith("_")}


def _fields(node: ast.ClassDef, taken: frozenset[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for child in node.body:
        if (
            isinstance(child, ast.AnnAssign)
            and isinstance(child.target, ast.Name)
            and not child.target.id.startswith("_")
            and not _class_variable(child.annotation)
        ):
            found[child.target.id] = child.lineno
        elif isinstance(child, ast.FunctionDef) and child.name == "__init__":
            found.update(_named_parameters(child))
    return {name: line for name, line in found.items() if name not in taken}


def _own(owned: dict[str, Owner], name: str, kind: Literal["class", "function", "method"], where: str, parameters: dict[str, int]) -> None:
    if name.rsplit(".", 1)[-1].startswith("_"):
        return
    known = owned.setdefault(name, Owner(kind, where, {}))
    known.parameters.update(parameters)


def owners(top: Path, files: list[str]) -> dict[str, Owner]:
    owned = _python_owners(top, _written_in(files, PYTHON))
    for suffixes, reader in READERS.items():
        owned.update(reader.owners(top, _written_in(files, suffixes)))
    return owned


def _python_owners(top: Path, files: list[str]) -> dict[str, Owner]:
    classes: dict[str, list[tuple[str, ast.ClassDef]]] = {}
    tuples: dict[str, frozenset[str]] = {}
    modules: list[tuple[str, ast.Module]] = []
    for rel in files:
        try:
            module = ast.parse((top / rel).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        modules.append((rel, module))
        for node in ast.walk(module):
            if isinstance(node, ast.ClassDef):
                classes.setdefault(node.name, []).append((f"{rel}:{node.lineno}", node))
            elif isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(_assigned(node)[1], ast.Tuple | ast.BinOp):
                tuples[_assigned(node)[0]] = _texts(_assigned(node)[1], tuples)
    owned: dict[str, Owner] = {}
    for rel, module in modules:
        for node in module.body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                _own(owned, node.name, "function", rel, _named_parameters(node))
            elif isinstance(node, ast.ClassDef):
                _own(owned, node.name, "class", rel, _fields(node, _taken(node, classes, tuples, frozenset())))
                for child in node.body:
                    if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) and child.name != "__init__":
                        _own(owned, f"{node.name}.{child.name}", "method", rel, _named_parameters(child))
    return owned
