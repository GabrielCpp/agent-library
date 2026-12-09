"""What the design tree parser extracts, and which trees it refuses."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "design_tree.py"

NODE = """date: 2026-12-09
status: current

{statement}

## Concepts

| Concept | Owns | Never knows | Rules |
|---|---|---|---|
{rows}

## Why

Prose the vocabulary skips: Budget, Advisor.
"""


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True, check=False)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "system-design"
    (root / "ostler").mkdir(parents=True)
    (root / "index.md").write_text(NODE.format(statement="The product.", rows="| Story | one piece of work | code | |"), encoding="utf-8")
    (root / "ostler.md").write_text(NODE.format(statement="Plays books.", rows="| Book Element | one behaviour | play | |"), encoding="utf-8")
    (root / "ostler" / "playing.md").write_text(NODE.format(statement="Drives a surface.", rows="| Play | one run of an element | surface | |"), encoding="utf-8")
    return root


def test_a_well_formed_tree_checks_clean(tree: Path) -> None:
    done = run("check", str(tree))
    assert (done.returncode, done.stdout.strip()) == (0, "ok: 3 nodes")


def test_dump_extracts_every_node_and_concept(tree: Path) -> None:
    nodes = json.loads(run("dump", str(tree)).stdout)
    assert sorted(nodes) == ["index", "ostler", "ostler/playing"]
    assert nodes["ostler/playing"]["concepts"][0] == {
        "name": "Play",
        "owns": "one run of an element",
        "never_knows": "surface",
        "rules": [],
    }
    assert nodes["ostler"]["statement"] == "Plays books."


def test_a_node_speaks_its_parents_and_childrens_words_and_no_prose(tree: Path) -> None:
    (tree / "farrier.md").write_text(NODE.format(statement="Installs.", rows="| Pack | skills | play | |"), encoding="utf-8")
    assert run("words", str(tree), "ostler/playing").stdout.split() == ["book", "element", "play", "story"]
    assert run("words", str(tree), "ostler").stdout.split() == ["book", "element", "play", "story"]
    assert run("words", str(tree), "farrier").stdout.split() == ["pack", "story"]


@pytest.mark.parametrize(
    ("row", "finding"),
    [
        ("| play | one run | surface | |", "a concept is one to three words"),
        ("| Play Run Lap Loop | one run | surface | |", "a concept is one to three words"),
        ("| Play | runs and films | surface | |", "`Play` owns one thing, written without `and`"),
        ("| Play | one run | surface |", "a concepts row has 4 cells"),
        ("| Story | one run | surface | |", "`Story` is already a concept of `index`"),
    ],
)
def test_a_malformed_row_is_refused(tree: Path, row: str, finding: str) -> None:
    (tree / "ostler" / "playing.md").write_text(NODE.format(statement="Drives.", rows=row), encoding="utf-8")
    done = run("check", str(tree))
    assert done.returncode == 1 and finding in done.stdout


def test_a_header_line_outside_the_keys_is_refused(tree: Path) -> None:
    (tree / "ostler.md").write_text("date: x\nstatus: live\ncode: a:b\n\nPlays.\n", encoding="utf-8")
    out = run("check", str(tree)).stdout
    assert "a header line is one of date, status, manuals: `code: a:b`" in out
    assert "`status:` is current or proposed, not `live`" in out


def test_an_acronym_after_the_first_word_is_a_concept(tree: Path) -> None:
    (tree / "ostler" / "playing.md").write_text(NODE.format(statement="Drives.", rows="| Play CLI | one run | surface | |"), encoding="utf-8")
    assert run("check", str(tree)).returncode == 0
    assert "cli" in run("words", str(tree), "ostler/playing").stdout.split()
