"""Shapes read from the syntax tree through ast-grep, and the typed checks a finished worktree runs.

Each counter takes a change and one of its texts and returns a `Counter` of offenders, or None
where the rule does not apply or its tool is missing. A missing tool lets the call through and
says so once on stderr, so a machine without ast-grep or errcheck keeps working.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Protocol

LANGUAGES = {
    ".go": "go",
    ".py": "python",
    **dict.fromkeys((".ts", ".mts", ".cts", ".js", ".mjs", ".cjs"), "typescript"),
    **dict.fromkeys((".tsx", ".jsx"), "tsx"),
}
SCHEME = r"[a-z][a-z0-9+.-]*://"
ERROR_NAME = r"(?i)^(?:\w*err\w*|e|ex)$"
TOOL_SECONDS = 5
TYPED_SECONDS = 50
_told: set[str] = set()


class Texted(Protocol):
    path: str


def _go(snippet: str, selector: str) -> dict[str, Any]:
    return {"pattern": {"context": f"func f() {{ {snippet} }}", "selector": selector}}


def _top_const_js() -> dict[str, Any]:
    top = {"any": [{"kind": "program"}, {"kind": "export_statement", "inside": {"kind": "program"}}]}
    return {"kind": "lexical_declaration", "regex": r"^const\b", "inside": top, "stopBy": "end"}


NIL_ERROR_PRINT = {
    "go": {
        "rule": {
            "any": [
                _go("if $E != nil || $B { $$$ }", "if_statement"),
                _go("if $B || $E != nil { $$$ }", "if_statement"),
            ]
        },
        "constraints": {"E": {"regex": ERROR_NAME}},
    },
    "typescript": {
        "rule": {"any": [{"pattern": "if ($E || $B) $S"}, {"pattern": "if ($B || $E) $S"}]},
        "constraints": {"E": {"kind": "identifier", "regex": ERROR_NAME}},
    },
}
NIL_ERROR_PRINT["tsx"] = NIL_ERROR_PRINT["typescript"]

URL_LITERAL = {
    "go": {
        "rule": {
            "any": [{"kind": "interpreted_string_literal"}, {"kind": "raw_string_literal"}],
            "regex": f"^[\"`]{SCHEME}[^\"`/]",
            "not": {"inside": {"kind": "const_spec", "stopBy": "end"}},
        }
    },
    "typescript": {
        "rule": {
            "any": [{"kind": "string"}, {"kind": "template_string"}],
            "regex": f"^[\"'`]{SCHEME}[^\"'`/$]",
            "not": {
                "any": [
                    {"inside": _top_const_js()},
                    {"inside": {"kind": "import_statement", "stopBy": "end"}},
                ]
            },
        }
    },
    "python": {
        "rule": {
            "kind": "string",
            "regex": f"^[rRbBuUfF]{{0,2}}(?:\"\"\"|'''|\"|'){SCHEME}",
            "not": {
                "any": [
                    {"inside": {"kind": "expression_statement"}},
                    {
                        "inside": {
                            "kind": "assignment",
                            "has": {"field": "left", "regex": r"^[A-Z][A-Z0-9_]*$"},
                            "inside": {"kind": "expression_statement", "inside": {"kind": "module"}},
                            "stopBy": "end",
                        }
                    },
                ]
            },
        }
    },
}
URL_LITERAL["tsx"] = URL_LITERAL["typescript"]

ENV_NAME = {
    "go": {
        "rule": {
            "any": [
                _go("os.Getenv($N)", "call_expression"),
                _go("os.LookupEnv($N)", "call_expression"),
                _go("os.Setenv($N, $V)", "call_expression"),
                _go("os.Unsetenv($N)", "call_expression"),
            ]
        },
        "constraints": {"N": {"kind": "interpreted_string_literal"}},
    },
    "typescript": {
        "rule": {"any": [{"pattern": "process.env[$N]"}, {"pattern": "process.env.$N"}]},
        "constraints": {"N": {"any": [{"kind": "string"}, {"kind": "property_identifier"}]}},
    },
    "python": {
        "rule": {
            "any": [
                {"pattern": "os.getenv($N)"},
                {"pattern": "os.getenv($N, $D)"},
                {"pattern": "os.environ.get($N)"},
                {"pattern": "os.environ.get($N, $D)"},
                {"pattern": "os.environ[$N]"},
            ]
        },
        "constraints": {"N": {"kind": "string"}},
    },
}
ENV_NAME["tsx"] = ENV_NAME["typescript"]

GO_FUNCTIONS = [
    {"kind": "function_declaration"},
    {"kind": "method_declaration"},
    {"kind": "func_literal"},
    {"kind": "method_elem"},
]
WIDE_RESULTS = {
    "go": {"rule": {"kind": "parameter_list", "inside": {"any": GO_FUNCTIONS, "field": "result"}}}
}
BLANK_TARGETS = {
    "go": {
        "rule": {
            "kind": "expression_list",
            "inside": {
                "any": [{"kind": "short_var_declaration"}, {"kind": "assignment_statement"}],
                "field": "left",
            },
        }
    }
}


def _tell(tool: str) -> None:
    if tool not in _told:
        _told.add(tool)
        print(f"forbidden-shapes: {tool} is not on PATH, so its rules let the call through.", file=sys.stderr)


def language(path: str) -> str | None:
    return LANGUAGES.get(Path(path).suffix)


def _ast_grep_command() -> list[str] | None:
    binary = shutil.which("ast-grep")
    if binary is not None:
        return [binary]
    uv = shutil.which("uv")
    script_dir = Path(__file__).resolve().parent
    if uv is not None and (script_dir / "pyproject.toml").is_file():
        return [
            uv, "run", "--quiet", "--isolated", "--frozen", "--no-dev",
            "--project", str(script_dir), "ast-grep",
        ]
    return None


def _matches(rules: dict[str, dict[str, Any]], path: str, text: str) -> list[dict[str, Any]] | None:
    lang = language(path)
    if lang is None or lang not in rules:
        return None
    command = _ast_grep_command()
    if command is None:
        _tell("ast-grep")
        return None
    rule = {"id": "shape", "language": lang, "severity": "info", **rules[lang]}
    try:
        done = subprocess.run(
            [*command, "scan", "--inline-rules", json.dumps(rule), "--stdin", "--json=compact"],
            input=text,
            capture_output=True,
            text=True,
            timeout=TOOL_SECONDS,
            check=False,
        )
        found = json.loads(done.stdout or "[]")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None
    return found if isinstance(found, list) else None


def _single(match: dict[str, Any], name: str) -> dict[str, Any] | None:
    value = match.get("metaVariables", {}).get("single", {}).get(name)
    return value if isinstance(value, dict) else None


def _first_line(match: dict[str, Any]) -> str:
    return str(match.get("text", "")).strip().splitlines()[0].strip()


def _end(node: dict[str, Any] | None) -> int:
    return int(node["range"]["byteOffset"]["end"]) if node else 0


def nil_error_prints(change: Texted, text: str) -> Counter[str] | None:
    """Each `||` guard on an error whose body still reads that error, where it can be nil."""
    if language(change.path) not in NIL_ERROR_PRINT:
        return None
    if "||" not in text:
        return Counter()
    found = _matches(NIL_ERROR_PRINT, change.path, text)
    if found is None:
        return None
    raw = text.encode()
    offenders: Counter[str] = Counter()
    for match in found:
        error, other = _single(match, "E"), _single(match, "B")
        if error is None:
            continue
        body = raw[max(_end(error), _end(other)) : int(match["range"]["byteOffset"]["end"])]
        if re.search(rf"\b{re.escape(error['text'])}\b", body.decode(errors="replace")):
            offenders[_first_line(match)] += 1
    return offenders


def url_literals(change: Texted, text: str) -> Counter[str] | None:
    """Each URL literal outside a named constant."""
    if language(change.path) not in URL_LITERAL:
        return None
    if "://" not in text:
        return Counter()
    found = _matches(URL_LITERAL, change.path, text)
    return None if found is None else Counter(str(match.get("text", "")) for match in found)


def _may_read_env(lang: str, text: str) -> bool:
    if lang == "go":
        return any(token in text for token in ("Getenv", "LookupEnv", "Setenv", "Unsetenv"))
    if lang == "python":
        return "getenv" in text or "environ" in text
    return "process" in text and "env" in text


def env_name_repeats(change: Texted, text: str) -> Counter[str] | None:
    """Each environment variable name a file spells as a literal more than once, past the first."""
    lang = language(change.path)
    if lang is None or lang not in ENV_NAME:
        return None
    if not _may_read_env(lang, text):
        return Counter()
    found = _matches(ENV_NAME, change.path, text)
    if found is None:
        return None
    names = Counter(
        node["text"].strip("\"'`")
        for match in found
        if (node := _single(match, "N")) is not None
    )
    return Counter({name: count - 1 for name, count in names.items() if count > 1})


def _top_level_items(listed: str) -> list[str]:
    inner = listed.strip()[1:-1]
    items, depth, current = [], 0, ""
    for char in inner:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            items.append(current.strip())
            current = ""
        else:
            current += char
    if current.strip():
        items.append(current.strip())
    return items


def wide_results(change: Texted, text: str) -> Counter[str] | None:
    """Each function result list of four or more values, and each assignment that blanks two."""
    if language(change.path) != "go":
        return None
    results = _matches(WIDE_RESULTS, change.path, text) if text.count(",") >= 3 else []
    targets = _matches(BLANK_TARGETS, change.path, text) if ("_" in text and "," in text) else []
    if results is None or targets is None:
        return None
    offenders: Counter[str] = Counter()
    for match in results:
        listed = str(match.get("text", ""))
        if listed.startswith("(") and len(_top_level_items(listed)) >= 4:
            offenders[" ".join(listed.split())] += 1
    for match in targets:
        names = [name.strip() for name in str(match.get("text", "")).split(",")]
        if names.count("_") >= 2:
            offenders[" ".join(str(match.get("text", "")).split())] += 1
    return offenders


HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)


def added_lines(diff: str) -> set[int]:
    """The line numbers a unified diff with no context adds to its file."""
    lines: set[int] = set()
    for match in HUNK.finditer(diff):
        start, count = int(match.group(1)), int(match.group(2) or "1")
        lines.update(range(start, start + count))
    return lines


ERRCHECK_LINE = re.compile(r"^(?P<file>[^:\n]+\.go):(?P<line>\d+):\d+:\s*(?P<call>.+)$", re.MULTILINE)


def _module_root(folder: Path, top: Path) -> Path | None:
    for candidate in (folder, *folder.parents):
        if (candidate / "go.mod").exists():
            return candidate
        if candidate == top:
            return None
    return None


def dropped_errors(top: Path, changed: dict[str, set[int] | None]) -> list[str]:
    """Each call on an added Go line whose returned error nothing reads, as errcheck reports it.

    `changed` maps a Go file relative to `top` to the lines the worktree added, or None for a new
    file whose every line is added.
    """
    if not changed:
        return []
    binary = shutil.which("errcheck")
    if binary is None:
        _tell("errcheck")
        return []
    modules: dict[Path, set[str]] = {}
    for rel in changed:
        folder = (top / rel).parent
        root = _module_root(folder, top)
        if root is not None:
            package = "." if folder == root else f"./{folder.relative_to(root)}"
            modules.setdefault(root, set()).add(package)
    offenders: list[str] = []
    for root, packages in sorted(modules.items()):
        try:
            done = subprocess.run(
                [binary, *sorted(packages)],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=TYPED_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        for found in ERRCHECK_LINE.finditer(done.stdout or ""):
            path = Path(found.group("file"))
            absolute = (path if path.is_absolute() else root / path).resolve()
            try:
                rel = str(absolute.relative_to(top.resolve()))
            except ValueError:
                continue
            lines = changed.get(rel, set())
            if rel in changed and (lines is None or int(found.group("line")) in lines):
                offenders.append(f"{rel}:{found.group('line')}: {found.group('call').strip()}")
    return offenders
