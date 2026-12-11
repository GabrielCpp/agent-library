"""Which additions the asked check finds a page sentence for, and which it refuses.

Each case runs `asked.py` the way the commit check does: a code checkout and an artifacts checkout in
`tmp_path`, an `ostler` and a fake `claude` on PATH, and the commit command in the environment.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
from pathlib import Path

guard = importlib.import_module("test_design_guard")

SENTENCE = "Each step keeps its `depth`, the levels a check reads."
PAGE = guard.DESIGN.format(rules=guard.CHECK) + "\n## Steps\n\nEach step keeps its `depth`,\nthe levels a check reads.\n"
FAKE = """#!/bin/sh
here=$(dirname "$0")
printf '%s\\n' "$@" > "$here/args"
cat > "$here/prompt.txt"
echo x >> "$here/calls"
[ -f "$here/fail" ] && exit 1
cat "$here/answer.json"
"""
FIELD = "class Step:\n    depth: int\n"

world = guard.world


def prepare(world: dict[str, Path]) -> None:
    guard.design(world).write_text(PAGE, encoding="utf-8")
    guard.commit_all(world["product"].parents[1])
    claude = world["bin"] / "claude"
    claude.write_text(FAKE, encoding="utf-8")
    claude.chmod(0o755)
    answer(world)


def answer(world: dict[str, Path], *answers: tuple[str, str, str]) -> None:
    rows = [{"addition": a, "page": p, "quote": q} for a, p, q in answers]
    payload = {"is_error": False, "structured_output": {"answers": rows}}
    (world["bin"] / "answer.json").write_text(json.dumps(payload), encoding="utf-8")


def calls(world: dict[str, Path]) -> int:
    path = world["bin"] / "calls"
    return len(path.read_text(encoding="utf-8").split()) if path.is_file() else 0


def write(world: dict[str, Path], rel: str, text: str) -> None:
    path = world["code"] / "src" / "coder" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run(world: dict[str, Path], message: str = 'git commit -m "feat: x"', cwd: Path | None = None) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env["PATH"] = f"{world['bin']}{os.pathsep}{env['PATH']}"
    env["XDG_CACHE_HOME"] = str(world["bin"].parent / "cache")
    env["AGENT_COMMIT_COMMAND"] = message
    env["AGENT_COMMIT_CWD"] = str(cwd or world["code"])
    guard.git(world["code"], "add", "-A")
    command = [part.replace("design_guard.py", "asked.py") for part in guard.COMMAND]
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=world["code"], check=False)
    return done.returncode, done.stdout


def added(world: dict[str, Path], text: str = FIELD) -> None:
    prepare(world)
    write(world, "steps.py", text)


def test_a_field_with_its_exact_quote_passes(world: dict[str, Path]) -> None:
    added(world)
    answer(world, ("Step.depth", "coder.md", SENTENCE))
    code, out = run(world)
    assert code == 0
    assert f'Asked: Step.depth by coder.md: "{SENTENCE}"' in out


def test_a_made_up_quote_is_refused(world: dict[str, Path]) -> None:
    added(world)
    answer(world, ("Step.depth", "coder.md", "A step keeps its depth."))
    code, out = run(world)
    assert code == 1
    assert "`Step.depth`" in out and "delete it" in out and "Unasked: NAME, REASON" in out


def test_a_real_quote_under_the_wrong_page_is_refused(world: dict[str, Path]) -> None:
    added(world)
    answer(world, ("Step.depth", "other.md", SENTENCE))
    assert run(world)[0] == 1


def test_an_empty_quote_is_refused(world: dict[str, Path]) -> None:
    added(world)
    answer(world, ("Step.depth", "", ""))
    assert run(world)[0] == 1


def test_a_quote_of_fewer_than_three_words_is_refused(world: dict[str, Path]) -> None:
    added(world)
    answer(world, ("Step.depth", "coder.md", "Each step"))
    assert run(world)[0] == 1


def test_a_quote_with_other_whitespace_and_line_breaks_passes(world: dict[str, Path]) -> None:
    added(world)
    answer(world, ("Step.depth", "coder.md", "Each step  keeps its `depth`,\n the levels\na check reads."))
    assert run(world)[0] == 0


def test_a_heredoc_message_declares_an_addition_with_no_call(world: dict[str, Path]) -> None:
    added(world)
    message = "git commit -m \"$(cat <<'EOF'\nfeat: x\n\nUnasked: Step.depth, operator asked in chat\nEOF\n)\""
    code, out = run(world, message)
    assert code == 0 and "Unasked: Step.depth, operator asked in chat" in out
    assert calls(world) == 0


def test_message_flags_and_files_declare_an_addition(world: dict[str, Path]) -> None:
    added(world)
    assert run(world, 'git commit -m "feat: x" -m "Unasked: depth, why"')[0] == 0
    (world["code"] / "msg.txt").write_text("feat: x\n\nUnasked: Step.depth, why\n", encoding="utf-8")
    assert run(world, "git commit -F msg.txt")[0] == 0
    assert calls(world) == 0


def test_a_declaration_with_no_reason_is_refused(world: dict[str, Path]) -> None:
    added(world)
    assert run(world, 'git commit -m "feat: x" -m "Unasked: depth"')[0] == 1


def test_an_unreachable_model_is_refused(world: dict[str, Path]) -> None:
    added(world)
    (world["bin"] / "fail").write_text("", encoding="utf-8")
    code, out = run(world)
    assert code == 1 and "could not answer" in out and "Unasked:" in out


def test_two_runs_of_a_pass_give_one_call_and_one_output(world: dict[str, Path]) -> None:
    added(world)
    answer(world, ("Step.depth", "coder.md", SENTENCE))
    first = run(world)
    assert first[0] == 0 and run(world) == first
    assert calls(world) == 1


def test_two_runs_of_a_refusal_give_one_call_and_one_output(world: dict[str, Path]) -> None:
    added(world)
    first = run(world)
    assert first[0] == 1 and run(world) == first
    assert calls(world) == 1


def test_a_body_only_edit_makes_no_call(world: dict[str, Path]) -> None:
    prepare(world)
    write(world, "checks.py", "def check(story):\n    return story + story\n")
    assert run(world) == (0, "")
    assert calls(world) == 0


def test_a_new_function_makes_no_call_and_a_new_parameter_is_listed(world: dict[str, Path]) -> None:
    prepare(world)
    write(world, "checks.py", "def check(story):\n    return story\n\ndef score(story, weight):\n    return weight\n")
    assert run(world) == (0, "")
    assert calls(world) == 0
    write(world, "checks.py", "def check(story, depth):\n    return story\n")
    code, out = run(world)
    assert code == 1 and "`check.depth`" in out


def test_an_injected_field_makes_no_call(world: dict[str, Path]) -> None:
    prepare(world)
    write(world, "steps.py", 'class Step:\n    injects = ("turn_minutes",)\n    turn_minutes: int = 0\n')
    assert run(world) == (0, "")
    assert calls(world) == 0


def test_private_test_and_unmapped_code_make_no_call(world: dict[str, Path]) -> None:
    prepare(world)
    write(world, "checks.py", "def check(story):\n    return story\n\ndef _quiet(story):\n    return story\n")
    guard.commit_all(world["code"])
    write(world, "checks.py", "def check(story):\n    return story\n\ndef _quiet(story, depth):\n    return story\n")
    write(world, "tests/test_steps.py", FIELD)
    (world["code"] / "scripts").mkdir()
    (world["code"] / "scripts" / "extra.py").write_text(FIELD, encoding="utf-8")
    assert run(world) == (0, "")
    assert calls(world) == 0


def test_the_call_carries_the_model_the_schema_and_the_pages(world: dict[str, Path]) -> None:
    added(world)
    run(world)
    args = (world["bin"] / "args").read_text(encoding="utf-8")
    for part in ("--model", "claude-haiku-5-5", "--json-schema", "disableAllHooks"):
        assert part in args
    prompt = (world["bin"] / "prompt.txt").read_text(encoding="utf-8")
    assert "Step.depth" in prompt and "PAGE coder.md" in prompt and "the levels a check reads." in prompt


def test_a_class_moved_to_another_file_makes_no_call(world: dict[str, Path]) -> None:
    prepare(world)
    write(world, "steps.py", FIELD)
    guard.commit_all(world["code"])
    write(world, "steps.py", "")
    write(world, "moved.py", FIELD)
    assert run(world) == (0, "")
    assert calls(world) == 0
