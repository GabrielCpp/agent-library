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

## U1. Check a step

1. Run `coder check ACME-1`. ([check](../../coder.md#check))
"""

CHECK = "### `check(story)`\n\nJudges the step of a story.\n\nFor the operator.\n\n- `story`: the story id.\n"

DESIGN = """# Coder

The coder walks one story through steps.

## Never knows

The run.

## Lexicon

- **Step**: one brief.
- **Check**: the findings of one step.
- **Finding**: one thing a check refuses.

## Contract

{rules}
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
    (code / "src" / "coder" / "checks.py").write_text("def check(story):\n    return story\n", encoding="utf-8")
    (code / ".agent-checks.toml").write_text('[design-guard]\n"src/coder" = "coder"\n', encoding="utf-8")
    git(code, "init", "-q")
    commit_all(code)
    artifacts = tmp_path / "artifacts"
    product = artifacts / "products" / "acme"
    (product / "manuals").mkdir(parents=True)
    systems = artifacts / "services" / "acme" / "systems"
    (systems / "coder" / "manuals").mkdir(parents=True)
    (systems / "coder" / "manuals" / "steps.md").write_text(MANUAL, encoding="utf-8")
    (systems / "coder.md").write_text(
        DESIGN.format(rules=CHECK), encoding="utf-8"
    )
    git(artifacts, "init", "-q")
    commit_all(artifacts)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "ostler"
    fake.write_text(f'#!/bin/sh\nif [ "$4" = systems ]; then echo {systems}; else echo {product / "manuals" / "probe.md"}; fi\n', encoding="utf-8")
    fake.chmod(0o755)
    return {"code": code, "product": product, "systems": systems, "bin": bin_dir}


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


def design(world: dict[str, Path]) -> Path:
    return world["systems"] / "coder.md"


def test_a_clean_worktree_stops(world: dict[str, Path]) -> None:
    assert stop(world) is None


def test_a_file_and_types_in_the_designs_words_stop(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "step_checks.py").write_text(
        "class StepCheck:\n    pass\n\nclass Findings:\n    pass\n", encoding="utf-8"
    )
    (world["code"] / "src" / "coder" / "__init__.py").write_text("", encoding="utf-8")
    assert stop(world) is None


def test_a_product_that_keeps_its_pages_beside_its_manuals_is_still_read(world: dict[str, Path]) -> None:
    world["systems"].rename(world["product"] / "system-design")
    (world["code"] / "src" / "coder" / "advisor.py").write_text("def advise():\n    pass\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "`src/coder/advisor.py` is named with `advisor`" in reason


def test_a_new_file_named_outside_the_design_is_sent_back(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "advisor.py").write_text("def advise():\n    pass\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "`src/coder/advisor.py` is named with `advisor`" in reason


def test_a_new_files_type_is_not_refused_twice_for_one_word(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "advisor.py").write_text(
        "class Advisor:\n    pass\n\nclass StepBudget:\n    pass\n", encoding="utf-8"
    )
    reason = stop(world)
    assert reason is not None and "type `Advisor`" not in reason and "type `StepBudget`" in reason


def test_a_folder_named_outside_the_design_is_sent_back(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "laps").mkdir()
    (world["code"] / "src" / "coder" / "laps" / "steps.py").write_text("", encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "named with `lap`" in reason


def test_a_type_with_a_word_outside_the_design_is_sent_back(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "steps.py").write_text(
        "class Step:\n    pass\n\nclass StepBudget:\n    pass\n\nclass _Inner:\n    pass\n", encoding="utf-8"
    )
    reason = stop(world)
    assert reason is not None and "the type `StepBudget`, and `budget`" in reason and "_Inner" not in reason


def test_a_new_function_and_a_test_file_stay_free(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "steps.py").write_text(
        "class Step:\n    pass\n\ndef walk():\n    pass\n", encoding="utf-8"
    )
    (world["code"] / "src" / "coder" / "tests").mkdir()
    (world["code"] / "src" / "coder" / "tests" / "test_steps.py").write_text("class Fake:\n    pass\n", encoding="utf-8")
    assert stop(world) is None


def test_code_outside_a_mapped_folder_stays_free(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "other.py").write_text("class Other:\n    pass\n", encoding="utf-8")
    assert stop(world) is None


def test_a_folder_mapped_to_a_missing_node_is_sent_back(world: dict[str, Path]) -> None:
    (world["code"] / ".agent-checks.toml").write_text('[design-guard]\n"src/coder" = "runner"\n', encoding="utf-8")
    (world["code"] / "src" / "coder" / "checks.py").write_text("", encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "maps `src/coder` to `runner`" in reason


def test_the_index_lends_its_words(world: dict[str, Path]) -> None:
    (world["systems"] / "index.md").write_text(
        "# Index\n\nStablemate runs stories.\n\n"
        "## Never knows\n\nThe code.\n\n## Lexicon\n\n- **Story**: one piece of work.\n",
        encoding="utf-8",
    )
    commit_all(world["product"].parents[1])
    (world["code"] / "src" / "coder" / "story_steps.py").write_text("class StoryStep:\n    pass\n", encoding="utf-8")
    assert stop(world) is None


def test_a_flow_link_no_contract_states_is_sent_back(world: dict[str, Path]) -> None:
    design(world).write_text(DESIGN.format(rules="Nothing yet."), encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "`../../coder.md#check` reaches no `Contract` item" in reason


def test_a_malformed_word_is_sent_back(world: dict[str, Path]) -> None:
    text = DESIGN.format(rules=CHECK).replace("- **Finding**:", "- Finding:")
    design(world).write_text(text, encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "a `Lexicon` line is `- **Name**: what it means`" in reason


def test_a_new_concept_in_a_current_node_is_named_to_the_operator(world: dict[str, Path]) -> None:
    text = DESIGN.format(rules=CHECK).replace(
        "- **Check**", "- **Advisor**: advice on one step.\n- **Check**"
    )
    design(world).write_text(text, encoding="utf-8")
    (world["code"] / "src" / "coder" / "advisor.py").write_text("class Advisor:\n    pass\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "gains the words `Advisor` in `coder`" in reason and "`New design words`" in reason
    assert "advisor.py" not in reason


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
        ("steps.rs", "pub struct Step;\n", "pub struct Step;\nstruct Inner;\npub mod checks {\n    pub(crate) enum Lap {}\n}\n#[cfg(test)]\nmod tests {\n    pub struct Nested;\n}\n", "Lap"),
    ],
)
def test_a_public_type_in_each_language_is_sent_back(
    world: dict[str, Path], name: str, before: str, after: str, gained: str
) -> None:
    path = world["code"] / "src" / "coder" / name
    path.write_text(before, encoding="utf-8")
    commit_all(world["code"])
    path.write_text(after, encoding="utf-8")
    reason = stop(world)
    assert reason is not None and f"the type `{gained}`" in reason
    assert all(other not in reason for other in ("inner", "Inner", "Nested"))


def test_a_new_term_in_a_current_node_is_named_to_the_operator(world: dict[str, Path]) -> None:
    design(world).write_text(
        DESIGN.format(rules=CHECK).replace(
            "## Contract", "- **Budget**: the cost a step may spend.\n\n## Contract"
        ),
        encoding="utf-8",
    )
    reason = stop(world)
    assert reason is not None and "gains the words `Budget` in `coder`" in reason


@pytest.mark.parametrize(
    ("source", "item", "refused"),
    [
        ("def check(story, lap=1):\n    return story\n", CHECK, "`coder.md` states `check` and leaves out `lap`, which `src/coder/checks.py:1` takes."),
        ("def check():\n    return 1\n", CHECK, "`coder.md` states `check` and names `story`, which `src/coder/checks.py:1` does not take."),
        ("def judge(story):\n    return story\n", CHECK, "`coder.md` states `check(story)`, and the code defines no function or class `check`."),
        ("class check:\n    story: str\n", CHECK, None),
        (
            "class BookQa:\n    work: str\n    target_env: str\n    play_minutes: int\n",
            "### `book_qa(work, target_env, play_minutes)`\n\nPlays a book.\n\nFor the operator.\n",
            None,
        ),
        (
            "class BookQa:\n    work: str\n",
            "### `book_qa(work, target_env, play_minutes)`\n\nPlays a book.\n\nFor the operator.\n",
            "`coder.md` states `book_qa` and names `play_minutes`, `target_env`, which `src/coder/checks.py:1` does not take.",
        ),
        (
            "from typing import ClassVar\n\nclass Coder:\n    mode: str\n    injects: ClassVar[tuple[str, ...]] = ()\n    max_transitions: ClassVar[int] = 4000\n",
            "### `Coder(mode)`\n\nRuns a story.\n\nFor the operator.\n",
            None,
        ),
        (
            "SETTINGS = ('operator_mode', 'turn_minutes')\n\nclass Dev:\n    work: str\n    operator_mode: str\n    turn_minutes: int\n    injects = SETTINGS\n",
            "### `dev(work)`\n\nBuilds.\n\nFor the operator.\n",
            None,
        ),
        (
            "SETTINGS = ('operator_mode',)\n\nclass Step:\n    injects = SETTINGS + ('repo_dir',)\n\nclass Dev(Step):\n    work: str\n    operator_mode: str\n    repo_dir: str\n",
            "### `dev(work)`\n\nBuilds.\n\nFor the operator.\n",
            None,
        ),
        (
            "AMBIENT = ('repo_dir',)\nSETTINGS = AMBIENT + ('operator_mode',)\n\nclass Dev:\n    work: str\n    operator_mode: str\n    injects = SETTINGS\n",
            "### `dev(work)`\n\nBuilds.\n\nFor the operator.\n",
            None,
        ),
        (
            "class Step:\n    work: str\n    target_env: str\n\nclass BookQa(Step):\n    play_minutes: int\n",
            "### `book_qa(work, target_env, play_minutes)`\n\nPlays a book.\n\nFor the operator.\n",
            None,
        ),
        (
            "class Dev:\n    work: str\n    operator_mode: str\n    depth: int\n    injects = ('operator_mode',)\n",
            "### `dev(work)`\n\nBuilds.\n\nFor the operator.\n",
            "`coder.md` states `dev` and leaves out `depth`, which `src/coder/checks.py:1` takes.",
        ),
        (
            "class Coder:\n    mode: str\n    operator_mode: str\n    injects = ('operator_mode',)\n",
            "### `Coder(mode, operator_mode)`\n\nRuns a story.\n\nFor the operator.\n",
            None,
        ),
        (
            "def judge(work):\n    return work\n",
            "### `spec(work)`\n\nSpecifies.\n\nFor the operator.\n",
            "`coder.md` states `spec(work)`, and the code defines no function or class `spec`.",
        ),
        ("class check:\n    def __init__(self, story):\n        pass\n", CHECK, None),
        ("def check(story):\n    return story\n\ndef check(story, lap):\n    return lap\n", CHECK, None),
        ('ARGS = ["check", "--step"]\n', "### `check --step NAME`\n\nJudges.\n\nFor the operator.\n\n- `--step NAME`: the step.\n", None),
        ('ARGS = ["check"]\n', "### `check --step NAME`\n\nJudges.\n\nFor the operator.\n\n- `--step NAME`: the step.\n", "`coder.md` states `check` with `--step`, and the code holds no such flag."),
        ('ARGS = ["check"]\nclass Step:\n    step: str\n\nmain = entry_point(Step)\n', "### `check --step NAME`\n\nJudges.\n\nFor the operator.\n\n- `--step NAME`: the step.\n", None),
        ('ARGS = ["check"]\nclass Step:\n    step: str\n', "### `check --step NAME`\n\nJudges.\n\nFor the operator.\n\n- `--step NAME`: the step.\n", "`coder.md` states `check` with `--step`, and the code holds no such flag."),
        ("STEP = 1\n", "### `CHECK_STEP`\n\nThe step a check starts at.\n\nFor the operator.\n", "`coder.md` states `CHECK_STEP`, and the code never names it."),
        ('import os\nSTEP = os.environ.get("CHECK_STEP")\n', "### `CHECK_STEP`\n\nThe step a check starts at.\n\nFor the operator.\n", None),
    ],
)
def test_a_contract_item_is_held_to_the_code(world: dict[str, Path], source: str, item: str, refused: str | None) -> None:
    design(world).write_text(DESIGN.format(rules=item), encoding="utf-8")
    (world["systems"] / "coder" / "manuals" / "steps.md").write_text("# Steps\n", encoding="utf-8")
    commit_all(world["product"].parents[1])
    (world["code"] / "src" / "coder" / "checks.py").write_text(source, encoding="utf-8")
    reason = stop(world)
    assert (refused is None and reason is None) or (refused is not None and reason is not None and refused in reason), reason


def test_a_folder_the_design_names_is_code_whatever_tests_are_called(world: dict[str, Path]) -> None:
    design(world).write_text(DESIGN.format(rules="### `spec(work)`\n\nSpecifies.\n\nFor the operator.\n"), encoding="utf-8")
    (world["systems"] / "coder" / "manuals" / "steps.md").write_text("# Steps\n", encoding="utf-8")
    commit_all(world["product"].parents[1])
    (world["code"] / "src" / "coder" / "spec").mkdir()
    (world["code"] / "src" / "coder" / "spec" / "spec.py").write_text("class Spec:\n    work: str\n", encoding="utf-8")
    assert stop(world) is None
    (world["code"] / "src" / "coder" / "spec" / "spec.py").write_text("class Spec:\n    work: str\n\nclass Budget:\n    pass\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "gains the type `Budget`" in reason


@pytest.mark.parametrize(("target", "refused"), [("coder.checks:main", None), ("other.checks:main", "`coder.md` states the command `check`, and the code never names it.")])
def test_a_command_is_named_by_the_script_that_starts_the_code(world: dict[str, Path], target: str, refused: str | None) -> None:
    design(world).write_text(DESIGN.format(rules="### `check --step NAME`\n\nJudges.\n\nFor the operator.\n\n- `--step NAME`: the step.\n"), encoding="utf-8")
    (world["systems"] / "coder" / "manuals" / "steps.md").write_text("# Steps\n", encoding="utf-8")
    commit_all(world["product"].parents[1])
    (world["code"] / "pyproject.toml").write_text(f'[project.scripts]\ncheck = "{target}"\n', encoding="utf-8")
    (world["code"] / "src" / "coder" / "checks.py").write_text("class Step:\n    step: str\n\nmain = entry_point(Step)\n", encoding="utf-8")
    reason = stop(world)
    assert (refused is None and reason is None) or (refused is not None and reason is not None and refused in reason), reason


def test_a_page_written_ahead_of_its_code_is_held_to_it(world: dict[str, Path]) -> None:
    design(world).write_text("status: proposed\n\n" + DESIGN.format(rules=CHECK), encoding="utf-8")
    commit_all(world["product"].parents[1])
    (world["code"] / "src" / "coder" / "checks.py").write_text("def judge(story):\n    return story\n", encoding="utf-8")
    (world["code"] / "src" / "coder" / "advisor.py").write_text("class Advisor:\n    pass\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None
    assert "the code defines no function or class `check`" in reason
    assert "`advisor`" in reason


def test_drift_the_session_did_not_touch_is_left_alone(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "checks.py").write_text("def judge(story):\n    return story\n", encoding="utf-8")
    commit_all(world["code"])
    assert stop(world) is None


def test_changed_code_under_a_name_no_page_states_is_sent_back(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "shared").mkdir()
    (world["code"] / "src" / "coder" / "shared" / "steps.py").write_text("def walk():\n    pass\n", encoding="utf-8")
    commit_all(world["code"])
    assert stop(world) is None
    (world["code"] / "src" / "coder" / "shared" / "steps.py").write_text("def walk():\n    return 1\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None
    assert "`src/coder/shared` holds changed code, `shared/steps.py`, and no page, term or contract item of `coder` is named `shared`" in reason
    assert "under the heading `Design drift`" in reason


FLOW = """# Coder

The coder walks one story through steps.

## Feature

{feature}

## Contract

### `Coder(story)`

Walks a story.

For the operator.

- `story`: the story id.

### `setup()`

Runs before the first state.

For the author.

## Never knows

The run.

## Lexicon

- **Step**: one brief.
- **Check**: the findings of one step.
"""

NUMBERED = "1. The start [state](coder.md) picks a step.\n2. The check state judges it. The next state is start."
TABLE = "| [State](coder.md) | Does |\n| --- | --- |\n| start | picks a step |\n| check | judges it |"


@pytest.mark.parametrize(
    ("feature", "source", "refused"),
    [
        (NUMBERED, "class Coder:\n    story: str\n    def setup(self): ...\n    def start(self): ...\n    def check(self): ...\n    def _done(self): ...\n", None),
        (TABLE, "class Step:\n    def setup(self): ...\n    def start(self): ...\n\nclass Coder(Step):\n    story: str\n    def check(self): ...\n", None),
        (NUMBERED, "class Coder:\n    story: str\n    def start(self): ...\n", "`coder.md` names the state `check`, and `src/coder/checks.py:1` has no public method `check`."),
        (TABLE, "class Coder:\n    story: str\n    def start(self): ...\n", "`coder.md` names the state `check`, and `src/coder/checks.py:1` has no public method `check`."),
        (
            NUMBERED,
            "class Coder:\n    story: str\n    def start(self): ...\n    def check(self): ...\n    def operator(self): ...\n",
            "`src/coder/checks.py:1` has the public method `operator`, and `coder.md` lists no state `operator`.",
        ),
        ("The coder walks a story.", "class Coder:\n    story: str\n    def setup(self): ...\n    def operator(self): ...\n", None),
    ],
)
def test_a_page_that_lists_its_states_is_held_to_the_class(world: dict[str, Path], feature: str, source: str, refused: str | None) -> None:
    design(world).write_text(FLOW.format(feature=feature), encoding="utf-8")
    (world["systems"] / "coder" / "manuals" / "steps.md").write_text("# Steps\n", encoding="utf-8")
    commit_all(world["product"].parents[1])
    (world["code"] / "src" / "coder" / "checks.py").write_text(source, encoding="utf-8")
    reason = stop(world)
    assert (refused is None and reason is None) or (refused is not None and reason is not None and refused in reason), reason


def commit(world: dict[str, Path]) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env["PATH"] = f"{world['bin']}{os.pathsep}{env['PATH']}"
    git(world["code"], "add", "-A")
    done = subprocess.run([*COMMAND, "--commit"], capture_output=True, text=True, env=env, cwd=world["code"], check=False)
    return done.returncode, done.stdout


def test_a_commit_in_the_designs_words_passes(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "step_checks.py").write_text("class StepCheck:\n    pass\n", encoding="utf-8")
    assert commit(world) == (0, "")


def test_a_commit_that_leaves_the_design_is_refused_every_time(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "advisor.py").write_text("def advise():\n    pass\n", encoding="utf-8")
    first = commit(world)
    assert first[0] == 1 and "`src/coder/advisor.py` is named with `advisor`" in first[1]
    assert commit(world) == first


def test_a_commit_that_breaks_a_contract_item_is_refused(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "checks.py").write_text("def check(story, depth):\n    return story\n", encoding="utf-8")
    code, out = commit(world)
    assert code == 1 and "depth" in out


def test_a_commit_passes_over_a_gap_it_did_not_open(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "checks.py").write_text("def check(story, depth):\n    return story\n", encoding="utf-8")
    commit_all(world["code"])
    (world["code"] / "src" / "coder" / "steps.py").write_text("class Step:\n    kind = 1\n", encoding="utf-8")
    assert commit(world) == (0, "")


def test_a_commit_that_moves_a_gap_it_did_not_open_passes(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "coder" / "checks.py").write_text("def check(story, depth):\n    return story\n", encoding="utf-8")
    commit_all(world["code"])
    (world["code"] / "src" / "coder" / "checks.py").write_text("def check(story, mode):\n    return story\n", encoding="utf-8")
    assert commit(world) == (0, "")


@pytest.mark.parametrize(
    ("source", "named"),
    [
        ("import argparse\np = argparse.ArgumentParser()\np.add_argument('--depth')\n", "the flag `--depth`"),
        ("class Step:\n    depth: int\n\nmain = entry_point(Step)\n", "the flag `--depth`"),
        ("import os\nDEPTH = os.environ.get('CODER_DEPTH')\n", "the environment variable `CODER_DEPTH`"),
        ("import os\nDEPTH = os.environ['CODER_DEPTH']\n", "the environment variable `CODER_DEPTH`"),
        ("import os\nDEPTH = os.getenv('CODER_DEPTH')\n", "the environment variable `CODER_DEPTH`"),
    ],
)
def test_a_commit_that_adds_a_switch_the_design_does_not_state_is_refused(world: dict[str, Path], source: str, named: str) -> None:
    (world["code"] / "src" / "coder" / "steps.py").write_text("class Step:\n    pass\n" + source, encoding="utf-8")
    code, out = commit(world)
    assert code == 1 and named in out and "no page of `coder` states it" in out


def test_a_switch_the_design_states_passes(world: dict[str, Path]) -> None:
    design(world).write_text(DESIGN.format(rules=CHECK) + "\nThe step reads `CODER_DEPTH`.\n", encoding="utf-8")
    (world["code"] / "src" / "coder" / "steps.py").write_text("import os\n\nclass Step:\n    depth = os.getenv('CODER_DEPTH')\n", encoding="utf-8")
    assert commit(world) == (0, "")


def test_new_code_under_no_mapped_folder_is_refused_once_the_repo_lists_its_free_folders(world: dict[str, Path]) -> None:
    (world["code"] / "src" / "advisor").mkdir()
    (world["code"] / "src" / "advisor" / "steps.py").write_text("def step():\n    pass\n", encoding="utf-8")
    assert commit(world) == (0, "")
    (world["code"] / ".agent-checks.toml").write_text('[design-guard]\n"src/coder" = "coder"\nunmapped = ["scripts"]\n', encoding="utf-8")
    code, out = commit(world)
    assert code == 1 and "`src/advisor/steps.py` is new code under no folder" in out
    (world["code"] / "scripts").mkdir()
    git(world["code"], "mv", "src/advisor/steps.py", "scripts/steps.py")
    assert commit(world) == (0, "")


def test_a_commit_passes_over_code_whose_name_no_page_states_until_it_adds_a_file(world: dict[str, Path]) -> None:
    design(world).write_text(DESIGN.format(rules=CHECK).replace("**Finding**", "**Step Finding**"), encoding="utf-8")
    commit_all(world["product"].parents[1])
    (world["code"] / "src" / "coder" / "findings").mkdir()
    (world["code"] / "src" / "coder" / "findings" / "steps.py").write_text("def walk():\n    pass\n", encoding="utf-8")
    commit_all(world["code"])
    (world["code"] / "src" / "coder" / "findings" / "steps.py").write_text("def walk():\n    return 1\n", encoding="utf-8")
    assert commit(world)[0] == 0
    (world["code"] / "src" / "coder" / "findings" / "checks.py").write_text("def walk():\n    return 1\n", encoding="utf-8")
    code, said = commit(world)
    assert code == 1 and "`src/coder/findings` holds changed code, `findings/checks.py`" in said


SPEC = "### `spec(work)`\n\nSpecifies.\n\nFor the operator.\n\n- `work`: the work.\n"


def test_an_item_unbuilt_before_the_work_is_listed_apart_from_what_the_work_broke(world: dict[str, Path]) -> None:
    design(world).write_text(DESIGN.format(rules=CHECK + "\n" + SPEC), encoding="utf-8")
    (world["systems"] / "coder" / "manuals" / "steps.md").write_text("# Steps\n", encoding="utf-8")
    commit_all(world["product"].parents[1])
    checks = world["code"] / "src" / "coder" / "checks.py"
    checks.write_text("def check(story):\n    return [story]\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None
    assert "Fix each one" not in reason
    waiting = reason.split("did not hold before this work:")[1]
    assert "states `spec(" in waiting and "Build each one your task names" in waiting
    checks.write_text("def check():\n    return []\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None
    broken, waiting = reason.split("did not hold before this work:")
    assert "states `check`" in broken and "states `spec(" not in broken and "Fix each one" in broken
    assert "states `spec(" in waiting and "states `check`" not in waiting


def test_a_type_that_moves_to_a_new_file_of_its_system_is_not_gained(world: dict[str, Path]) -> None:
    design(world).write_text(DESIGN.format(rules="### `spec(work)`\n\nSpecifies.\n\nFor the operator.\n"), encoding="utf-8")
    (world["systems"] / "coder" / "manuals" / "steps.md").write_text("# Steps\n", encoding="utf-8")
    old = world["code"] / "src" / "coder" / "spec.py"
    old.write_text("class Budget:\n    pass\n", encoding="utf-8")
    commit_all(world["product"].parents[1])
    commit_all(world["code"])
    old.unlink()
    (world["code"] / "src" / "coder" / "spec").mkdir()
    new = world["code"] / "src" / "coder" / "spec" / "spec.py"
    new.write_text("class Spec:\n    work: str\n\nclass Budget:\n    pass\n", encoding="utf-8")
    first = stop(world)
    assert first is None, first
    new.write_text("class Spec:\n    work: str\n\nclass Budget:\n    pass\n\nclass Ledger:\n    pass\n", encoding="utf-8")
    reason = stop(world)
    assert reason is not None and "gains the type `Ledger`" in reason and "Budget" not in reason
