"""Which commits of design pages the page guard refuses, and which it lets through.

Each case runs the script as the commit check does, from the root of an artifacts checkout whose
tree holds one sound system.
"""

from __future__ import annotations

import importlib
import os
import subprocess
from pathlib import Path

import pytest

guard = importlib.import_module("test_design_guard")

world = guard.world
SCRIPT = [part.replace("design_guard.py", "page_guard.py") for part in guard.COMMAND]
PAGE = "services/acme/systems/coder.md"
SOUND = guard.DESIGN.format(rules=guard.CHECK)
MALFORMED = SOUND.replace("- **Finding**:", "- Finding:")
REFUSED = "a `Lexicon` line is `- **Name**: what it means`"


@pytest.fixture
def artifacts(world: dict[str, Path]) -> Path:
    return world["product"].parents[1]


def check(artifacts: Path, *pathspecs: str) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    done = subprocess.run([*SCRIPT, *pathspecs], capture_output=True, text=True, env=env, cwd=artifacts, check=False)
    return done.returncode, done.stdout + done.stderr


def stage(artifacts: Path, text: str) -> None:
    (artifacts / PAGE).write_text(text, encoding="utf-8")
    guard.git(artifacts, "add", PAGE)


def test_a_sound_page_passes(artifacts: Path) -> None:
    stage(artifacts, SOUND.replace("one brief", "one short brief"))
    assert check(artifacts) == (0, "")


def test_a_malformed_page_is_refused_every_time(artifacts: Path) -> None:
    stage(artifacts, MALFORMED)
    first = check(artifacts)
    assert first[0] == 1 and REFUSED in first[1] and "`services/acme/systems`" in first[1]
    assert check(artifacts) == first


def test_a_link_the_commit_breaks_in_another_page_is_refused(artifacts: Path) -> None:
    stage(artifacts, guard.DESIGN.format(rules="Nothing yet."))
    code, said = check(artifacts)
    assert code == 1 and "`../../coder.md#check` reaches no `Contract` item" in said


def test_a_page_another_session_left_unstaged_does_not_refuse(artifacts: Path) -> None:
    (artifacts / PAGE).write_text(MALFORMED, encoding="utf-8")
    (artifacts / "services/acme/systems/runner.md").write_text("no heading\n", encoding="utf-8")
    manual = "services/acme/systems/coder/manuals/steps.md"
    (artifacts / manual).write_text(guard.MANUAL.replace("Check a step", "Check one step"), encoding="utf-8")
    guard.git(artifacts, "add", manual)
    assert check(artifacts) == (0, "")


def test_a_staged_page_the_commit_does_not_name_does_not_refuse(artifacts: Path) -> None:
    stage(artifacts, MALFORMED)
    assert check(artifacts, "products") == (0, "")
    assert check(artifacts, PAGE)[0] == 1


def test_a_defect_the_tree_already_held_passes_and_a_second_one_is_refused(artifacts: Path) -> None:
    stage(artifacts, MALFORMED)
    guard.commit_all(artifacts)
    stage(artifacts, MALFORMED.replace("The coder walks", "\nThe coder walks"))
    assert check(artifacts) == (0, "")
    stage(artifacts, MALFORMED.replace("- **Check**:", "- Check:"))
    assert check(artifacts)[0] == 1


def test_a_page_deleted_under_a_link_is_refused(artifacts: Path) -> None:
    stage(artifacts, SOUND.replace("through steps.", "through [laps](coder/lap.md)."))
    lap = artifacts / "services/acme/systems/coder/lap.md"
    lap.write_text("# Lap\n\nOne pass over the steps.\n\n## Never knows\n\nThe run.\n", encoding="utf-8")
    guard.commit_all(artifacts)
    guard.git(artifacts, "rm", "-q", str(lap))
    code, said = check(artifacts)
    assert code == 1 and "it links `coder/lap.md`, a page the tree lacks" in said
