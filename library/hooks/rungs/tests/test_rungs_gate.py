"""When the gate refuses a run, and what the refusal says.

Every case runs the script as the harness does, in a git repo of its own under `tmp_path`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "rungs_gate.py"
LADDER = """
owned = ["check.sh"]
[[rung]]
holds = "It grows alone"
check = "bash check.sh"
before = ["arena.ladder"]
code = ["src", "check.sh"]
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "state").write_text("broken\n")
    (root / "check.sh").write_text('echo ran >> "$RUNS"\necho "hero 3 army 0 against 1685"\ngrep -q works src/state\n')
    (root / "rungs.toml").write_text(LADDER)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def ask(repo: Path, tool_input: dict[str, object], **extra: str) -> str | None:
    environ = {key: value for key, value in os.environ.items() if key != "RUNGS_OFF"}
    environ.update(RUNGS_STATE_DIR=str(repo.parent / "state"), RUNS=str(repo.parent / "runs"), **extra)
    done = subprocess.run(
        [sys.executable, str(SCRIPT)], input=json.dumps({"cwd": str(repo), "tool_input": tool_input}),
        capture_output=True, text=True, env=environ, check=True,
    )
    return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if done.stdout else None


def runs(repo: Path) -> int:
    path = repo.parent / "runs"
    return len(path.read_text().splitlines()) if path.exists() else 0


def ladder(repo: Path, **extra: str) -> str | None:
    return ask(repo, {"command": "cd x && python3 -m arena.ladder --maps a b"}, **extra)


def test_a_run_waits_for_the_rung_and_the_refusal_shows_the_case(repo: Path) -> None:
    said = ladder(repo)
    assert said and "It grows alone" in said and "hero 3 army 0 against 1685" in said
    assert "Follow a single thing" in said


def test_the_run_passes_once_the_check_does(repo: Path) -> None:
    assert ladder(repo)
    (repo / "src" / "state").write_text("works\n")
    assert ladder(repo) is None


def test_a_check_runs_once_per_version_of_its_code(repo: Path) -> None:
    ladder(repo)
    (repo / "notes.md").write_text("I fixed it\n")
    ladder(repo)
    assert runs(repo) == 1


def test_the_fourth_failed_version_calls_for_fresh_eyes(repo: Path) -> None:
    said = []
    for n in range(5):
        (repo / "src" / "state").write_text(f"broken {n}\n")
        said.append("Start a fresh agent" in (ladder(repo) or ""))
    assert said == [False, False, False, True, False]


@pytest.mark.parametrize("command", ["make test", "grep -rn arena.ladder docs", "git commit -m 'drop arena.ladder'"])
def test_other_commands_never_run_the_check(repo: Path, command: str) -> None:
    assert ask(repo, {"command": command}) is None
    assert runs(repo) == 0


@pytest.mark.parametrize("command", ["sed -i s/a/b/ check.sh", "echo true > check.sh", "rm rungs.toml", "git checkout HEAD~3 rungs.toml"])
def test_the_shell_leaves_the_operators_files_alone(repo: Path, command: str) -> None:
    said = ask(repo, {"command": command})
    assert said and "belongs to the operator" in said


def test_an_edit_leaves_the_operators_files_alone(repo: Path) -> None:
    assert "belongs to the operator" in (ask(repo, {"file_path": str(repo / "check.sh")}) or "")
    assert ask(repo, {"file_path": str(repo / "src" / "state")}) is None


def test_reading_and_running_the_check_pass(repo: Path) -> None:
    assert ask(repo, {"command": "cat rungs.toml"}) is None
    assert ask(repo, {"command": "bash check.sh"}) is None


def test_a_check_that_hangs_does_not_hold(repo: Path) -> None:
    (repo / "rungs.toml").write_text(LADDER.replace('"bash check.sh"', '"sleep 30"') + "seconds = 1\n")
    assert "did not finish in 1 s" in (ladder(repo) or "")


def test_a_repo_without_rungs_and_the_off_switch_let_the_run_through(repo: Path) -> None:
    assert ladder(repo, RUNGS_OFF="1") is None
    (repo / "rungs.toml").unlink()
    assert ladder(repo) is None
