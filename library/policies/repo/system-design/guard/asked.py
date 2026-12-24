#!/usr/bin/env python3
"""Refuse a commit that adds a parameter or a field that no page of the system design asks for.

An addition is a new field of a class, or a new parameter of a function or method that HEAD already
defined under the same qualified name anywhere in the system. A field the class lists in `injects` is
a run setting from its parent flow and never counts. Private names, test files and files outside the
mapped folders are not judged.

One model call per system reads the system's pages and quotes the sentence that asks for each
addition. The quote counts only when the page holds it word for word, so the model never decides. A
line `Unasked: NAME, REASON` in the commit message declares an addition the pages do not ask for. A
model that cannot answer refuses the commit, and a declared addition needs no model.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from contract_code import SOURCE_SUFFIXES, Owner, owners
from design_guard import DesignUnread, base, is_test_file, mapping, tree_folder, unpack_head
from design_tree import Tree, parse_tree

MODEL = "claude-haiku-5-5"
MODEL_SECONDS = 60
MIN_QUOTE_WORDS = 3
SCHEMA = {
    "type": "object",
    "required": ["answers"],
    "additionalProperties": False,
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["addition", "page", "quote"],
                "additionalProperties": False,
                "properties": {"addition": {"type": "string"}, "page": {"type": "string"}, "quote": {"type": "string"}},
            },
        }
    },
}
DECLARATION = re.compile(r"^\s*Unasked:\s*([A-Za-z_][\w.]*)\s*,\s*(\S.*?)\s*$", re.MULTILINE)
HEADER = """You read a system's design pages and say which sentence asks for each addition a code change makes.

An addition is a new parameter of a function or method, or a new field of a class, written OWNER.NAME. For each addition, find the one sentence in the pages below that asks for it: a sentence that names it, or states the behaviour that needs it.

Rules:
- Copy the sentence exactly as the page writes it, with its backticks, asterisks and link brackets. Copy one sentence or one list line. Never join, shorten or reword.
- Give the page's path exactly as it appears after "PAGE " below.
- When no sentence asks for an addition, give an empty page and an empty quote. An empty answer is better than a sentence that does not ask for it.
- Answer each addition once, by its OWNER.NAME.

Additions:
"""


class Unreachable(Exception):
    pass


@dataclass(frozen=True)
class Addition:
    owner: str
    name: str
    where: str
    source: str

    @property
    def label(self) -> str:
        return f"{self.owner}.{self.name}"


def _git(top: str | Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", str(top), *args], input=stdin, capture_output=True, check=False)


def commit_messages(top: str) -> list[str]:
    """The message of each commit since the base."""
    logged = _git(top, "log", "--format=%B%x00", f"{base()}..HEAD").stdout
    return [text.strip("\n") for text in logged.decode("utf-8", errors="replace").split("\0")]


def _staged(top: str, pathspecs: list[str]) -> list[str]:
    done = _git(top, "diff", "--cached", "--name-only", "-z", base(), "--", *pathspecs)
    if done.returncode != 0:
        done = _git(top, "diff", "--cached", "--name-only", "-z", "--", *pathspecs)
    return [p for p in done.stdout.decode("utf-8", errors="replace").split("\0") if Path(p).suffix in SOURCE_SUFFIXES]


def _source_files(base: Path, vocabulary: set[str]) -> list[str]:
    rels = sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.suffix in SOURCE_SUFFIXES and p.is_file())
    return [rel for rel in rels if not is_test_file(rel, vocabulary)]


def _after(top: str, folders: list[str], into: Path) -> None:
    listed = _git(top, "ls-files", "-z", "--", *folders).stdout
    paths = [p for p in listed.split(b"\0") if Path(p.decode("utf-8", errors="replace")).suffix in SOURCE_SUFFIXES]
    if paths:
        _git(top, "checkout-index", "-z", "--stdin", f"--prefix={into}/", stdin=b"\0".join(paths) + b"\0")


def _before(top: str, folders: list[str], into: Path) -> None:
    for folder in folders:
        unpack_head(top, [folder], into)


def _counted(after: Owner, before: Owner | None) -> list[str]:
    if after.kind == "class":
        known = before.parameters if before is not None and before.kind == "class" else {}
    elif before is not None and before.kind == after.kind:
        known = before.parameters
    else:
        return []
    return [name for name in after.parameters if name not in known]


def additions(top: str, tree: Tree, folders: dict[str, str], pathspecs: list[str]) -> dict[str, list[Addition]]:
    staged = _staged(top, pathspecs)
    systems: dict[str, list[str]] = {}
    for folder, name in folders.items():
        if name in tree.nodes:
            systems.setdefault(tree.nodes[name].system, []).append(folder)
    found: dict[str, list[Addition]] = {}
    for system, mapped in systems.items():
        words = tree.vocabulary(system)
        touched = {
            rel for rel in staged if any(rel.startswith(f + "/") for f in mapped) and not is_test_file(rel, words)
        }
        if not touched:
            continue
        with tempfile.TemporaryDirectory() as scratch:
            after_dir, before_dir = Path(scratch, "after"), Path(scratch, "before")
            after_dir.mkdir()
            before_dir.mkdir()
            _after(top, mapped, after_dir)
            _before(top, mapped, before_dir)
            after = owners(after_dir, _source_files(after_dir, words))
            before = owners(before_dir, _source_files(before_dir, words))
            for qualified, owner in sorted(after.items()):
                if owner.where not in touched:
                    continue
                lines = (after_dir / owner.where).read_text(encoding="utf-8").splitlines()
                for name in _counted(owner, before.get(qualified)):
                    line = owner.parameters[name]
                    found.setdefault(system, []).append(Addition(qualified, name, f"{owner.where}:{line}", lines[line - 1].strip()))
    return found


def message_texts(command: str, cwd: Path) -> list[str]:
    try:
        words = shlex.split(command)
    except ValueError:
        return [command]
    texts: list[str] = []
    files: list[str] = []
    index = 0
    while index < len(words):
        word = words[index]
        following = words[index + 1] if index + 1 < len(words) else ""
        if word in ("-m", "--message"):
            texts.append(following)
            index += 1
        elif word in ("-F", "--file"):
            files.append(following)
            index += 1
        elif word.startswith("--message="):
            texts.append(word.removeprefix("--message="))
        elif word.startswith("--file="):
            files.append(word.removeprefix("--file="))
        elif word.startswith("-m") and not word.startswith("--"):
            texts.append(word[2:])
        elif word.startswith("-F") and not word.startswith("--"):
            files.append(word[2:])
        index += 1
    for name in files:
        try:
            texts.append((cwd / name).read_text(encoding="utf-8"))
        except OSError:
            continue
    return texts


def declared(texts: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for text in texts:
        for name, reason in DECLARATION.findall(text):
            found.setdefault(name, reason)
    return found


def pages(tree: Tree, system: str) -> dict[str, str]:
    return {node.path: (tree.root / node.path).read_text(encoding="utf-8") for node in tree.nodes.values() if node.system == system}


def prompt(missing: list[Addition], texts: dict[str, str]) -> str:
    listed = "".join(f"- {a.label}: `{a.source}` in {a.where}\n" for a in missing)
    shown = "".join(f"PAGE {path}\n{text}\nEND PAGE\n" for path, text in sorted(texts.items()))
    return f"{HEADER}{listed}\nPages:\n{shown}"


def ask_model(text: str) -> list[dict[str, str]]:
    command = [
        "claude", "-p", "--model", MODEL, "--tools", "", "--max-turns", "3",
        "--setting-sources", "user", "--settings", '{"disableAllHooks": true}', "--strict-mcp-config",
        "--json-schema", json.dumps(SCHEMA), "--output-format", "json", "--no-session-persistence",
    ]
    with tempfile.TemporaryDirectory() as scratch:
        try:
            done = subprocess.run(command, input=text, capture_output=True, text=True, cwd=scratch, timeout=MODEL_SECONDS, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Unreachable(type(error).__name__) from error
    try:
        payload = json.loads(done.stdout)
        if payload.get("is_error"):
            raise Unreachable("the model reported an error")
        rows = payload["structured_output"]["answers"]
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Unreachable(f"exit {done.returncode}, no structured answer") from error
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("addition", "page", "quote")) for row in rows
    ):
        raise Unreachable("a wrong answer shape")
    return [{k: row[k] for k in ("addition", "page", "quote")} for row in rows]


def _cache_file(text: str) -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "agent-hooks" / "asked" / f"{hashlib.sha256((MODEL + chr(10) + text).encode()).hexdigest()}.json"


def cached(text: str) -> list[dict[str, str]] | None:
    try:
        rows = json.loads(_cache_file(text).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rows if isinstance(rows, list) else None


def keep(text: str, answers: list[dict[str, str]]) -> None:
    target = _cache_file(text)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=target.parent, suffix=".tmp", delete=False, encoding="utf-8") as out:
            json.dump(answers, out)
        os.replace(out.name, target)
    except OSError:
        return


def _norm(text: str) -> str:
    return " ".join(text.split())


def verified(answers: list[dict[str, str]], missing: list[Addition], texts: dict[str, str]) -> dict[str, tuple[str, str]]:
    labels = {a.label for a in missing}
    found: dict[str, tuple[str, str]] = {}
    for answer in answers:
        label, page, quote = answer["addition"], answer["page"], answer["quote"]
        if label not in labels or label in found or page not in texts:
            continue
        if len(_norm(quote).split()) >= MIN_QUOTE_WORDS and _norm(quote) in _norm(texts[page]):
            found[label] = (page, quote)
    return found


def refusal(system: str, refused: list[Addition], cause: str | None) -> str:
    lines = [f"The commit adds {len(refused)} parameters or fields that no page of the `{system}` design asks for:"]
    lines += [f"  `{a.label}` at {a.where}" for a in refused]
    if cause is not None:
        lines.append(f"The design model could not answer ({cause}), so no addition was matched to a page.")
    lines += [
        "For each one, either:",
        "  - delete it, restage, and commit again, or",
        f"  - keep it and add a line to the commit message: `Unasked: NAME, REASON`, such as `Unasked: {refused[0].label}, the operator asked for it`.",
        "A declared addition passes and stays in the log for the operator. A change to the design itself goes to the operator first.",
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    cwd = str(Path.cwd())
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False).stdout.strip()
    folders = mapping(top) if top else {}
    if not folders:
        return 0
    try:
        folder = tree_folder(cwd)
    except DesignUnread as error:
        print(error)
        return 1
    if folder is None:
        return 0
    tree = parse_tree(folder)
    found = additions(top, tree, folders, argv)
    message = message_texts(os.environ.get("AGENT_COMMIT_COMMAND", ""), Path(os.environ.get("AGENT_COMMIT_CWD") or cwd))
    declarations = declared([*message, *commit_messages(top)])
    passing: list[str] = []
    refusals: list[str] = []
    for system, added in sorted(found.items()):
        missing: list[Addition] = []
        for addition in added:
            reason = declarations.get(addition.label) or declarations.get(addition.name)
            if reason is None:
                missing.append(addition)
            else:
                passing.append(f"Unasked: {addition.label}, {reason}")
        if not missing:
            continue
        texts = pages(tree, system)
        text = prompt(missing, texts)
        answers = cached(text)
        cause = None
        if answers is None:
            try:
                answers = ask_model(text)
                keep(text, answers)
            except Unreachable as error:
                answers, cause = [], str(error)
        matched = verified(answers, missing, texts)
        passing += [f'Asked: {label} by {page}: "{quote}"' for label, (page, quote) in matched.items()]
        refused = [a for a in missing if a.label not in matched]
        if refused:
            refusals.append(refusal(system, refused, cause))
    if refusals:
        print("\n".join(refusals))
        return 1
    if passing:
        print("\n".join(passing))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
