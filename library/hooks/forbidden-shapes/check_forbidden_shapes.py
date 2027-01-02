#!/usr/bin/env python3
"""Deny a tool call that adds a forbidden shape to a file.

A forbidden shape is a rule with no counter-case, so a machine can hold it. Ten are held here.

**A non-null assertion.** A TypeScript file (`.ts`, `.tsx`, `.mts`, `.cts`) gains a `value!`.
The `!` silences the compiler without checking the value. `!=`, `!==` and a definite-assignment
`name!: Type` are not assertions.

**A code comment.** `check_no_comments.py` owns that rule and its reasons.

**A clock wait in a test.** A test file gains a call that pauses for a set time: `sleep(seconds)`
under any module, Playwright's `wait_for_timeout`, a `setTimeout` wrapped in a promise. The pause
is a guess at how long the work takes. A loaded machine takes longer than the guess. A pause
inside a loop is poll pacing and passes, and so does `sleep(0)`, which only yields. A Rust source
file is a test file from its `#[cfg(test)]` line down.

**A tolerance match.** Product code gains a constant named for a tolerance or an epsilon, or a
comparison of a distance against one. An event handler that guesses who caused an event from how
close two values are reads fewer inputs than the question needs, and a case inside the window is
misjudged. A test file passes, because a test may compare floats.

**A load-time effect.** Code that runs when a module loads gains a statement that changes
something the module does not own: the import path, the environment, the working directory, a
signal handler, an exit hook, the root logger, a global. Each language has its own load time:

| Language | Runs at load | Entry point that passes |
| --- | --- | --- |
| Python | the top level of a module | `if __name__ == "__main__":` |
| Go | `func init()` and package-level initialisers | `func main()` |
| Java | a `static { }` block | `main` |
| Kotlin | an `init { }` block of an `object`, a top-level initialiser | `main` |
| Rust | a function marked `#[ctor]` | `fn main()` |
| TypeScript, JavaScript | the top level of a module | a file named `setup` or `config` |

Python is read through `ast`. The others go through a line scanner that tracks the open blocks,
so a nested statement is judged by the headers above it.

**A forwarding function.** A function whose whole body calls one other function with its
own parameters, all of them, in order, adds no logic: `function hasPlayheadMoved() { return player.seeking(); }`. The
caller reads the callee's name instead. A call with a literal, an operator, a nested call or a
second statement is logic and passes. So do a decorated Python function, a dunder method, a
constructor and a call to `super`. A forwarder that already exists stays editable. Each language exempts the form that may satisfy
an interface or override a parent: a Go method with a receiver, a Rust function that takes
`self`, a Java method under `@Override`, a Kotlin `override`, and a TypeScript or JavaScript
method, as against a `function` declaration or a named arrow.

Four more shapes come from the syntax tree, through `ast-grep` in `syntax_shapes.py`. Each holds
for product code and lets a test file through:

- **An error read under an `||` guard**, in Go and TypeScript: `if err != nil || name == "" {
  return fmt.Errorf("...: %v", err) }`. The second clause alone prints `<nil>`.
- **A URL literal outside a named constant**, in Go, TypeScript and Python. A Go `const`, a
  top-level TypeScript `const` and an upper-case Python module name are constants.
- **An environment variable name spelled twice** in one file, in Go, TypeScript and Python.
- **A Go result list of four or more values**, or an assignment that blanks two of them.

A machine without `ast-grep` lets these four through and says so once on stderr.

The finished worktree runs one typed check as well. `errcheck` reads the Go packages the worktree
changed, and a call on an added line whose returned error nothing reads blocks the stop.

Each rule is asymmetric the way the comment rule is. A change passes when its count of a shape
does not grow, so a file that already carries one stays editable and a tree never gains another.

The two new shapes are judged on the whole file before and after the change. An `Edit` is applied
to the text on disk first. A Codex patch that updates a file carries fragments only, so the
load-time rule sits out and the clock rule reads the fragments.

Set `CLAUDE_FORBIDDEN_SHAPES_OFF=1` to switch the whole guard off. `CLAUDE_NO_COMMENTS_OFF=1`
switches off the comment rule alone.

Run:
    echo '{"tool_name":"Write","tool_input":{"file_path":"tests/test_x.py","content":"import time\\ntime.sleep(1)\\n"}}' \\
      | python3 ~/.claude/hooks/forbidden-shapes/check_forbidden_shapes.py --hook
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import artifacts_guard
import check_no_comments as comments


def _syntax():
    import syntax_shapes

    return syntax_shapes

TEST_FOLDERS = frozenset(
    {"tests", "test", "__tests__", "e2e", "spec", "specs", "integration_test", "androidTest"}
)
TEST_NAME = re.compile(
    r"^(?:test_.*|conftest\.py|.*_test\.[A-Za-z]+|.*\.(?:test|spec)\.[A-Za-z]+"
    r"|.*(?:Tests?|IT)\.(?:kt|java|swift|cs))$"
)
PYTHON_WAITS = frozenset({"sleep", "wait_for_timeout"})
SPELLED_WAIT = re.compile(
    r"\b(?:sleep|usleep|waitForTimeout|wait_for_timeout)\s*\(\s*(?!0\s*\))"
    r"|\bFuture\.delayed\s*\("
    r"|\bsetTimeout\s*\(\s*(?:resolve|res|r|done)\b"
    r"|\bawait\s+setTimeout\s*\("
    r"|\bcy\.wait\s*\(\s*\d",
    re.IGNORECASE,
)
NON_NULL = re.compile(r"(?<=[\w)\]])!(?![=:])")
SINGLE_QUOTED = re.compile(r"'(?:\\.|[^'\\])*'")
JS_TIMEOUT = re.compile(
    r"\btimeout\s*:\s*[\w.$]|\btest\.(?:slow|setTimeout)\s*\(|\.setDefault(?:Navigation)?Timeout\s*\("
)
JS_SUFFIXES = frozenset({".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"})
TOLERANCE_MATCH = re.compile(
    r"\b\w*(?:TOLERANCE|EPSILON)\w*\s*(?::[^=]+)?=(?!=)"
    r"|\b(?:Math\.)?abs\s*\(.*\)\s*[<>]=?\s*\w*(?:TOLERANCE|EPSILON)",
    re.IGNORECASE,
)
LOAD_CALLS = frozenset(
    {
        "sys.path.insert",
        "sys.path.append",
        "sys.path.extend",
        "site.addsitedir",
        "os.chdir",
        "os.putenv",
        "os.unsetenv",
        "os.environ.update",
        "os.environ.setdefault",
        "os.environ.pop",
        "os.environ.clear",
        "atexit.register",
        "signal.signal",
        "logging.basicConfig",
    }
)
LOAD_TARGETS = frozenset({"os.environ", "sys.path", "sys.argv", "sys.stdout", "sys.stderr"})
FORWARD_KEYWORDS = frozenset(
    {
        "if", "for", "while", "switch", "catch", "when", "synchronized", "using", "lock",
        "foreach", "with", "function", "func", "fun", "fn", "constructor", "init", "return",
    }
)
FORWARD_CALLEES = frozenset({"super", "this", "self"})
_CALL = (
    r"(?:return\s+)?(?:await\s+)?(?P<callee>[\w$]+(?:(?:\.|::|\?\.)[\w$]+)*)\s*"
    r"\(\s*(?P<args>(?:\.\.\.)?[A-Za-z_$][\w$]*(?:\s*,\s*(?:\.\.\.)?[A-Za-z_$][\w$]*)*)?\s*\)"
    r"(?:\.await)?\s*;?"
)
GO_METHOD = re.compile(r"^\s*func\s*\(")
RUST_SELF = re.compile(r"\bself\b")
KOTLIN_OVERRIDE = re.compile(r"\boverride\b")
JAVA_OVERRIDE = re.compile(r"@Override\s*$")
JS_FUNCTION = re.compile(r"\bfunction\b")
IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
FORWARD_DECLARATION = re.compile(
    r"^[ \t]*(?!(?:else|if|while|for|switch|return|case|do|try|catch|throw|await|yield)\b)"
    r"(?:(?:export|default|public|private|protected|internal|static|async|override|final"
    r"|abstract|suspend|pub|get|set)\s+)*"
    r"(?:(?:function|func|fun|fn)\s*\*?\s+(?:\([^)]*\)\s*)?|(?:[\w$<>\[\],.?*&]+\s+)?)"
    r"(?P<name>[\w$]+)\s*(?:<[^>(){}]*>)?\s*\((?P<params>[^(){};]*)\)\s*"
    r"(?:(?::|->)?\s*[^\n{};=()]*?)?\s*\{\s*" + _CALL + r"\s*\}",
    re.MULTILINE,
)
FORWARD_ARROW = re.compile(
    r"^[ \t]*(?:export\s+)?(?:const|let|var)\s+(?P<name>[\w$]+)\s*(?::[^=\n]+)?=\s*(?:async\s+)?"
    r"(?:\((?P<params>[^(){};]*)\)|(?P<single>[\w$]+))\s*(?::\s*[^=\n]+?)?\s*=>\s*"
    r"(?:(?P<open>\{)\s*)?" + _CALL + r"\s*(?(open)\});?(?=[ \t]*$)(?![ \t]*\n\s*[.?+\-*/&|:\[(])",
    re.MULTILINE,
)
LITERAL = re.compile(r'"(?:\\.|[^"\\])*"|`[^`]*`|\'(?:\\.|[^\'\\])\'')
LINE_COMMENT = re.compile(r"//.*")
LOOP = re.compile(r"^\s*(?:\}\s*)?(?:for|while|loop|do)\b|\.forEach\b|\brepeat\s*\(")
FUNCTION = re.compile(r"\b(?:func|fun|fn|function)\b|[=-]>\s*\{")
RUST_TESTS = "#[cfg(test)]"
JVM_EFFECT = re.compile(
    r"\bSystem\.(?:setProperty|clearProperty|setOut|setErr|setIn)\s*\("
    r"|\baddShutdownHook\s*\(|\bsetDefaultUncaughtExceptionHandler\s*\("
    r"|\b(?:Locale|TimeZone)\.setDefault\s*\("
)
JS_EFFECT = re.compile(
    r"\bprocess\.env(?:\.\w+|\[[^\]]*\])\s*=(?!=)"
    r"|\bprocess\.(?:chdir|on|once)\s*\("
    r"|^\s*(?:globalThis|global|window)\.\w+\s*=(?!=)"
    r"|\bObject\.defineProperty\s*\(\s*(?:globalThis|global|window)\b"
)


@dataclass(frozen=True)
class LoadTime:
    """Where one language runs code at load, and what that code may not do."""

    effect: re.Pattern[str]
    block: re.Pattern[str] | None = None
    parent: re.Pattern[str] | None = None
    top_level: bool = False
    anywhere: bool = False
    exempt_name: re.Pattern[str] | None = None


GO_LOAD = LoadTime(
    effect=re.compile(
        r"\bos\.(?:Setenv|Unsetenv|Clearenv|Chdir)\s*\(|\bsignal\.Notify\s*\(|\bflag\.Parse\s*\("
        r"|\blog\.Set(?:Output|Flags|Prefix)\s*\(|\bslog\.SetDefault\s*\("
        r"|\bhttp\.Handle(?:Func)?\s*\("
    ),
    block=re.compile(r"^\s*func\s+init\s*\(\s*\)"),
    top_level=True,
)
JAVA_LOAD = LoadTime(effect=JVM_EFFECT, block=re.compile(r"^\s*static\s*\{"))
KOTLIN_LOAD = LoadTime(
    effect=JVM_EFFECT,
    block=re.compile(r"^\s*init\s*\{"),
    parent=re.compile(r"\bobject\b"),
    top_level=True,
)
RUST_LOAD = LoadTime(effect=re.compile(r"#\[(?:ctor::)?ctor\b"), anywhere=True)
JS_LOAD = LoadTime(
    effect=JS_EFFECT, top_level=True, exempt_name=re.compile(r"setup|\.config\.", re.IGNORECASE)
)
LOAD_TIME: dict[str, LoadTime] = {
    ".go": GO_LOAD,
    ".java": JAVA_LOAD,
    ".kt": KOTLIN_LOAD,
    ".kts": KOTLIN_LOAD,
    ".rs": RUST_LOAD,
    **dict.fromkeys((".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"), JS_LOAD),
}


@dataclass(frozen=True)
class Change:
    """One file a tool call writes: its text before and after, whole or as fragments."""

    path: str
    before: str
    after: str
    whole: bool


def _off() -> bool:
    return os.environ.get("CLAUDE_FORBIDDEN_SHAPES_OFF", "") not in ("", "0", "false")


def is_test_file(raw: str) -> bool:
    path = Path(raw)
    return bool(TEST_NAME.match(path.name)) or any(part in TEST_FOLDERS for part in path.parts[:-1])


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _is_zero(call: ast.Call) -> bool:
    return (
        len(call.args) == 1
        and isinstance(call.args[0], ast.Constant)
        and call.args[0].value == 0
        and not isinstance(call.args[0].value, bool)
    )


class _Waits(ast.NodeVisitor):
    """Collects each pause that no loop paces."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.loops = 0
        self.found: list[str] = []

    def _loop(self, node: ast.While | ast.For | ast.AsyncFor) -> None:
        self.loops += 1
        self.generic_visit(node)
        self.loops -= 1

    visit_While = _loop
    visit_For = _loop
    visit_AsyncFor = _loop

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> None:
        held, self.loops = self.loops, 0
        self.generic_visit(node)
        self.loops = held

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function
    visit_Lambda = _function

    def visit_Call(self, node: ast.Call) -> None:
        name = _dotted(node.func).rpartition(".")[2]
        if name in PYTHON_WAITS and not self.loops and not _is_zero(node):
            self.found.append(self.lines[node.lineno - 1].strip())
        self.generic_visit(node)


def _parsed(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        return None


def scanned(text: str) -> list[tuple[str, str, list[str]]]:
    """Each line of a brace language: as written, without literals, and under its open headers.

    A header is the line that opened a block still open. A line that opens a block counts as
    under itself, so a block written on one line is judged like one written on three.
    """
    rows: list[tuple[str, str, list[str]]] = []
    stack: list[str] = []
    for line in text.splitlines():
        bare = LINE_COMMENT.sub("", LITERAL.sub("", line))
        rows.append((line.strip(), bare, [*stack, bare] if "{" in bare else list(stack)))
        for char in bare:
            if char == "{":
                stack.append(bare)
            elif char == "}" and stack:
                stack.pop()
    return rows


def _paced(headers: list[str]) -> bool:
    """Whether a loop encloses the line, inside the function that holds it."""
    for header in reversed(headers):
        if LOOP.search(header):
            return True
        if FUNCTION.search(header):
            return False
    return False


def clock_waits(change: Change, text: str) -> Counter[str] | None:
    """Each pause for a set time that `text` holds, or None where this rule does not apply."""
    suffix = Path(change.path).suffix
    if not is_test_file(change.path):
        if suffix != ".rs" or not change.whole:
            return None
        text = text.split(RUST_TESTS, 1)[1] if RUST_TESTS in text else ""
    if suffix in (".py", ".pyi"):
        tree = _parsed(text)
        if tree is None:
            return Counter(line.strip() for line in text.splitlines() if SPELLED_WAIT.search(line))
        visitor = _Waits(text.splitlines())
        visitor.visit(tree)
        return Counter(visitor.found)
    return Counter(
        line
        for line, bare, headers in scanned(text)
        if (
            SPELLED_WAIT.search(bare)
            or (suffix in JS_SUFFIXES and JS_TIMEOUT.search(bare))
        )
        and not _paced(headers)
    )


def tolerance_matches(change: Change, text: str) -> Counter[str] | None:
    """Each tolerance constant or tolerance comparison in `text`, or None for a test file."""
    if is_test_file(change.path):
        return None
    return Counter(line for line, bare, _ in scanned(text) if TOLERANCE_MATCH.search(bare))


def non_null_assertions(change: Change, text: str) -> Counter[str]:
    """Each `value!` assertion that `text` holds."""
    return Counter(line for line, bare, _ in scanned(text) if NON_NULL.search(SINGLE_QUOTED.sub("", bare)))


def _is_entry_block(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and _dotted(node.test.left) == "__name__"
    )


def _load_statements(body: list[ast.stmt]) -> list[ast.stmt]:
    """Every statement that runs when the module loads, the entry block left out."""
    found: list[ast.stmt] = []
    for node in body:
        if _is_entry_block(node):
            continue
        found.append(node)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        for name in ("body", "orelse", "finalbody"):
            found.extend(_load_statements(getattr(node, name, None) or []))
        for handler in getattr(node, "handlers", None) or []:
            found.extend(_load_statements(handler.body))
    return found


def _acts_outside(node: ast.stmt) -> bool:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return any(_dotted(decorator) in LOAD_CALLS for decorator in node.decorator_list)
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        return _dotted(node.value.func) in LOAD_CALLS
    targets: list[ast.expr] = []
    if isinstance(node, ast.Assign | ast.Delete):
        targets = list(node.targets)
    elif isinstance(node, ast.AugAssign | ast.AnnAssign):
        targets = [node.target]
    return any(
        _dotted(target.value if isinstance(target, ast.Subscript) else target) in LOAD_TARGETS
        for target in targets
    )


def _runs_at_load(rule: LoadTime, headers: list[str]) -> bool:
    if rule.anywhere or (rule.top_level and not headers):
        return True
    if rule.block is None:
        return False
    return any(
        rule.block.search(header)
        and (rule.parent is None or (depth > 0 and rule.parent.search(headers[depth - 1])))
        for depth, header in enumerate(headers)
    )


def load_effects(change: Change, text: str) -> Counter[str] | None:
    """Each statement of `text` that acts outside its module at load, or None when unjudged."""
    if not change.whole:
        return None
    path = Path(change.path)
    rule = LOAD_TIME.get(path.suffix)
    if rule is not None:
        if rule.exempt_name is not None and rule.exempt_name.search(path.name):
            return None
        return Counter(
            line
            for line, bare, headers in scanned(text)
            if rule.effect.search(bare) and _runs_at_load(rule, headers)
        )
    if path.suffix != ".py":
        return None
    if not text.strip():
        return Counter()
    tree = _parsed(text)
    if tree is None:
        return None
    lines = text.splitlines()
    return Counter(
        lines[node.lineno - 1].strip() for node in _load_statements(tree.body) if _acts_outside(node)
    )


def _passes_parameters(call: ast.Call, node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    spec = node.args
    positional = [arg.arg for arg in [*spec.posonlyargs, *spec.args]]
    if positional and positional[0] in ("self", "cls"):
        positional = positional[1:]
    if spec.vararg is not None:
        positional.append(spec.vararg.arg)
    passed = [arg.value if isinstance(arg, ast.Starred) else arg for arg in call.args]
    if not all(isinstance(arg, ast.Name) for arg in passed):
        return False
    if [arg.id for arg in passed] != positional:
        return False
    keywords = {(keyword.arg, keyword.value.id) for keyword in call.keywords if isinstance(keyword.value, ast.Name)}
    if len(keywords) != len(call.keywords):
        return False
    expected = {(arg.arg, arg.arg) for arg in spec.kwonlyargs}
    if spec.kwarg is not None:
        expected.add((None, spec.kwarg.arg))
    return keywords == expected


def _forwarded_call(node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.Call | None:
    body = node.body
    if len(body) > 1 and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    if len(body) != 1 or not isinstance(body[0], ast.Return | ast.Expr):
        return None
    value = body[0].value
    if isinstance(value, ast.Await):
        value = value.value
    if not isinstance(value, ast.Call) or not _passes_parameters(value, node):
        return None
    if "" in _dotted(value.func).split("."):
        return None
    return value


def _satisfies_contract(match: re.Match[str], suffix: str) -> bool:
    """Whether the language marks this forwarder as one an interface or a parent may require."""
    head = match.group(0)
    if suffix == ".go":
        return GO_METHOD.search(head) is not None
    if suffix == ".rs":
        return RUST_SELF.search(match.groupdict().get("params") or "") is not None
    if suffix in (".kt", ".kts"):
        return KOTLIN_OVERRIDE.search(head) is not None
    if suffix == ".java":
        return JAVA_OVERRIDE.search(match.string[: match.start()]) is not None
    if suffix in JS_SUFFIXES:
        return match.re is FORWARD_DECLARATION and JS_FUNCTION.search(head) is None
    return False


def _split_parameters(params: str) -> list[str]:
    pieces: list[str] = []
    depth = 0
    current = ""
    for char in params:
        if char in "<[(":
            depth += 1
        elif char in ">])":
            depth -= 1
        if char == "," and depth == 0:
            pieces.append(current)
            current = ""
        else:
            current += char
    if current.strip():
        pieces.append(current)
    return [piece.strip() for piece in pieces]


def _parameter_names(params: str, suffix: str) -> list[str]:
    pieces = [piece.split("=", 1)[0].strip() for piece in _split_parameters(params)]
    names: list[str] = []
    if suffix == ".go":
        typed = any(len(piece.split()) > 1 for piece in pieces)
        for piece in pieces:
            words = piece.split()
            if len(words) > 1 or typed:
                names.append(words[0].removeprefix("..."))
            else:
                return []
        return names
    for piece in pieces:
        if suffix == ".java":
            bare = re.sub(r"@\w+(?:\([^)]*\))?|<[^<>]*>|\[\]|\bfinal\b|\.\.\.", " ", piece)
            found = IDENTIFIER.findall(bare)
        else:
            found = IDENTIFIER.findall(re.sub(r"\b(?:val|var|mut|vararg|readonly|public|private|protected)\b", " ", piece.split(":", 1)[0]))
        if not found:
            return []
        names.append(found[-1] if suffix == ".java" else found[0])
    if suffix == ".rs":
        names = [name for name in names if name != "self"]
    return [name for name in names if name != "this"]


def _passes_names(match: re.Match[str], suffix: str) -> bool:
    groups = match.groupdict()
    if groups.get("single"):
        names = [groups["single"]]
    else:
        names = _parameter_names(groups.get("params") or "", suffix)
    passed = [name.strip().removeprefix("...") for name in (match.group("args") or "").split(",") if name.strip()]
    return passed == names


def forwarders(change: Change, text: str) -> Counter[str] | None:
    """Each function of `text` whose whole body forwards to one other call."""
    if Path(change.path).name == "export_test.go":
        return Counter()
    suffix = Path(change.path).suffix
    if suffix in (".py", ".pyi"):
        tree = _parsed(text)
        if tree is None:
            return Counter()
        lines = text.splitlines()
        return Counter(
            lines[node.lineno - 1].strip()
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and not node.decorator_list
            and not (node.name.startswith("__") and node.name.endswith("__"))
            and _forwarded_call(node) is not None
        )
    bare = "\n".join(LINE_COMMENT.sub("", line) for line in text.splitlines())
    return Counter(
        " ".join(match.group(0).split())
        for pattern in (FORWARD_DECLARATION, FORWARD_ARROW)
        for match in pattern.finditer(bare)
        if match.group("name") not in FORWARD_KEYWORDS
        and match.group("callee") not in FORWARD_CALLEES
        and match.group("callee") != match.group("name")
        and _passes_names(match, suffix)
        and not _satisfies_contract(match, suffix)
    )


def _quoted(offenders: list[str]) -> str:
    shown = "; ".join(f'"{body[:72]}"' for body in offenders[:3])
    return shown + (f" (and {len(offenders) - 3} more)" if len(offenders) > 3 else "")


ROOT_CAUSE = (
    "Before any retry, load the `root-cause` skill with the Skill tool and write its numbered "
    "why-chain for this fix in your reply to the user. Do not rephrase the shape to dodge this "
    "check. If the chain shows the origin is out of reach, show it to the user and let them add "
    "it by hand."
)


def _clock_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to add a clock wait to the test file {path}: {_quoted(offenders)}. "
        f"A test never waits on the clock. The pause is a guess at how long the work takes, and "
        f"a loaded machine takes longer. Wait on the event the work produces: a line of output, "
        f"a file, a state, a `threading.Event`, an `asyncio.Event`, `expect(locator)`. Take the "
        f"deadline from the runner's configuration, never from a `timeout` at the call. Where the work offers no event, poll its condition in "
        f"a loop the condition ends. A fake that must hold its answer blocks on an event the "
        f"test sets. Time the product counts comes from an injected clock the test advances. "
        f"A claim that nothing happened waits for a second piece of work and then asserts the "
        f"first left no trace. Deleting or moving an existing wait is allowed. {ROOT_CAUSE}"
    )


def _tolerance_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to add a tolerance match to {path}: {_quoted(offenders)}. "
        f"A value that is close to another says nothing about who caused an event, and a case "
        f"inside the window is misjudged. Carry the cause on the event: report from the input "
        f"that made it, such as the pointer or key handler, or mark the call that issued it and "
        f"clear the mark on the event that answers it. {ROOT_CAUSE}"
    )


def _load_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to add a load-time effect to {path}: {_quoted(offenders)}. "
        f"Loading a module changes nothing outside it. The change is in place for every test "
        f"that runs after the load and for none before, so a test passes only when some other "
        f"module loaded first. Move the statement into a function. The entry point calls it for "
        f"the product: `main`, or the block under `if __name__ == \"__main__\":`. A test calls "
        f"it from a fixture that undoes it at teardown, such as pytest's `monkeypatch`, Go's "
        f"`t.Setenv` and `t.Chdir`, JUnit's `@BeforeEach` with `@AfterEach`, or `beforeEach` "
        f"with `vi.stubEnv`. A search path goes in the runner's configuration."
    )


def _non_null_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to add a non-null assertion to {path}: {_quoted(offenders)}. "
        f"A `!` tells the compiler a value is present and checks nothing, so a missing value "
        f"fails later as a `TypeError` far from its cause. Narrow the type instead: test the "
        f"value and return or throw on the missing case, or give the code a function that "
        f"throws a message naming what was missing, such as `required(value, 'the Insights "
        f"link href')`. Where the value is present by construction, change the type that "
        f"allows its absence. Deleting or rewriting an existing `!` is allowed."
    )


def _forward_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to add a forwarding function to {path}: {_quoted(offenders)}. "
        f"A function that only calls another function adds a name and no logic, so a reader "
        f"opens it to learn what the callee already says. Call the callee where the wrapper "
        f"would be called. Keep a function when it adds something: a default, a conversion, a "
        f"guard, a second step. Deleting or rewriting an existing forwarder is allowed."
    )


def _grew(
    change: Change,
    count: Callable[[Change, str], Counter[str] | None],
    steer: Callable[[str, list[str]], str],
) -> str | None:
    if change.before == change.after:
        return None
    after = count(change, change.after)
    if after is None or after.total() == 0:
        return None
    before = count(change, change.before)
    if before is None or after.total() <= before.total():
        return None
    return steer(comments._relative(change.path), sorted((after - before).elements()))


def check_clock_waits(change: Change) -> str | None:
    return _grew(change, clock_waits, _clock_steer)


def check_tolerance_matches(change: Change) -> str | None:
    return _grew(change, tolerance_matches, _tolerance_steer)


def check_load_effects(change: Change) -> str | None:
    return _grew(change, load_effects, _load_steer)


def check_non_null_assertions(change: Change) -> str | None:
    return _grew(change, non_null_assertions, _non_null_steer)


def check_forwarders(change: Change) -> str | None:
    return _grew(change, forwarders, _forward_steer)


def _nil_error_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to add an error read under an `||` guard to {path}: {_quoted(offenders)}. "
        f"The guard is true when the error is nil and the other clause holds, so the body "
        f"prints `<nil>` or wraps nothing and returns success. Give each cause its own branch: "
        f"one for the error, wrapped, and one for the other condition with a message that "
        f"names what was missing."
    )


def _url_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to add a URL literal outside a named constant to {path}: {_quoted(offenders)}. "
        f"A host written inline points every environment at one place, so a local or staging "
        f"run reaches or prints the wrong one. Derive the host from the environment setting the "
        f"program already reads, and name the fixed part as a constant beside it. A URL that "
        f"never varies still goes in a named constant, so a reader finds every address in one place."
    )


def _env_name_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to spell an environment variable name again in {path}: {_quoted(offenders)}. "
        f"Two spellings of one name drift apart on the next rename and one read sees nothing. "
        f"Name it once as a constant beside the other settings of its module and read the "
        f"constant everywhere."
    )


def _wide_results_steer(path: str, offenders: list[str]) -> str:
    return (
        f"Refusing to add a wide result list or a doubly blanked assignment to {path}: "
        f"{_quoted(offenders)}. A function that returns four values makes each caller pick out "
        f"the ones it needs and blank the rest, so the signature serves no caller. Return a "
        f"named struct, split the function by what callers use, or pass in what differs "
        f"between callers."
    )


def _product(count: Callable[[Change, str], Counter[str] | None]) -> Callable[[Change, str], Counter[str] | None]:
    def counted(change: Change, text: str) -> Counter[str] | None:
        return None if is_test_file(change.path) else count(change, text)

    return counted


def check_nil_error_prints(change: Change) -> str | None:
    return _grew(change, _product(_syntax().nil_error_prints), _nil_error_steer)


def check_url_literals(change: Change) -> str | None:
    return _grew(change, _product(_syntax().url_literals), _url_steer)


def check_env_name_repeats(change: Change) -> str | None:
    if not change.whole:
        return None
    return _grew(change, _product(_syntax().env_name_repeats), _env_name_steer)


def check_wide_results(change: Change) -> str | None:
    return _grew(change, _product(_syntax().wide_results), _wide_results_steer)


@dataclass(frozen=True)
class Check:
    """A rule and the files it reads: `run` returns the denial for a change, or None."""

    files: re.Pattern[str]
    run: Callable[[Change], str | None]

    def __init__(self, files: str, run: Callable[[Change], str | None]) -> None:
        object.__setattr__(self, "files", re.compile(files))
        object.__setattr__(self, "run", run)

    def denial(self, change: Change) -> str | None:
        return self.run(change) if self.files.search(change.path) else None


CHECKS = (
    Check(r"", check_clock_waits),
    Check(r"", check_tolerance_matches),
    Check(r"\.(?:py|go|java|kt|kts|rs|ts|tsx|mts|cts|js|jsx|mjs|cjs)$", check_load_effects),
    Check(r"\.(?:ts|tsx|mts|cts)$", check_non_null_assertions),
    Check(r"\.(?:pyi?|go|java|kt|kts|rs|ts|tsx|mts|cts|js|jsx|mjs|cjs)$", check_forwarders),
)

SYNTAX_CHECKS = (
    Check(r"\.(?:go|ts|tsx|mts|cts|js|jsx|mjs|cjs)$", check_nil_error_prints),
    Check(r"\.(?:py|go|ts|tsx|mts|cts|js|jsx|mjs|cjs)$", check_url_literals),
    Check(r"\.(?:py|go|ts|tsx|mts|cts|js|jsx|mjs|cjs)$", check_env_name_repeats),
    Check(r"\.go$", check_wide_results),
)


def _on_disk(raw: str) -> str | None:
    try:
        return Path(raw).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _edited(text: str, pairs: list[tuple[str, str]], replace_all: bool) -> str:
    for old, new in pairs:
        text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    return text


def _edit_change(raw: str, tool_input: dict[str, object]) -> Change | None:
    pairs = comments._edit_pairs(
        tool_input.get("edits"), tool_input.get("old_string"), tool_input.get("new_string")
    )
    if not pairs:
        return None
    existing = _on_disk(raw)
    if existing is None:
        return Change(raw, "\n".join(old for old, _ in pairs), "\n".join(new for _, new in pairs), False)
    return Change(raw, existing, _edited(existing, pairs, tool_input.get("replace_all") is True), True)


def changes(payload: dict[str, object]) -> list[Change]:
    """Every code file a PreToolUse payload writes, with its text before and after."""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    found: list[Change] = []
    command = tool_input.get("command")
    if isinstance(command, str):
        if comments.PATCH_OPENING in command:
            for raw, new_text, old_text in comments.patch_sections(command):
                if old_text is None:
                    found.append(Change(raw, _on_disk(raw) or "", new_text, True))
                else:
                    found.append(Change(raw, old_text, new_text, False))
        for raw, body in comments.heredoc_writes(command):
            found.append(Change(raw, _on_disk(raw) or "", body, True))
    raw = tool_input.get("file_path")
    tool = payload.get("tool_name")
    if isinstance(raw, str) and tool == "Write":
        content = tool_input.get("content")
        if isinstance(content, str):
            found.append(Change(raw, _on_disk(raw) or "", content, True))
    elif isinstance(raw, str) and tool in ("Edit", "MultiEdit"):
        change = _edit_change(raw, tool_input)
        if change is not None:
            found.append(change)
    return [change for change in found if comments.code_suffix(change.path)]


def grown_shape(found: list[Change], checks: tuple[Check, ...] = CHECKS + SYNTAX_CHECKS) -> str | None:
    """The denial for the first change whose text holds more of a forbidden shape than before."""
    for change in found:
        for check in checks:
            reason = check.denial(change)
            if reason is not None:
                return reason
    return None


COMMAND_DIR = re.compile(r"(?:^|[;&|(]\s*)cd\s+([^\s;&|)]+)|\bgit\s+-C\s+([^\s;&|)]+)")
SNAPSHOTS = Path(os.environ.get("TMPDIR", "/tmp"), "forbidden-shapes")


def _command_dirs(payload: dict[str, object]) -> list[str]:
    """The session folder and every folder a shell command moves into or points git at."""
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    cwd = payload.get("cwd")
    cwd = cwd if isinstance(cwd, str) else os.getcwd()
    if not isinstance(command, str):
        return []
    found = [cwd]
    for match in COMMAND_DIR.finditer(command):
        raw = os.path.expandvars(os.path.expanduser((match.group(1) or match.group(2)).strip("'\"")))
        found.append(str(Path(cwd, raw)))
    return [folder for folder in dict.fromkeys(found) if Path(folder).is_dir()]


def _snapshot_path(payload: dict[str, object]) -> Path | None:
    call = payload.get("tool_use_id")
    if isinstance(call, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", call):
        return SNAPSHOTS / f"{call}.json"
    return None


def snapshot_worktrees(payload: dict[str, object]) -> None:
    """Save the test files a shell command's folders hold apart from HEAD, before it runs."""
    artifacts_guard.snapshot(payload)
    target = _snapshot_path(payload)
    if target is None or payload.get("tool_name") != "Bash":
        return
    held = {change.path: change.after for folder in _command_dirs(payload) for change in worktree_changes(folder)}
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(held), encoding="utf-8")


def tool_after_decision(payload: dict[str, object]) -> str | None:
    """The denial for a shell command whose run grew a shape in a test file, however it wrote it."""
    if _off():
        return None
    artifact_reason = artifacts_guard.tool_after_decision(payload)
    if artifact_reason is not None:
        return artifact_reason
    target = _snapshot_path(payload)
    held: dict[str, str] = {}
    if target is not None and target.is_file():
        held = json.loads(target.read_text(encoding="utf-8"))
        target.unlink()
    found = [
        Change(change.path, held.get(change.path, change.before), change.after, True)
        for folder in _command_dirs(payload)
        for change in worktree_changes(folder)
    ]
    return grown_shape(found, CHECKS)


def shape_decision(payload: dict[str, object]) -> str | None:
    """The denial for a payload that grows the count of a clock wait or a load-time effect."""
    return grown_shape(changes(payload))


def hook_decision(payload: dict[str, object]) -> str | None:
    """The `permissionDecisionReason` for a PreToolUse payload, or None to let it through."""
    if _off():
        return None
    artifact_reason = artifacts_guard.hook_decision(payload)
    if artifact_reason is not None:
        return artifact_reason
    tool_input = payload.get("tool_input")
    if payload.get("tool_name") == "Bash" and isinstance(tool_input, dict):
        command = tool_input.get("command")
        if not isinstance(command, str) or (
            "<<" not in command and comments.PATCH_OPENING not in command
        ):
            snapshot_worktrees(payload)
            return None
    reason = comments.hook_decision(payload) or shape_decision(payload)
    if reason is None:
        snapshot_worktrees(payload)
    return reason


def _git(cwd: str, *args: str) -> str | None:
    done = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False)
    return done.stdout if done.returncode == 0 else None


def _worktree_files(cwd: str) -> tuple[str, list[str], set[str]] | None:
    status = _git(cwd, "status", "--porcelain=v1", "-z", "-uall")
    if status is None:
        return None
    if not status:
        return cwd, [], set()
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if top is None:
        return None
    files: set[str] = set()
    untracked: set[str] = set()
    tokens = status.split("\0")
    index = 0
    while index < len(tokens):
        entry = tokens[index]
        index += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        files.add(path)
        if code == "??":
            untracked.add(path)
        elif "R" in code or "C" in code:
            index += 1
    return top.strip(), sorted(files), untracked


def worktree_changes(cwd: str, tests_only: bool = True) -> list[Change]:
    """Every code file the worktree holds that differs from HEAD, with its text before and after."""
    listed = _worktree_files(cwd)
    if listed is None:
        return []
    root, files, _ = listed
    found: list[Change] = []
    for rel in files:
        if (tests_only and not is_test_file(rel)) or not comments.code_suffix(rel):
            continue
        after = _on_disk(f"{root}/{rel}")
        if after is None:
            continue
        found.append(Change(f"{root}/{rel}", _git(root, "show", f"HEAD:{rel}") or "", after, True))
    return found


def _dropped_error_steer(offenders: list[str]) -> str:
    return (
        f"Refusing to finish with a dropped error: {_quoted(offenders)}. "
        f"Each call returns an error that nothing reads, so a failure there passes as success. "
        f"Handle it, return it wrapped, or remove the call when another mechanism already does "
        f"its work. A discard the code means goes to `_ =` beside the reason the error cannot occur."
    )


def worktree_dropped_errors(cwd: str) -> str | None:
    """The reason for a worktree whose added Go lines drop a returned error, as errcheck reads them."""
    listed = _worktree_files(cwd)
    if listed is None:
        return None
    syntax = _syntax()
    root, files, untracked = listed
    changed: dict[str, set[int] | None] = {}
    for rel in files:
        if not rel.endswith(".go") or is_test_file(rel) or not Path(root, rel).exists():
            continue
        if rel in untracked:
            changed[rel] = None
        else:
            changed[rel] = syntax.added_lines(_git(root, "diff", "-U0", "HEAD", "--", rel) or "")
    offenders = syntax.dropped_errors(Path(root), changed)
    return _dropped_error_steer(offenders) if offenders else None


def after_decision(payload: dict[str, object]) -> str | None:
    """The reason for a Stop payload whose worktree holds more of a forbidden shape than HEAD."""
    cwd = payload.get("cwd")
    if _off() or payload.get("stop_hook_active") or not isinstance(cwd, str):
        return None
    return (
        artifacts_guard.after_decision(payload)
        or grown_shape(worktree_changes(cwd), CHECKS)
        or grown_shape(worktree_changes(cwd, tests_only=False), SYNTAX_CHECKS)
        or worktree_dropped_errors(cwd)
    )


def _blocked_after(decide: Callable[[dict[str, object]], str | None]) -> int:
    try:
        payload = json.load(sys.stdin)
        reason = decide(payload) if isinstance(payload, dict) else None
    except Exception as error:
        print(f"forbidden-shapes: the check failed and let the call through: {error!r}", file=sys.stderr)
        return 0
    if reason is not None:
        print(json.dumps({"decision": "block", "reason": reason}))
    return 0


def main(argv: list[str]) -> int:
    if "--after-tool" in argv:
        return _blocked_after(tool_after_decision)
    if "--after" in argv:
        return _blocked_after(after_decision)
    if "--hook" not in argv:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return 0
    if not isinstance(payload, dict):
        return 0
    try:
        reason = hook_decision(payload)
    except Exception as error:
        print(f"forbidden-shapes: the check failed and let the call through: {error!r}", file=sys.stderr)
        return 0
    if reason is None:
        return 0
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
