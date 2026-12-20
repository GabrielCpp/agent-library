#!/usr/bin/env python3
"""Make every foreground shell call carry a timeout, filling it from past calls when it can.

The guard reads one PreToolUse call on stdin. A call that runs in the background gets at most
two hours, and the agent states how long. A background call with no ``timeout`` of its own is
refused, so the agent estimates one, and so is a call whose ``timeout`` commands add up to more
than two hours. On Claude and OpenCode the timeout parameter counts as the estimate, and the guard
wraps the command in it. A timeout learned in the foreground never stands in for the estimate,
because it stops at ten minutes. A background call that runs ``until``, ``while`` or ``pgrep``,
as a command or in a ``bash -c`` script, is refused even inside a ``timeout``: the harness already
reports when a background command ends. A ``while read`` walks its input, so it passes inside a
``timeout <duration>`` command.

A foreground loop is held too, because Claude Code moves a command that reaches its timeout to the
background instead of ending it. An ``until`` or a ``while`` needs a ``timeout <duration>`` command
around it on Claude and OpenCode. One that waits on ``pgrep`` is refused on every harness, because
the pattern can match the waiting shell. A ``while read`` passes.

The guard reads a command as tokens and abstracts each argument: a path becomes ``<path>``,
a number ``<n>`` and any other quoted or odd word ``<arg>``. ``cd /a/b && git status`` has the
shape ``cd <path> && git status``. Each simple command also has a signature: its program and
the plain words that follow it, two at most, so ``pytest -q tests/a.py`` and ``pytest -q tests/b.py`` share
``pytest -q``. No key holds the working folder, so what one folder teaches serves them all.

A foreground call that sets a timeout passes, and the guard records that timeout under the
command's shape and under the signature of each command in it.

A call with no timeout takes the last timeout recorded for its shape. Else the guard bounds
each simple command and adds the bounds up. A builtin such as ``cd`` bounds to nothing. A
``timeout <duration>`` prefix bounds to its duration. A well-known quick command, such as
``ls``, ``grep`` or ``git status``, bounds to its value in a fixed table. Any other command
bounds to the largest recent timeout of its signature, else to the timeout the hook ships for
that signature in ``baseline.json``. A call with a command nothing bounds is refused, so the
agent estimates its own timeout and retries.

``--baseline OUT`` writes that shipped table from the last 60 days of shell history. It keeps a
signature that ran at least 10 times, with the 90th percentile of its timeouts. It drops a shell,
an interpreter or a wrapper, a command the fixed table bounds, a program not on ``PATH`` and an
argument with a digit. ``--exclude FILE`` drops each signature with a word that holds a name the
file lists, one per line. Read the table before it ships, because the repo is public.

``--harness`` names the harness that runs the guard. Claude and OpenCode carry a timeout
parameter, so the guard rewrites that parameter and leaves the command alone. Claude's auto
mode accepts that rewrite, because the command its review saw is unchanged. Every other
harness gets the command wrapped in coreutils ``timeout``. On Antigravity, the rewrite also
sets ``permissionDecision: "allow"`` so the bridge converts it to ``overwrite.CommandLine``. A machine
with no ``timeout`` or ``gtimeout`` leaves the command as is.

A command can bound itself with ``timeout <duration>``. Each of its pipelines must start
with a timed command, or run only instant builtins such as ``cd`` and ``export``, so
``cd /repo && timeout 30 curl -s url | jq .`` bounds itself. Such a command passes on every
harness, and the guard learns the sum of its durations. Claude and OpenCode also get that
sum, plus a kill margin, as their timeout parameter when the call sets none.

``--seed`` fills the cache from the shell calls of the last 14 days, in the history of every
harness the guard serves: Claude's transcripts, Copilot's session events, OpenCode's database
and Antigravity's transcripts. Each harness's history sits where the clock guard reads it. A
call teaches the timeout parameter where its harness has one, and its own ``timeout <duration>``
everywhere. The guard's install runs the seed. A seed never replaces a key the guard used more
recently, and it always exits 0.

The cache lives in ``$REQUIRE_TIMEOUT_CACHE``, else ``$XDG_CACHE_HOME/agent-hooks``, else
``~/.cache/agent-hooks``. A cache the guard cannot read, or one an older guard wrote, counts
as empty.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TypeVar, cast

from hookkit.cli import harness as named_harness
from hookkit.values import as_list, as_object, parse_json

T = TypeVar("T")

MAX_TIMEOUT_MS = 600_000
BACKGROUND_MAX_MS = 7_200_000
UNCAPPED_MS = sys.maxsize
KILL_AFTER_SECONDS = 5
NATIVE_HARNESSES = {"claude", "opencode"}
TIMEOUT_PROGRAMS = ("timeout", "gtimeout")
TIMEOUT_VALUE_OPTIONS = {"-k", "-s", "--kill-after", "--signal"}
SHELLS = {"bash", "sh"}
DURATION = re.compile(r"^(\d+(?:\.\d+)?)([smhd]?)$")
DURATION_SECONDS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
CACHE_VERSION = 2
MAX_ENTRIES_PER_KIND = 2500
RECENT = 5
SIGNATURE_WORDS = 2
SEED_DAYS = 14
BASELINE_DAYS = 60
BASELINE_MIN_CALLS = 10
BASELINE_PATH = Path(__file__).resolve().parent / "baseline.json"
STALE_TEMP_SECONDS = 3600
USED_TOUCH_SECONDS = 3600
PRUNE_SLACK = 250
SQLITE_BATCH = 900
SEPARATORS = {"&&", "||", ";", ";;", "|", "|&", "&", "(", ")", "\n"}
PIPES = {"|", "|&"}
REDIRECT = re.compile(r"^(?:\d*|&)(?:>>?|<<?<?|>\||<>|>&|<&)$")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
HEREDOC_BODY = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1.*?\n\t*\2(?=\n|$)", re.DOTALL)
PLAIN_WORD = re.compile(r"^-{0,2}[A-Za-z][A-Za-z0-9_:-]*$")
NUMBER = re.compile(r"^-?\d+(?:\.\d+)?[A-Za-z%]?$")
INSTANT_PROGRAMS = {"cd", "pushd", "popd", "export", "set", "unset", "echo", "true", ":", "for", "done", "fi", "esac", "}"}
POLL_PROGRAMS = {"until", "while", "pgrep"}
COMMAND_PREFIXES = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time"}
LEADING_KEYWORDS = COMMAND_PREFIXES - POLL_PROGRAMS
UNSHIPPED_PROGRAMS = {
    *SHELLS, *TIMEOUT_PROGRAMS, *INSTANT_PROGRAMS, "python", "python3", "node", "perl", "bun", "nohup",
    "setsid", "xargs", "nice", "env", "sudo", "ssh", "scp", "sleep", "kill", "pkill", "systemd-run",
}
QUICK_MS = 5_000
SEARCH_MS = 30_000
GIT_READ_MS = 15_000
GIT_LOCAL_WRITE_MS = 30_000
WELL_KNOWN_MS = {
    **dict.fromkeys((
        "ls", "pwd", "cat", "head", "tail", "wc", "printf", "basename", "dirname", "realpath",
        "readlink", "stat", "file", "which", "type", "date", "whoami", "hostname", "uname", "false",
        "test", "[", "env", "printenv", "nl", "cut", "tr", "uniq", "column", "paste", "comm", "seq",
        "tee", "mkdir", "touch", "ln", "chmod",
    ), QUICK_MS),
    **dict.fromkeys(("grep", "egrep", "rg", "find", "sed", "awk", "jq", "sort", "diff", "cp", "mv", "rm", "du"), SEARCH_MS),
}
GIT_SUBCOMMAND_MS = {
    **dict.fromkeys((
        "status", "log", "diff", "show", "branch", "rev-parse", "ls-files", "grep", "config",
        "remote", "check-ignore", "blame", "merge-base", "cat-file", "describe", "shortlog",
        "for-each-ref", "show-ref", "symbolic-ref", "rev-list", "ls-tree", "diff-tree", "name-rev",
        "tag", "mv", "rm",
    ), GIT_READ_MS),
    **dict.fromkeys(("add", "stash", "worktree", "checkout", "switch", "restore", "reset"), GIT_LOCAL_WRITE_MS),
}
GIT_VALUE_OPTIONS = {"-C", "-c"}
GIT_PROGRAMS = {"git"}


def cache_path() -> Path:
    override = os.environ.get("REQUIRE_TIMEOUT_CACHE")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "agent-hooks" / "require-timeout.json"


def normalized(command: str) -> str:
    return " ".join(command.split())


@lru_cache(maxsize=64)
def _tokens(command: str) -> tuple[str, ...] | None:
    lexer = shlex.shlex(HEREDOC_BODY.sub(" ", command), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return tuple(lexer)
    except ValueError:
        return None


def tokens_of(command: str) -> list[str] | None:
    tokens = _tokens(command)
    return None if tokens is None else list(tokens)


def simple_commands(tokens: list[str]) -> list[tuple[list[str], str]]:
    """Each simple command in *tokens* with the separator that ends it, redirections left out."""
    found: list[tuple[list[str], str]] = []
    words: list[str] = []
    skip_next = False
    for token in tokens + [";"]:
        if skip_next:
            skip_next = False
        elif token in SEPARATORS:
            found.append((words, token))
            words = []
        elif REDIRECT.match(token):
            skip_next = True
        else:
            words.append(token)
    return found


def command_words(words: list[str]) -> list[str]:
    """*words* without the variable assignments and shell keywords that lead it."""
    index = 0
    while index < len(words) and (ASSIGNMENT.match(words[index]) or words[index] in LEADING_KEYWORDS):
        index += 1
    return words[index:]


def abstract(word: str) -> str:
    if word.startswith("-") and "=" in word:
        name, value = word.split("=", 1)
        return f"{name}={abstract(value)}"
    if PLAIN_WORD.match(word):
        return word
    if NUMBER.match(word):
        return "<n>"
    if "/" in word or word.startswith(("~", ".", "$")) or re.match(r"^[\w.-]+\.\w+$", word):
        return "<path>"
    return "<arg>"


def shape(command: str) -> str:
    """*command* with every argument abstracted, so paths and numbers do not tell calls apart."""
    tokens = tokens_of(command)
    if tokens is None:
        return f"raw {normalized(command)}"
    parts: list[str] = []
    for words, separator in simple_commands(tokens):
        kept = command_words(words)
        if kept:
            parts.append(" ".join(abstract(word) for word in kept))
            parts.append(separator)
        elif separator in {"(", ")"}:
            parts.append(separator)
    while parts and parts[-1] in {";", "\n", "&"}:
        _ = parts.pop()
    return " ".join(parts)


def signature(words: list[str]) -> str | None:
    """The program *words* runs and up to two plain words after it, or None for an instant builtin."""
    words = command_words(words)
    bounded = timed(words)
    if bounded is not None:
        words = command_words(bounded[1])
    if not words:
        return None
    program = os.path.basename(words[0])
    if program in INSTANT_PROGRAMS:
        return None
    kept = [program]
    for word in words[1:]:
        if len(kept) > SIGNATURE_WORDS or not PLAIN_WORD.match(word):
            break
        kept.append(word)
    return " ".join(kept)


def well_known_ms(words: list[str]) -> int | None:
    """The table bound of a well-known quick command, or None for any other."""
    program = os.path.basename(words[0])
    if program in WELL_KNOWN_MS:
        return WELL_KNOWN_MS[program]
    if program not in GIT_PROGRAMS:
        return None
    index = 1
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in GIT_VALUE_OPTIONS else 1
    return GIT_SUBCOMMAND_MS.get(words[index]) if index < len(words) else None


def script_commands(script: str) -> list[list[str]]:
    """The words of each simple command in *script*, where a line break ends a command too."""
    text = HEREDOC_BODY.sub(" ", script).replace("\\\n", " ")
    lexer = shlex.shlex(text, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = ["\n" if "\n" in token and not token.strip("();<>|&\n") else token for token in lexer]
    except ValueError:
        return []
    return [words for words, _ in simple_commands(tokens)]


@dataclass
class Poll:
    """One ``until``, ``while`` or ``pgrep`` a command runs, and whether a ``timeout`` ends it."""

    word: str
    bounded: bool
    reads: bool = False


def polls(script: str, bounded: bool = False) -> Iterator[Poll]:
    """Each poll *script* runs, those in a ``timeout`` or a ``bash -c`` script included."""
    for words in script_commands(script):
        while words and (ASSIGNMENT.match(words[0]) or words[0] in COMMAND_PREFIXES):
            if words[0] in {"until", "while"}:
                tested = command_words(words[1:])
                yield Poll(words[0], bounded, reads=words[0] == "while" and tested[:1] == ["read"])
            words = words[1:]
        if not words:
            continue
        if os.path.basename(words[0]) == "pgrep":
            yield Poll("pgrep", bounded)
        inner = timed(words, UNCAPPED_MS)
        if inner is not None:
            yield from polls(shlex.join(inner[1]), bounded=True)
            continue
        for shell, flag, body in zip(words, words[1:], words[2:]):
            if os.path.basename(shell) in SHELLS and flag == "-c":
                yield from polls(body, bounded)


def poll_refusal(command: str, background: bool, harness: str) -> str | None:
    """Why *command* may not poll the way it does, or None when nothing in it can wait forever."""
    found = list(polls(command))
    loops = [poll for poll in found if poll.word != "pgrep" and not poll.reads]
    if background:
        if any(not poll.reads for poll in found):
            return WAIT_REFUSAL
        return READ_REFUSAL if any(not poll.bounded for poll in found) else None
    if loops and "pgrep" in command:
        return PGREP_REFUSAL
    if harness in NATIVE_HARNESSES and any(not poll.bounded for poll in loops):
        return LOOP_REFUSAL
    return None


Bound = int | str | None


@dataclass
class Plan:
    """The keys a command teaches and reads: its shape, each simple command's bound and signature.

    A bound is a fixed time in ms, the signature key whose history bounds it, or None.
    """

    shape: str
    bounds: list[Bound]
    signatures: list[str]

    @property
    def teaches(self) -> list[str]:
        return [self.shape, *self.signatures]


def shape_key(command: str) -> str:
    return f"shape\0{shape(command)}"


def plan(command: str) -> Plan:
    tokens = tokens_of(command)
    if tokens is None:
        return Plan(shape_key(command), [None], [])
    commands = [words for words, _ in simple_commands(tokens)]
    signatures = [f"sig\0{sig}" for sig in map(signature, commands) if sig]
    return Plan(shape_key(command), [segment_bound(words) for words in commands], list(dict.fromkeys(signatures)))


def segment_bound(words: list[str]) -> Bound:
    words = command_words(words)
    if not words or os.path.basename(words[0]) in INSTANT_PROGRAMS:
        return 0
    bounded = timed(words)
    if bounded is not None:
        return bounded[0]
    known = well_known_ms(words)
    if known is not None:
        return known
    sig = signature(words)
    return f"sig\0{sig}" if sig else None


def as_ints(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    items = cast("list[object]", value)
    return [item for item in items if isinstance(item, int) and not isinstance(item, bool)]


@dataclass
class Entry:
    """The recent timeouts recorded under one key, and when the key was last used."""

    timeouts: list[int]
    used: float

    @classmethod
    def parse(cls, value: object) -> Entry | None:
        data = as_object(value)
        if data is None:
            return None
        used = data.get("used")
        timeouts = as_ints(data.get("timeouts"))
        if not timeouts or not isinstance(used, (int, float)):
            return None
        return cls(timeouts, float(used))

    def add(self, timeout: int, used: float) -> None:
        self.timeouts = self.timeouts[-(RECENT - 1):] + [timeout]
        self.used = max(self.used, used)


Entries = dict[str, Entry]


def newest(entries: Entries) -> Entries:
    """The newest entries of each key kind, at most ``MAX_ENTRIES_PER_KIND`` each."""
    kept: Entries = {}
    for kind in {name.split("\0", 1)[0] for name in entries}:
        mine = [item for item in entries.items() if item[0].split("\0", 1)[0] == kind]
        kept.update(sorted(mine, key=lambda item: item[1].used)[-MAX_ENTRIES_PER_KIND:])
    return kept


class Cache:
    """Recent timeouts per key, kept in a SQLite WAL database migrated from legacy JSON."""

    path: Path
    _db_path: Path

    def __init__(self, path: Path) -> None:
        self.path = path
        self._db_path = path.with_suffix(".sqlite") if path.suffix else Path(f"{path}.sqlite")

    def _remove_db_files(self) -> None:
        for candidate in (self._db_path, Path(f"{self._db_path}-wal"), Path(f"{self._db_path}-shm")):
            try:
                candidate.unlink()
            except OSError:
                continue

    def _load_legacy_json(self) -> Entries:
        try:
            data = as_object(parse_json(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}
        if (data or {}).get("version") != CACHE_VERSION:
            return {}
        stored = as_object((data or {}).get("entries")) or {}
        entries: Entries = {}
        for name, value in stored.items():
            entry = Entry.parse(value)
            if entry is not None:
                entries[name] = entry
        return entries

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        _ = conn.execute("PRAGMA journal_mode = WAL")
        _ = conn.execute("PRAGMA synchronous = NORMAL")
        _ = conn.execute("PRAGMA busy_timeout = 2000")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == CACHE_VERSION:
            return
        _ = conn.execute("DROP TABLE IF EXISTS entries")
        _ = conn.execute(
            "CREATE TABLE entries ("
            "name TEXT PRIMARY KEY, "
            "kind TEXT NOT NULL, "
            "timeouts TEXT NOT NULL, "
            "used REAL NOT NULL)"
        )
        _ = conn.execute("CREATE INDEX idx_entries_kind_used ON entries(kind, used)")
        legacy = newest(self._load_legacy_json()) if self.path.is_file() else {}
        if legacy:
            rows = [
                (name, name.split("\0", 1)[0], json.dumps(entry.timeouts), entry.used)
                for name, entry in legacy.items()
            ]
            _ = conn.executemany(
                "INSERT OR REPLACE INTO entries (name, kind, timeouts, used) VALUES (?, ?, ?, ?)",
                rows,
            )
        _ = conn.execute(f"PRAGMA user_version = {CACHE_VERSION}")
        conn.commit()

    def _fetch_rows(self, conn: sqlite3.Connection, names: list[str]) -> dict[str, tuple[list[int], float]]:
        rows: dict[str, tuple[list[int], float]] = {}
        unique = list(dict.fromkeys(names))
        for start in range(0, len(unique), SQLITE_BATCH):
            chunk = unique[start : start + SQLITE_BATCH]
            marks = ",".join("?" for _ in chunk)
            for name, raw_timeouts, used in conn.execute(
                f"SELECT name, timeouts, used FROM entries WHERE name IN ({marks})",
                chunk,
            ):
                try:
                    timeouts = as_ints(parse_json(raw_timeouts))
                except ValueError:
                    continue
                if timeouts:
                    rows[str(name)] = (timeouts, float(used))
        return rows

    def _prune_kind(self, conn: sqlite3.Connection, kind: str, slack: int = 0) -> None:
        count = conn.execute("SELECT COUNT(*) FROM entries WHERE kind = ?", (kind,)).fetchone()[0]
        if count <= MAX_ENTRIES_PER_KIND + slack:
            return
        _ = conn.execute(
            "DELETE FROM entries WHERE name IN ("
            "SELECT name FROM entries WHERE kind = ? ORDER BY used DESC LIMIT -1 OFFSET ?"
            ")",
            (kind, MAX_ENTRIES_PER_KIND),
        )

    def _run_db(self, work: Callable[[sqlite3.Connection], T], default: T) -> T:
        for attempt in range(2):
            try:
                self._db_path.parent.mkdir(parents=True, exist_ok=True)
                with closing(sqlite3.connect(self._db_path, timeout=2.0)) as conn:
                    self._init_schema(conn)
                    return work(conn)
            except sqlite3.DatabaseError:
                self._remove_db_files()
                if attempt == 1:
                    return default
            except (OSError, sqlite3.Error):
                return default
        return default

    def record(self, names: list[str], timeout: int) -> None:
        if not names:
            return

        def work(conn: sqlite3.Connection) -> None:
            now = time.time()
            existing = self._fetch_rows(conn, names)
            updated: dict[str, Entry] = {}
            for name in names:
                if name in updated:
                    updated[name].add(timeout, now)
                elif name in existing:
                    entry = Entry(list(existing[name][0]), existing[name][1])
                    entry.add(timeout, now)
                    updated[name] = entry
                else:
                    updated[name] = Entry([timeout], now)
            rows = [
                (name, name.split("\0", 1)[0], json.dumps(entry.timeouts), entry.used)
                for name, entry in updated.items()
            ]
            _ = conn.executemany(
                "INSERT INTO entries (name, kind, timeouts, used) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET timeouts = excluded.timeouts, used = excluded.used",
                rows,
            )
            for kind in {name.split("\0", 1)[0] for name in updated}:
                self._prune_kind(conn, kind, slack=PRUNE_SLACK)
            conn.commit()

        self._run_db(work, None)

    def merge(self, learned: Entries) -> int:
        """Add *learned*, keeping each entry the guard used more recently. The count it added."""
        if not learned:
            return 0

        def work(conn: sqlite3.Connection) -> int:
            existing = self._fetch_rows(conn, list(learned))
            rows: list[tuple[str, str, str, float]] = []
            kinds: set[str] = set()
            for name, entry in learned.items():
                current = existing.get(name)
                if current is None or current[1] < entry.used:
                    kind = name.split("\0", 1)[0]
                    kinds.add(kind)
                    rows.append((name, kind, json.dumps(entry.timeouts), entry.used))
            if not rows:
                return 0
            _ = conn.executemany(
                "INSERT INTO entries (name, kind, timeouts, used) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET timeouts = excluded.timeouts, used = excluded.used",
                rows,
            )
            for kind in kinds:
                self._prune_kind(conn, kind)
            conn.commit()
            return len(rows)

        return self._run_db(work, 0)

    def _baseline_total(self, command: Plan) -> int | None:
        total = 0
        for bound in command.bounds:
            if isinstance(bound, int):
                total += bound
                continue
            shipped = baseline().get(bound.split("\0", 1)[1]) if bound else None
            if shipped is None:
                return None
            total += shipped
        return max(total, QUICK_MS)

    def lookup(self, command: Plan) -> int | None:
        if not self._db_path.is_file() and not self.path.is_file():
            return self._baseline_total(command)

        def work(conn: sqlite3.Connection) -> int | None:
            now = time.time()
            row = conn.execute(
                "SELECT timeouts, used FROM entries WHERE name = ?",
                (command.shape,),
            ).fetchone()
            if row is not None:
                try:
                    timeouts = as_ints(parse_json(row[0]))
                except ValueError:
                    timeouts = []
                if timeouts:
                    if now - float(row[1]) > USED_TOUCH_SECONDS:
                        _ = conn.execute("UPDATE entries SET used = ? WHERE name = ?", (now, command.shape))
                        conn.commit()
                    return timeouts[-1]
            needed = [bound for bound in command.bounds if isinstance(bound, str) and bound]
            found = self._fetch_rows(conn, needed) if needed else {}
            total = 0
            to_touch: list[str] = []
            for bound in command.bounds:
                if isinstance(bound, int):
                    total += bound
                    continue
                hit = found.get(bound) if bound else None
                if hit is not None:
                    total += max(hit[0])
                    if now - hit[1] > USED_TOUCH_SECONDS:
                        to_touch.append(bound)
                    continue
                shipped = baseline().get(bound.split("\0", 1)[1]) if bound else None
                if shipped is None:
                    return None
                total += shipped
            if to_touch:
                _ = conn.executemany(
                    "UPDATE entries SET used = ? WHERE name = ?",
                    [(now, name) for name in dict.fromkeys(to_touch)],
                )
                conn.commit()
            return max(total, QUICK_MS)

        return self._run_db(work, self._baseline_total(command))

    def sweep(self) -> None:
        """Delete the temporary files a write cut short left beside the cache."""
        cutoff = time.time() - STALE_TEMP_SECONDS
        try:
            for path in self.path.parent.glob(".require-timeout-*"):
                if path.stat().st_mtime < cutoff:
                    path.unlink()
        except OSError:
            return


def duration_ms(word: str, cap: int = MAX_TIMEOUT_MS) -> int | None:
    match = DURATION.match(word)
    if not match:
        return None
    seconds = float(match.group(1)) * DURATION_SECONDS[match.group(2)]
    return valid_timeout(seconds * 1000, cap)


def timed(words: list[str], cap: int = MAX_TIMEOUT_MS) -> tuple[int, list[str]] | None:
    """The timeout a simple command starting with ``timeout <duration>`` sets, and what it runs."""
    if not words or os.path.basename(words[0]) not in TIMEOUT_PROGRAMS:
        return None
    index = 1
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in TIMEOUT_VALUE_OPTIONS else 1
    if index + 1 >= len(words):
        return None
    timeout = duration_ms(words[index], cap)
    return None if timeout is None else (timeout, words[index + 1:])


def pipelines(tokens: list[str]) -> list[list[list[str]]]:
    """The pipelines in *tokens*, each a list of its stages' words."""
    found: list[list[list[str]]] = [[[]]]
    for token in tokens:
        if token in PIPES:
            found[-1].append([])
        elif token in SEPARATORS:
            found.append([[]])
        else:
            found[-1][-1].append(token)
    return [[stage for stage in line if stage] for line in found if any(line)]


def stage_bound(words: list[str], cap: int = MAX_TIMEOUT_MS) -> int | None:
    """The time *words* may run: 0 for an instant builtin, a ``timeout`` duration, or None."""
    while words and ASSIGNMENT.match(words[0]):
        words = words[1:]
    if not words or os.path.basename(words[0]) in INSTANT_PROGRAMS:
        return 0
    bounded = timed(words, cap)
    return None if bounded is None else bounded[0]


def own_timeout(command: str, cap: int = MAX_TIMEOUT_MS) -> tuple[int, str] | None:
    """The total time the ``timeout`` commands inside *command* allow it, and what to learn it for.

    Every pipeline must start with a timed command, or run only instant builtins.
    A command that is one timed simple command teaches what it runs.
    """
    tokens = tokens_of(command)
    if not tokens:
        return None
    total = 0
    for line in pipelines(tokens):
        bounds = [stage_bound(stage, cap) for stage in line]
        if bounds[0]:
            total += bounds[0]
        elif all(bound == 0 for bound in bounds):
            continue
        else:
            return None
    if not total:
        return None
    if any(token in SEPARATORS for token in tokens):
        return total, command
    while tokens and ASSIGNMENT.match(tokens[0]):
        tokens = tokens[1:]
    bounded = timed(tokens, cap)
    if bounded is None:
        return None
    timeout, inner = bounded
    if len(inner) == 3 and os.path.basename(inner[0]) in SHELLS and inner[1] == "-c":
        return timeout, inner[2]
    return timeout, shlex.join(inner)


def lesson(tool_input: dict[str, object], native: bool) -> tuple[int, str] | None:
    """The timeout a call sets and the command it teaches it for, or None when it sets none."""
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    own = own_timeout(command)
    own_ms, taught = own if own is not None else (None, command)
    timeout = valid_timeout(tool_input.get("timeout")) if native else own_ms
    timeout = timeout or own_ms
    return (timeout, taught) if timeout else None


def timeout_program() -> str | None:
    return next((name for name in TIMEOUT_PROGRAMS if shutil.which(name)), None)


def wrapped(command: str, timeout: int, program: str) -> str:
    seconds = -(-timeout // 1000)
    shell = "bash" if shutil.which("bash") else "sh"
    return f"{program} -k {KILL_AFTER_SECONDS} {seconds} {shell} -c {shlex.quote(command)}"


def valid_timeout(value: object, cap: int = MAX_TIMEOUT_MS) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return int(min(value, cap))


Output = dict[str, object]


def rewrite(updated: dict[str, object], *, allow: bool = False) -> Output:
    output: dict[str, object] = {"hookEventName": "PreToolUse", "updatedInput": updated}
    if allow:
        output["permissionDecision"] = "allow"
    return {"hookSpecificOutput": output}


NATIVE_REFUSAL = (
    "Blocked: estimate how long this command will take and set the Bash 'timeout' parameter (ms)"
    " to ~2x that estimate (max 600000), or use run_in_background for long jobs. Then retry."
)
READ_REFUSAL = (
    "Blocked: this background command polls (while read) and could wait forever."
    " Wrap the loop as `timeout <duration> bash -c '...'`, set to the longest wait you accept."
    " Then retry."
)
PGREP_REFUSAL = (
    "Blocked: this loop waits on pgrep, whose pattern can match the waiting shell itself, so it never"
    " ends. To wait for a command, run that command itself in the background: its exit is reported to"
    " you. For a process you did not start, use `timeout <duration> tail --pid=<pid> -f /dev/null`."
)
LOOP_REFUSAL = (
    "Blocked: this loop could wait forever. The Bash 'timeout' parameter does not stop it: at the"
    " timeout the harness moves the command to the background, where it runs with no limit. To wait for"
    " a command, run that command itself in the background: its exit is reported to you. For any other"
    " condition, run the loop as `timeout <duration> bash -c '...'`."
)
WAIT_REFUSAL = (
    "Blocked: this background command polls for a condition (until, while or pgrep)."
    " To wait for a command, run that command itself in the background: its exit is reported to you."
    " A command already in the background needs no second wait. For a process you did not start, use"
    " `timeout <duration> tail --pid=<pid> -f /dev/null`. For a server to come up, poll in the"
    " foreground with a short timeout."
)
WRAPPED_REFUSAL = (
    "Blocked: estimate how long this command will take and start it with `timeout <seconds>`"
    " set to ~2x that estimate (max 600), or run it in the background for long jobs. Then retry."
)
BACKGROUND_REFUSAL = (
    "Blocked: a background command may run for 2 hours at most. Start it with `timeout 2h`"
    " or a shorter `timeout <duration>`, and keep the sum of its timeouts within 2 hours. Then retry."
)
ESTIMATE_REFUSAL = (
    "Blocked: estimate how long this background command will take and start it with"
    " `timeout <duration>` set to ~2x that estimate, 2 hours at most. If ~2x the estimate fits in"
    " 10 minutes and nothing else needs doing meanwhile, run it in the foreground instead. Then retry."
)


def refuse(reason: str) -> Output:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def limit_background(tool_input: dict[str, object], command: str, harness: str) -> Output | None:
    own = own_timeout(command, UNCAPPED_MS)
    if own is not None:
        return refuse(BACKGROUND_REFUSAL) if own[0] > BACKGROUND_MAX_MS else None
    estimate = valid_timeout(tool_input.get("timeout"), UNCAPPED_MS) if harness in NATIVE_HARNESSES else None
    if estimate is None:
        return refuse(ESTIMATE_REFUSAL)
    if estimate > BACKGROUND_MAX_MS:
        return refuse(BACKGROUND_REFUSAL)
    program = timeout_program()
    if program is None:
        return None
    return rewrite(dict(tool_input, command=wrapped(command, estimate, program)))


def decide(call: dict[str, object], cache: Cache, harness: str = "claude") -> Output | None:
    """The JSON to print for *call*, or None to let it run as written."""
    tool_input = as_object(call.get("tool_input"))
    if tool_input is None:
        return None
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    background = tool_input.get("run_in_background") is True
    reason = poll_refusal(command, background, harness)
    if reason is not None:
        return refuse(reason)
    if background:
        return limit_background(tool_input, command, harness)
    native = harness in NATIVE_HARNESSES
    learned = lesson(tool_input, native)
    if learned is not None:
        timeout, taught = learned
        cache.record(plan(taught).teaches, timeout)
        if native and valid_timeout(tool_input.get("timeout")) is None:
            margin = valid_timeout(timeout + KILL_AFTER_SECONDS * 1000)
            return rewrite(dict(tool_input, timeout=margin))
        return None
    program = None if native else timeout_program()
    if not native and program is None:
        return None
    timeout = cache.lookup(plan(command))
    if timeout is None:
        return refuse(WRAPPED_REFUSAL if program else NATIVE_REFUSAL)
    if program is None:
        return rewrite(dict(tool_input, timeout=timeout))
    return rewrite(
        dict(tool_input, command=wrapped(command, timeout, program)),
        allow=(harness == "antigravity"),
    )


@dataclass
class Call:
    """One past shell call: when it was made, its id, its input and whether its harness takes a timeout."""

    made: float
    call_id: str
    tool_input: dict[str, object]
    native: bool


@dataclass
class Source:
    """One history file or database a seed reads, and the time it last changed."""

    changed: float
    calls: Callable[[float], Iterator[Call]]


def iso_time(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def json_lines(path: Path, marker: str) -> Iterator[dict[str, object]]:
    """Each JSON object on a line of *path* that holds *marker*, nothing when it cannot be read."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as lines:
            for line in lines:
                if marker not in line:
                    continue
                try:
                    entry = as_object(parse_json(line))
                except ValueError:
                    continue
                if entry is not None:
                    yield entry
    except OSError:
        return


def claude_calls(path: Path) -> Callable[[float], Iterator[Call]]:
    def calls(since: float) -> Iterator[Call]:
        for entry in json_lines(path, '"Bash"'):
            made = iso_time(entry.get("timestamp"))
            message = as_object(entry.get("message")) or {}
            for item in as_list(message.get("content")):
                use = as_object(item) or {}
                tool_input = as_object(use.get("input"))
                if made and made >= since and use.get("type") == "tool_use" and use.get("name") == "Bash" and tool_input:
                    yield Call(made, f"claude:{use.get('id')}", tool_input, native=True)

    return calls


def copilot_calls(path: Path) -> Callable[[float], Iterator[Call]]:
    def calls(since: float) -> Iterator[Call]:
        for entry in json_lines(path, '"toolRequests"'):
            made = iso_time(entry.get("timestamp"))
            data = as_object(entry.get("data")) or {}
            for item in as_list(data.get("toolRequests")):
                request = as_object(item) or {}
                arguments = as_object(request.get("arguments"))
                if made and made >= since and request.get("name") == "bash" and arguments:
                    yield Call(made, f"copilot:{request.get('toolCallId')}", arguments, native=False)

    return calls


def antigravity_calls(path: Path) -> Callable[[float], Iterator[Call]]:
    def calls(since: float) -> Iterator[Call]:
        for entry in json_lines(path, '"run_command"'):
            made = iso_time(entry.get("created_at"))
            if not made or made < since or entry.get("type") != "PLANNER_RESPONSE":
                continue
            for index, item in enumerate(as_list(entry.get("tool_calls"))):
                use = as_object(item) or {}
                line = (as_object(use.get("args")) or {}).get("CommandLine")
                if use.get("name") != "run_command" or not isinstance(line, str):
                    continue
                try:
                    command = parse_json(line)
                except ValueError:
                    command = line
                if isinstance(command, str):
                    call_id = f"antigravity:{path}:{entry.get('step_index')}:{index}"
                    yield Call(made, call_id, {"command": command}, native=False)

    return calls


def opencode_calls(path: Path) -> Callable[[float], Iterator[Call]]:
    def calls(since: float) -> Iterator[Call]:
        try:
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
                rows = db.execute(
                    "SELECT part.time_created, part.data FROM session CROSS JOIN part ON part.session_id = session.id"
                    " WHERE session.time_updated >= ? AND part.time_created >= ?",
                    (int(since * 1000), int(since * 1000)),
                )
                for created, data in rows:
                    made = created / 1000 if isinstance(created, (int, float)) else None
                    if made is None:
                        continue
                    if not isinstance(data, str) or '"bash"' not in data:
                        continue
                    part = as_object(parse_json(data)) or {}
                    if part.get("tool") != "bash":
                        continue
                    tool_input = as_object((as_object(part.get("state")) or {}).get("input"))
                    if tool_input:
                        yield Call(made, f"opencode:{part.get('callID')}", tool_input, native=True)
        except (sqlite3.Error, ValueError):
            return

    return calls


def home_dir(variable: str, *default: str) -> Path:
    override = os.environ.get(variable)
    return Path(override) if override else Path.home().joinpath(*default)


def history_sources(since: float) -> list[Source]:
    """Every history file of every harness the guard serves, changed since *since*, newest first."""
    readers: list[tuple[Callable[[Path], Callable[[float], Iterator[Call]]], Path, str]] = [
        (claude_calls, home_dir("CLAUDE_CONFIG_DIR", ".claude") / "projects", "**/*.jsonl"),
        (copilot_calls, home_dir("COPILOT_HOME", ".copilot") / "session-state", "*/events.jsonl"),
        (antigravity_calls, Path.home() / ".gemini" / "antigravity-cli" / "brain", "*/.system_generated/logs/transcript.jsonl"),
        (opencode_calls, home_dir("XDG_DATA_HOME", ".local", "share") / "opencode", "opencode.db"),
    ]
    sources: list[Source] = []
    for reader, root, pattern in readers:
        try:
            for path in root.glob(pattern):
                changed = path.stat().st_mtime
                if changed >= since:
                    sources.append(Source(changed, reader(path)))
        except OSError:
            continue
    return sorted(sources, key=lambda source: source.changed, reverse=True)


def taught(since: float, enough: int | None) -> dict[str, list[tuple[float, int]]]:
    """Each key the shell calls since *since* teach, with the time and timeout of each call.

    The newest history comes first. Reading stops once each key kind holds *enough* keys,
    when *enough* is set. A forked session copies the calls before its fork, so each call
    counts once, by its id.
    """
    calls: dict[str, list[tuple[float, int]]] = {}
    seen: set[str] = set()
    plans: dict[str, list[str]] = {}
    kinds: Counter[str] = Counter()
    for source in history_sources(since):
        for call in source.calls(since):
            if call.call_id in seen or call.tool_input.get("run_in_background") is True:
                continue
            seen.add(call.call_id)
            lesson_of = lesson(call.tool_input, call.native)
            if lesson_of is None:
                continue
            timeout, taught = lesson_of
            if taught not in plans:
                plans[taught] = plan(taught).teaches
            for name in plans[taught]:
                if name not in calls:
                    calls[name] = []
                    kinds[name.split("\0", 1)[0]] += 1
                calls[name].append((call.made, timeout))
        if enough is not None and min(kinds["shape"], kinds["sig"]) >= enough:
            break
    return calls


def seed(cache: Cache, now: float) -> int:
    """Teach *cache* the timeouts of the shell calls of the last ``SEED_DAYS`` days."""
    learned: Entries = {}
    for name, history in taught(now - SEED_DAYS * 86400, MAX_ENTRIES_PER_KIND).items():
        history.sort()
        learned[name] = Entry([timeout for _, timeout in history[-RECENT:]], history[-1][0])
    cache.sweep()
    return cache.merge(newest(learned))


@lru_cache(maxsize=1)
def baseline() -> dict[str, int]:
    """The timeout the hook ships for each common signature, empty when its file cannot be read."""
    try:
        data = as_object(parse_json(BASELINE_PATH.read_text(encoding="utf-8"))) or {}
    except (OSError, ValueError):
        return {}
    shipped = as_object(data.get("signatures")) or {}
    return {
        name: value
        for name, value in shipped.items()
        if isinstance(value, int) and not isinstance(value, bool) and valid_timeout(value) == value
    }


def build_baseline(now: float, excluded: set[str]) -> dict[str, int]:
    """The signatures this machine's history runs often, each with the 90th percentile of its timeouts.

    A signature passes when its program is on ``PATH`` and runs a fixed kind of work, which a
    shell, an interpreter or a wrapper does not. The fixed table must not bound it, it must have
    run at least ``BASELINE_MIN_CALLS`` times, and no word after its program holds a digit, as a
    port, a container or a device does. No word holds a name *excluded* lists.
    """
    shipped: dict[str, int] = {}
    for name, history in taught(now - BASELINE_DAYS * 86400, None).items():
        kind, sig = name.split("\0", 1)
        words = sig.split(" ")
        if kind != "sig" or len(history) < BASELINE_MIN_CALLS or not all(word.isprintable() and word for word in words):
            continue
        if words[0] in UNSHIPPED_PROGRAMS or not shutil.which(words[0]) or well_known_ms(words) is not None:
            continue
        if any(char.isdigit() for word in words[1:] for char in word):
            continue
        if any(name in word.lower() for word in words for name in excluded):
            continue
        timeouts = sorted(timeout for _, timeout in history)
        shipped[sig] = timeouts[min(len(timeouts) - 1, (len(timeouts) * 9) // 10)]
    return dict(sorted(shipped.items()))


def write_baseline(argv: list[str]) -> int:
    out = Path(argv[argv.index("--baseline") + 1]) if argv.index("--baseline") + 1 < len(argv) else None
    if out is None:
        print("usage: require_timeout.py --baseline OUT [--exclude NAMES_FILE]", file=sys.stderr)
        return 2
    excluded: set[str] = set()
    if "--exclude" in argv and argv.index("--exclude") + 1 < len(argv):
        names = Path(argv[argv.index("--exclude") + 1]).read_text(encoding="utf-8")
        excluded = {line.strip().lower() for line in names.splitlines() if line.strip()}
    shipped = build_baseline(time.time(), excluded)
    _ = out.write_text(json.dumps({"signatures": shipped}, indent=1) + "\n", encoding="utf-8")
    print(f"require-timeout: wrote {len(shipped)} signatures to {out}", file=sys.stderr)
    return 0


def main(argv: list[str]) -> int:
    if "--baseline" in argv:
        return write_baseline(argv)
    if "--seed" in argv:
        added = seed(Cache(cache_path()), time.time())
        print(f"require-timeout: seeded {added} keys from the shell history of every harness", file=sys.stderr)
        return 0
    harness = named_harness(argv)
    try:
        call = as_object(parse_json(sys.stdin.read()))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return 0
    if call is None:
        return 0
    output = decide(call, Cache(cache_path()), harness)
    if output is not None:
        print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
