#!/usr/bin/env python3
from __future__ import annotations

import ast
import fnmatch
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from typing import cast

CONFIG = ".agent-checks.toml"
WRAPPERS = frozenset(
    {"property", "setter", "getter", "deleter", "staticmethod", "classmethod", "cached_property", "cache", "lru_cache", "override", "final", "wraps"}
)
TOKEN = re.compile(r"[A-Za-z_][\w.:]*")
IDENT = re.compile(r"[A-Za-z_]\w*")
WORD = re.compile(r"(?<![\w-])[A-Za-z_]\w*(?![\w-])")
SPANS = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)
DEFINITION = re.compile(rb"^\s*(?:async\s+)?(?:def|class)\s+(\w+)", re.MULTILINE)
DEFINITION_LINE = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s")
DEPTH = 8

Node = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


@dataclass(frozen=True)
class Definition:
    qualified: str
    node: Node
    owner: ast.ClassDef | None
    path: str = ""


@dataclass(frozen=True)
class Found:
    path: str
    line: int
    qualified: str
    name: str


def _git(*args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], input=stdin, capture_output=True, check=False).stdout


def is_test(rel: str) -> bool:
    *folders, name = rel.split("/")
    return any(part in ("tests", "test") for part in folders) or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


def blobs(ref: str, paths: list[str]) -> dict[str, bytes]:
    if not paths:
        return {}
    out = _git("cat-file", "--batch", stdin="".join(f"{ref}:{path}\n" for path in paths).encode())
    found: dict[str, bytes] = {}
    offset = 0
    for path in paths:
        end = out.find(b"\n", offset)
        if end < 0:
            break
        header = out[offset:end]
        offset = end + 1
        if header.endswith(b" missing"):
            continue
        size = int(header.split()[-1])
        found[path] = out[offset : offset + size]
        offset += size + 1
    return found


def parse(blob: bytes) -> ast.Module | None:
    try:
        return ast.parse(blob.decode("utf-8"))
    except (UnicodeDecodeError, SyntaxError, ValueError):
        return None


def definitions(tree: ast.Module, path: str = "") -> dict[str, Definition]:
    found: dict[str, Definition] = {}

    def walk(body: list[ast.stmt], prefix: str, owner: ast.ClassDef | None) -> None:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                qualified = prefix + node.name
                found[qualified] = Definition(qualified, node, owner, path)
                if isinstance(node, ast.ClassDef):
                    walk(node.body, qualified + ".", node)

    walk(tree.body, "", None)
    return found


def base() -> str:
    """The commit the work is compared with: `$AGENT_CHECKS_BASE`, or HEAD."""
    return os.environ.get("AGENT_CHECKS_BASE") or "HEAD"


def fresh(pathspecs: list[str]) -> list[Definition]:
    listed = _git("diff", "--cached", "--name-only", "--no-renames", "-z", base(), "--", *pathspecs)
    paths = [path for path in listed.decode("utf-8", errors="replace").split("\0") if path.endswith(".py") and not is_test(path)]
    before: set[str] = set()
    for blob in blobs(base(), paths).values():
        tree = parse(blob)
        if tree is not None:
            before |= set(definitions(tree))
    new: list[Definition] = []
    for path, blob in blobs("", paths).items():
        tree = parse(blob)
        if tree is not None:
            new += [item for key, item in definitions(tree, path).items() if key not in before]
    return new


class Index:
    def __init__(self, tests: bool = False) -> None:
        listed = _git("ls-files", "-z").decode("utf-8", errors="replace").split("\0")
        self.tests = tests
        self.paths = [path for path in listed if path and self._wanted(path)]
        self.blobs = blobs("", self.paths)
        self._trees: dict[str, ast.Module | None] = {}
        self._maps: dict[str, dict[str, list[int]]] = {}
        self._sets: dict[str, set[str]] = {}

    def _wanted(self, path: str) -> bool:
        if path.endswith(".py"):
            return is_test(path) == self.tests
        if self.tests or is_test(path):
            return False
        return path.endswith(".md") or path.rsplit("/", 1)[-1] == "pyproject.toml"

    def python(self) -> list[str]:
        return [path for path in self.paths if path.endswith(".py")]

    def tree(self, path: str) -> ast.Module | None:
        if path not in self._trees:
            blob = self.blobs.get(path)
            self._trees[path] = None if blob is None else parse(blob)
        return self._trees[path]

    def _names(self, path: str) -> dict[str, list[int]]:
        if path not in self._maps:
            found: dict[str, list[int]] = {}
            tree = self.tree(path)
            for node in ast.walk(tree) if tree is not None else ():
                for name in _referenced(node):
                    found.setdefault(name, []).append(getattr(node, "lineno", 0))
            self._maps[path] = found
        return self._maps[path]

    def _identifiers(self, path: str) -> set[str]:
        if path not in self._sets:
            text = self.blobs[path].decode("utf-8", errors="replace")
            if path.endswith(".md"):
                self._sets[path] = set(WORD.findall("\n".join(SPANS.findall(text))))
            else:
                self._sets[path] = set(IDENT.findall(text))
        return self._sets[path]

    def reached(self, name: str, path: str, start: int, end: int) -> bool:
        key = name.encode()
        for candidate, blob in self.blobs.items():
            if key not in blob:
                continue
            if not candidate.endswith(".py"):
                if name in self._identifiers(candidate):
                    return True
                continue
            if any(not (candidate == path and start <= line <= end) for line in self._names(candidate).get(name, ())):
                return True
        return False


def _referenced(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        return [node.attr]
    if isinstance(node, ast.keyword):
        return [node.arg] if node.arg else []
    if isinstance(node, ast.alias):
        return [node.name.split(".")[-1]]
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and TOKEN.fullmatch(node.value):
        return IDENT.findall(node.value)
    return []


def _decorator(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return "?"


def _module(index: Index, module: str) -> str | None:
    tail = "/" + module.replace(".", "/")
    for path in index.python():
        if ("/" + path).endswith(tail + ".py") or ("/" + path).endswith(tail + "/__init__.py"):
            return path
    return None


def _resolve(index: Index, path: str, name: str, depth: int) -> tuple[str, ast.ClassDef] | None:
    tree = index.tree(path)
    if tree is None or depth > DEPTH:
        return None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return path, node
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        for alias in node.names:
            if (alias.asname or alias.name) != name:
                continue
            module = node.module or ""
            if node.level:
                package = path.split("/")[: -node.level]
                module = ".".join([*package, *([module] if module else [])])
            target = _module(index, module)
            return _resolve(index, target, alias.name, depth + 1) if target else None
    return None


def external(path: str, cls: ast.ClassDef, index: Index, depth: int = 0) -> bool:
    for base in cls.bases:
        node = base.value if isinstance(base, ast.Subscript) else base
        if not isinstance(node, ast.Name):
            return True
        if node.id == "object":
            continue
        found = _resolve(index, path, node.id, depth)
        if found is None or depth > DEPTH or external(found[0], found[1], index, depth + 1):
            return True
    return False


def exempt(definition: Definition, index: Index, hooks: list[str]) -> bool:
    node = definition.node
    name = node.name
    if (name.startswith("__") and name.endswith("__")) or name.startswith("pytest_"):
        return True
    if any(_decorator(item) not in WRAPPERS for item in node.decorator_list):
        return True
    if isinstance(node, ast.ClassDef) or definition.owner is None:
        return False
    return any(fnmatch.fnmatch(name, pattern) for pattern in hooks) and external(definition.path, definition.owner, index)


def hooks() -> list[str]:
    raw = _git("show", f":{CONFIG}")
    try:
        table = cast("dict[str, object]", tomllib.loads(raw.decode("utf-8"))).get("check-production-callers")
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return []
    if not isinstance(table, dict):
        return []
    patterns = cast("dict[str, object]", table).get("hooks")
    if not isinstance(patterns, list):
        return []
    return [item for item in cast("list[object]", patterns) if isinstance(item, str)]


def _unreached(definitions_: list[Definition], index: Index, patterns: list[str]) -> list[Found]:
    refused: list[Found] = []
    for item in definitions_:
        node = item.node
        if exempt(item, index, patterns):
            continue
        end = node.end_lineno or node.lineno
        if not index.reached(node.name, item.path, node.lineno, end):
            refused.append(Found(item.path, node.lineno, item.qualified, node.name))
    return sorted(refused, key=lambda found: (found.path, found.line))


def added(pathspecs: list[str], index: Index, patterns: list[str]) -> list[Found]:
    return _unreached(fresh(pathspecs), index, patterns)


def orphaned(pathspecs: list[str], index: Index, patterns: list[str]) -> list[Found]:
    listed = _git("diff", "--cached", "--name-only", "--no-renames", "-z", base(), "--", *pathspecs)
    paths = [path for path in listed.decode("utf-8", errors="replace").split("\0") if path.endswith(".py") and not is_test(path)]
    if not paths:
        return []
    diff = _git("diff", "--cached", "-U0", "--no-renames", base(), "--", *paths).decode("utf-8", errors="replace")
    removed: set[str] = set()
    for line in diff.splitlines():
        if line.startswith("-") and not line.startswith("---") and not DEFINITION_LINE.match(line[1:]):
            removed |= set(IDENT.findall(line))
    removed -= {item.node.name for item in fresh(pathspecs)}
    if not removed:
        return []
    candidates: list[Definition] = []
    for path in index.python():
        blob = index.blobs[path]
        if not {match.decode() for match in DEFINITION.findall(blob)} & removed:
            continue
        tree = index.tree(path)
        if tree is not None:
            candidates += [item for item in definitions(tree, path).values() if item.node.name in removed]
    return _unreached(candidates, index, patterns)


def _lines(found: list[Found], tests: Index) -> list[str]:
    return [
        f"  {item.path}:{item.line} {item.qualified} ({'only a test calls it' if tests.reached(item.name, '', 0, 0) else 'nothing calls it'})"
        for item in found
    ]


def main(argv: list[str]) -> int:
    if not _git("rev-parse", "--verify", "-q", "HEAD").strip():
        return 0
    index = Index()
    patterns = hooks()
    new = added(argv, index, patterns)
    left = orphaned(argv, index, patterns)
    if not new and not left:
        return 0
    tests = Index(tests=True)
    if new:
        print("The commit adds code no production caller reaches. A test is not a caller:", file=sys.stderr)
        print("\n".join(_lines(new, tests)), file=sys.stderr)
    if left:
        print("The commit removes the last production caller of:", file=sys.stderr)
        print("\n".join(_lines(left, tests)), file=sys.stderr)
    print(
        "Delete it, or wire it to its production caller in the same commit. "
        "A name that callers outside the repo use goes in backticks in the Markdown that tells them.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
