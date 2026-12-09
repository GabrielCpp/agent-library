"""Which stops the design guard sends back, and which it lets through.

Each case runs the script as the harness does: a code checkout and an artifacts checkout in
`tmp_path`, and an `ostler` on PATH that prints the product's manual path.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1]
COMMAND = shlex.split(
    (HOOK / "hook.yml").read_text(encoding="utf-8").split("command:", 1)[1].splitlines()[0].replace("{dir}", str(HOOK))
)

MANUAL = """# Steps

- **R1.** Every command takes the story id.
- **R2.** `coder check` judges the step.
"""

DESIGN = """date: 2026-12-09
status: {status}
manuals: steps
code: acme:src/coder

The coder walks four steps.

## Concepts

| Concept | Part | Owns | Never knows | Rules | Code |
|---|---|---|---|---|---|
| Step | Loop | one brief | the run | R1 | `steps.py: Step` |
| Check | Loop | findings | the brief | {check_rules} | `checks.py: Check, Finding` |
"""


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def commit_all(cwd: Path) -> None:
    git(cwd, "add", "-A")
    git(cwd, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "base")


@pytest.fixture
def world(tmp_path: Path) -> dict[str, Path]:
    code = tmp_path / "acme"
    (code / "src" / "coder").mkdir(parents=True)
    (code / "src" / "coder" / "steps.py").write_text("class Step:\n    pass\n", encoding="utf-8")
    git(code, "init", "-q")
    commit_all(code)
    artifacts = tmp_path / "artifacts"
    product = artifacts / "products" / "acme"
    (product / "manuals").mkdir(parents=True)
    (product / "system-design").mkdir()
    (product / "manuals" / "steps.md").write_text(MANUAL, encoding="utf-8")
    (product / "system-design" / "coder.md").write_text(
        DESIGN.format(status="current", check_rules="R2"), encoding="utf-8"
    )
    git(artifacts, "init", "-q")
    commit_all(artifacts)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "ostler"
    fake.write_text(f"#!/bin/sh\necho {product / 'manuals' / 'probe.md'}\n", encoding="utf-8")
    fake.chmod(0o755)
    return {"code": code, "product": product, "bin": bin_dir}


def stop(world: dict[str, Path], active: bool = False) -> str | None:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env["PATH"] = f"{world['bin']}{os.pathsep}{env['PATH']}"
    payload = {"cwd": str(world["code"]), "stop_hook_active": active}
    done = subprocess.run(
        COMMAND,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        cwd=world["code"],
        check=True,
    )
    return json.loads(done.stdout)["reason"] if done.stdout.strip() else None


def test_a_clean_worktree_stops(world: dict[str, Path]) -> None:
    assert stop(world) is None


def test_a_file_the_design_lists_stops(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "checks.py").write_text("class Check:\n    pass\n", encoding="utf-8")
    assert stop(world) is None


def test_a_new_file_no_concept_lists_is_sent_back(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "advisor.py").write_text("def advise():\n    pass\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "`src/coder/advisor.py` is a new file" in reason


def test_a_class_no_concept_names_is_sent_back(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "steps.py").write_text(
        "class Step:\n    pass\n\nclass Lap:\n    pass\n\nclass _Inner:\n    pass\n", encoding="utf-8"
    )
    reason = stop(world)
    assert reason is not None and "the type `Lap`" in reason and "_Inner" not in reason


def test_a_new_function_and_a_test_file_stay_free(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "steps.py").write_text(
        "class Step:\n    pass\n\ndef walk():\n    pass\n", encoding="utf-8"
    )
    (world["code"] / "src" / "coder" / "tests").mkdir()
    (world["code"] / "src" / "coder" / "tests" / "test_steps.py").write_text("class Fake:\n    pass\n", encoding="utf-8")
    assert stop(world) is None


def test_code_outside_the_root_stays_free(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "other.py").write_text("class Other:\n    pass\n", encoding="utf-8")
    assert stop(world) is None


def test_a_proposed_design_governs_no_code(world: dict[str, Path]) -> None:
    (world["product"] / "system-design" / "coder.md").write_text(
        DESIGN.format(status="proposed", check_rules="R2"), encoding="utf-8"
    )
    (world["code"] / "src" / "coder" / "advisor.py").write_text("class Advisor:\n    pass\n", encoding="utf-8")
    assert stop(world) is None


def test_a_rule_no_concept_builds_is_sent_back(world: dict[str, Path]) -> None:
    (world["product"] / "system-design" / "coder.md").write_text(
        DESIGN.format(status="current", check_rules="R1"), encoding="utf-8"
    )
    reason = stop(world)
    assert reason is not None and "`steps R2` is built by no concept" in reason


def test_a_cite_the_manual_lacks_is_sent_back(world: dict[str, Path]) -> None:
    (world["product"] / "system-design" / "coder.md").write_text(
        DESIGN.format(status="current", check_rules="R2, R9"), encoding="utf-8"
    )
    reason = stop(world)
    assert reason is not None and "`steps R9`, a rule the manual lacks" in reason


def test_a_new_concept_in_a_current_design_is_named_to_the_operator(world: dict[str, Path]) -> None:
    path = world["product"] / "system-design" / "coder.md"
    path.write_text(
        path.read_text(encoding="utf-8") + "| Advisor | Loop | advice | the check | R2 | `advisor.py: Advisor` |\n",
        encoding="utf-8",
    )
    reason = stop(world)
    assert reason is not None and "gains the concepts `Advisor`" in reason and "`New concepts`" in reason


def test_a_stop_already_sent_back_passes(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "advisor.py").write_text("class Advisor:\n    pass\n", encoding="utf-8")
    assert stop(world, active=True) is None


def test_no_product_lets_the_stop_through(world: dict[str, Path]) -> None:
    (world["bin"] / "ostler").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (world["code"] / "src" / "coder" / "advisor.py").write_text("class Advisor:\n    pass\n", encoding="utf-8")
    assert stop(world) is None


@pytest.mark.parametrize(
    ("name", "before", "after", "gained"),
    [
        ("steps.go", "package coder\n\ntype Step struct{}\n", "package coder\n\ntype Step struct{}\ntype (\n\tLap struct{}\n\tinner int\n)\n", "Lap"),
        ("steps.ts", "export class Step {}\n", "export class Step {}\nexport default interface Lap {}\nclass Inner {}\n", "Lap"),
        ("steps.tsx", "export class Step {}\n", "export class Step {}\nexport type Lap = { a: number }\nconst Inner = () => <div/>\n", "Lap"),
        ("steps.rs", "pub struct Step;\n", "pub struct Step;\nstruct Inner;\npub mod laps {\n    pub(crate) enum Lap {}\n}\n#[cfg(test)]\nmod tests {\n    pub struct Nested;\n}\n", "Lap"),
    ],
)
def test_a_public_type_in_each_language_is_sent_back(
    world: dict[str, Path], name: str, before: str, after: str, gained: str
) -> None:
    path = world["code"] / "src" / "coder" / name
    path.write_text(before, encoding="utf-8")
    commit_all(world["code"])
    design = world["product"] / "system-design" / "coder.md"
    design.write_text(design.read_text(encoding="utf-8").replace("`steps.py: Step`", f"`{name}: Step`"), encoding="utf-8")
    commit_all(world["product"].parents[1])
    path.write_text(after, encoding="utf-8")
    reason = stop(world)
    assert reason is not None and f"the type `{gained}`" in reason
    assert all(other not in reason for other in ("inner", "Inner", "Nested"))
