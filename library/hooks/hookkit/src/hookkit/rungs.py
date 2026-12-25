"""What has to work before a goal is possible, read from a repo's `rungs.toml` and checked by running it.

The operator owns the file. Each `[[rung]]` names one thing that must hold, lowest first:

- ``holds``: the thing, in plain words.
- ``check``: the shell command that exits 0 when it holds. Its output should show one failing case.
- ``before``: words that mark a shell command as pointless until the rung holds.
- ``code``: paths the result depends on. The whole tree when missing.
- ``seconds``: how long the check may run, 120 when missing.

A top-level ``owned`` list names the files that decide the checks. A result is kept until the
content of ``code`` changes, so a check runs once per version of the code.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from hookkit.state import state_dir
from hookkit.values import as_list, as_object, parse_json

NAME = "rungs.toml"
SHOWN_CHARS = 1800
FRESH_EYES_EVERY = 4

TRACE = (
    "Do this, in order. Take the one failing case above. Follow a single thing in it, step by step, "
    "to the first moment that is wrong: its state, the order it was given, what then happened. "
    "The simulator, harness or check input is as likely to be at fault as the code. Say the cause in one "
    "sentence, fix only that, and run the check again. Tuning a value, adding a measurement, a flag "
    "or a printout to the product, and opening another bet all leave this unfixed."
)
FRESH_EYES = (
    "This has now failed on {count} versions of the code, so the explanation behind those changes is "
    "wrong. Change nothing yet. Start a fresh agent. Give it only the sentence that must hold, the "
    "check command and the output above. Leave out your explanation and what you tried. Ask it to follow "
    "one failing case to the first wrong moment, naming the state and the line of code. Then work from "
    "its finding, not from yours."
)


@dataclass(frozen=True)
class Rung:
    holds: str
    check: str
    before: tuple[str, ...] = ()
    code: tuple[str, ...] = ()
    seconds: int = 120


@dataclass(frozen=True)
class Ladder:
    root: Path
    rungs: tuple[Rung, ...]
    owned: tuple[Path, ...] = field(default=())


@dataclass(frozen=True)
class Failure:
    rung: Rung
    output: str
    count: int

    def message(self) -> str:
        step = FRESH_EYES.format(count=self.count) if self.count % FRESH_EYES_EVERY == 0 else TRACE
        return (
            f'This must hold first and does not: "{self.rung.holds}". Checked just now with '
            f"`{self.rung.check}`:\n\n{self.output}\n\n{step}"
        )


def _words(value: object) -> tuple[str, ...]:
    return tuple(item for item in as_list(value) if isinstance(item, str) and item)


def find(start: object) -> Ladder | None:
    """The ladder of the repo that holds *start*, None when it has none."""
    if not isinstance(start, str) or not start:
        return None
    here = Path(start).resolve()
    for folder in (here, *here.parents):
        path = folder / NAME
        if path.is_file():
            return _read(path)
        if (folder / ".git").exists():
            return None
    return None


def _read(path: Path) -> Ladder | None:
    try:
        given = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rungs = []
    for item in as_list(given.get("rung")):
        row = as_object(item) or {}
        holds, check, seconds = row.get("holds"), row.get("check"), row.get("seconds")
        if isinstance(holds, str) and isinstance(check, str) and holds and check:
            limit = seconds if isinstance(seconds, int) and seconds > 0 else 120
            rungs.append(Rung(holds, check, _words(row.get("before")), _words(row.get("code")), limit))
    owned = (path, *(path.parent / name for name in _words(given.get("owned"))))
    return Ladder(path.parent, tuple(rungs), owned)


def _version(root: Path, rung: Rung) -> str:
    def git(*args: str, index: str) -> str:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, check=True, timeout=30,
            env={**os.environ, "GIT_INDEX_FILE": index},
        ).stdout

    with tempfile.TemporaryDirectory() as temp:
        index = str(Path(temp) / "index")
        real = Path(git("rev-parse", "--absolute-git-dir", index=index).strip()) / "index"
        if real.is_file():
            shutil.copy(real, index)
        git("add", "-A", index=index)
        listed = git("ls-files", "-s", "--", *rung.code, index=index)
    return hashlib.sha256(f"{rung.check}\0{listed}".encode()).hexdigest()


def _run(root: Path, rung: Rung) -> tuple[bool, str]:
    started = subprocess.Popen(
        ["bash", "-c", rung.check], cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True,
    )
    try:
        output, _ = started.communicate(timeout=rung.seconds)
    except subprocess.TimeoutExpired:
        os.killpg(started.pid, signal.SIGKILL)
        output, _ = started.communicate()
        return False, f"{output.strip()[-SHOWN_CHARS:]}\nThe check did not finish in {rung.seconds} s."
    return started.returncode == 0, output.strip()[-SHOWN_CHARS:] or f"exit code {started.returncode}, no output"


def failing(ladder: Ladder, rungs: tuple[Rung, ...] | None = None) -> Failure | None:
    """The lowest of *rungs* that does not hold on the code as it stands."""
    for rung in ladder.rungs if rungs is None else rungs:
        key = hashlib.sha256(f"{ladder.root}\0{rung.holds}".encode()).hexdigest()[:24]
        path = state_dir("RUNGS_STATE_DIR", "rungs") / f"{key}.json"
        try:
            state = as_object(parse_json(path.read_text(encoding="utf-8"))) or {}
        except (OSError, ValueError):
            state = {}
        version = _version(ladder.root, rung)
        failed = list(_words(state.get("failed")))
        if state.get("version") != version:
            held, output = _run(ladder.root, rung)
            failed = [] if held else [*(old for old in failed if old != version), version]
            state = {"version": version, "held": held, "output": output, "failed": failed}
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(state), encoding="utf-8")
        if state.get("held") is not True:
            return Failure(rung, str(state.get("output", "")), max(1, len(failed)))
    return None


def up_to(ladder: Ladder, command: str) -> tuple[Rung, ...]:
    """The rungs that must hold before *command*: the highest one that names it, and all below."""
    last = max((i for i, rung in enumerate(ladder.rungs) if any(word in command for word in rung.before)), default=-1)
    return ladder.rungs[: last + 1]
