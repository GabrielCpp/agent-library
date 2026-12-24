"""What the asked commit check refuses, and what it lets through."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_asked.py"


def check(code: Path, git: Callable[..., None], message: str) -> subprocess.CompletedProcess[str]:
    git(code, "add", "-A")
    env = {**os.environ, "AGENT_COMMIT_COMMAND": message, "AGENT_COMMIT_CWD": str(code)}
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=code, capture_output=True, text=True, env=env, check=False)


def test_a_commit_with_no_addition_passes(code: Path, git: Callable[..., None]) -> None:
    (code / "src" / "coder" / "steps.py").write_text("class Step:\n    kind = 1\n", encoding="utf-8")
    assert check(code, git, 'git commit -m "feat: x"').returncode == 0


def test_a_declared_addition_passes(code: Path, git: Callable[..., None]) -> None:
    (code / "src" / "coder" / "steps.py").write_text("class Step:\n    depth: int\n", encoding="utf-8")
    done = check(code, git, 'git commit -m "feat: x" -m "Unasked: Step.depth, the operator asked"')
    assert done.returncode == 0
    assert "Unasked: Step.depth, the operator asked" in done.stdout


def test_a_repo_with_no_design_table_passes(tmp_path: Path, git: Callable[..., None]) -> None:
    repo = tmp_path / "plain"
    repo.mkdir()
    (repo / "a.py").write_text("class A:\n    x: int\n", encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    assert check(repo, git, 'git commit -m "feat: x"').returncode == 0


def test_a_finished_commit_declares_its_addition_in_its_message(code: Path, git: Callable[..., None]) -> None:
    (code / "src" / "coder" / "steps.py").write_text("class Step:\n    depth: int\n", encoding="utf-8")
    git(code, "commit", "-qam", "feat: x\n\nUnasked: Step.depth, the operator asked")
    env = {**os.environ, "AGENT_CHECKS_BASE": "HEAD~1"}
    done = subprocess.run([sys.executable, str(SCRIPT)], cwd=code, capture_output=True, text=True, env=env, check=False)
    assert done.returncode == 0
    assert "Unasked: Step.depth, the operator asked" in done.stdout
