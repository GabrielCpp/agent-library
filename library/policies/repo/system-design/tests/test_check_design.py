"""What the system-design commit check refuses, and what it lets through."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_design.py"


def check(code: Path, git: Callable[..., None]) -> subprocess.CompletedProcess[str]:
    git(code, "add", "-A")
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=code, capture_output=True, text=True, check=False)


def test_a_commit_in_the_designs_words_passes(code: Path, git: Callable[..., None]) -> None:
    (code / "src" / "coder" / "step.py").write_text("class Step:\n    kind = 1\n", encoding="utf-8")
    assert check(code, git).returncode == 0


def test_a_commit_that_leaves_the_design_is_refused(code: Path, git: Callable[..., None]) -> None:
    (code / "src" / "coder" / "advisor.py").write_text("def advise():\n    pass\n", encoding="utf-8")
    done = check(code, git)
    assert done.returncode == 1
    assert "`src/coder/advisor.py` is named with `advisor`" in done.stdout


def test_a_commit_of_a_malformed_page_is_refused(code: Path, git: Callable[..., None]) -> None:
    artifacts = code.parent / "artifacts"
    (artifacts / "services" / "acme" / "systems" / "coder.md").write_text("no heading\n", encoding="utf-8")
    git(artifacts, "add", "-A")
    done = subprocess.run([sys.executable, str(SCRIPT.with_name("check_pages.py"))], cwd=artifacts, capture_output=True, text=True, check=False)
    assert done.returncode == 1 and "coder.md" in done.stdout


def test_a_finished_commit_since_the_base_is_judged(code: Path, git: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    (code / "src" / "coder" / "advisor.py").write_text("def advise():\n    pass\n", encoding="utf-8")
    git(code, "add", "-A")
    git(code, "commit", "-qm", "advisor")
    assert check(code, git).returncode == 0
    monkeypatch.setenv("AGENT_CHECKS_BASE", "HEAD~1")
    done = check(code, git)
    assert done.returncode == 1
    assert "`src/coder/advisor.py` is named with `advisor`" in done.stdout
