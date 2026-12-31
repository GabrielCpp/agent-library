"""The design check and the additions check on a system written in Go, Rust or TypeScript.

Each test names the defect it catches: a language whose files the check skips, so a contract item
passes unbuilt or a new parameter passes unasked.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

guard = importlib.import_module("test_design_guard")
asked = importlib.import_module("test_asked")

world = guard.world

LANGUAGES = [
    ("checks.go", "Judge(work string, lap int)", "package coder\n\nfunc Judge(work string{more}) int {{ return 0 }}\n", ", lap int"),
    ("checks.kt", "judge(work: String, lap: Int)", "package coder\n\nfun judge(work: String{more}): Int = 0\n", ", lap: Int"),
    ("checks.rs", "judge(work: &str, lap: u32)", "pub fn judge(work: &str{more}) -> u32 {{ 0 }}\n", ", lap: u32"),
    ("checks.ts", "judge(work: string, lap?: number)", "export function judge(work: string{more}): number {{ return 0; }}\n", ", lap?: number"),
]
ITEM = "### `{heading}`\n\nJudges.\n\nFor the operator.\n\n- `work`: the work.\n- `lap`: the lap.\n"


def _state(world: dict[str, Path], heading: str) -> None:
    guard.design(world).write_text(guard.DESIGN.format(rules=ITEM.format(heading=heading)), encoding="utf-8")
    (world["systems"] / "coder" / "manuals" / "steps.md").write_text("# Steps\n", encoding="utf-8")
    guard.commit_all(world["product"].parents[1])


@pytest.mark.parametrize(("name", "heading", "source", "more"), LANGUAGES)
def test_a_contract_item_is_held_to_code_in_the_language(world: dict[str, Path], name: str, heading: str, source: str, more: str) -> None:
    guard.empty_code(world)
    _state(world, heading)
    file = world["code"] / "src" / "coder" / name
    file.write_text(source.format(more=""), encoding="utf-8")
    reason = guard.refusal(world)
    assert reason is not None and "`lap`" in reason, reason
    file.write_text(source.format(more=more), encoding="utf-8")
    assert guard.refusal(world) is None


@pytest.mark.parametrize(("name", "heading", "source", "more"), LANGUAGES)
def test_a_new_parameter_is_listed_in_the_language(world: dict[str, Path], name: str, heading: str, source: str, more: str) -> None:
    asked.prepare(world)
    asked.write(world, name, source.format(more=""))
    guard.commit_all(world["code"])
    asked.write(world, name, source.format(more=more))
    code, out = asked.run(world)
    assert code == 1 and f"`{heading.split('(')[0]}.lap`" in out, out
