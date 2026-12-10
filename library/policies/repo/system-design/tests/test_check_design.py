"""What the system-design commit check refuses, and what it lets through."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_design.py"

DESIGN = """# Coder

The coder walks one story through steps.

## Never knows

The run.

## Lexicon

- **Step**: one brief.
"""


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True, capture_output=True)


@pytest.fixture
def code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    code = tmp_path / "acme"
    (code / "src" / "coder").mkdir(parents=True)
    (code / "src" / "coder" / "steps.py").write_text("class Step:\n    pass\n", encoding="utf-8")
    (code / ".agent-checks.toml").write_text('[design-guard]\n"src/coder" = "coder"\n', encoding="utf-8")
    git(code, "init", "-q")
    git(code, "add", "-A")
    git(code, "commit", "-qm", "base")
    product = tmp_path / "artifacts" / "products" / "acme"
    (product / "system-design").mkdir(parents=True)
    (product / "system-design" / "coder.md").write_text(DESIGN, encoding="utf-8")
    git(tmp_path / "artifacts", "init", "-q")
    git(tmp_path / "artifacts", "add", "-A")
    git(tmp_path / "artifacts", "commit", "-qm", "base")
    fake = tmp_path / "bin" / "ostler"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\necho {product / 'manuals' / 'probe.md'}\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    return code


def check(code: Path) -> subprocess.CompletedProcess[str]:
    git(code, "add", "-A")
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=code, capture_output=True, text=True, check=False)


def test_a_commit_in_the_designs_words_passes(code: Path) -> None:
    (code / "src" / "coder" / "step.py").write_text("class Step:\n    kind = 1\n", encoding="utf-8")
    assert check(code).returncode == 0


def test_a_commit_that_leaves_the_design_is_refused(code: Path) -> None:
    (code / "src" / "coder" / "advisor.py").write_text("def advise():\n    pass\n", encoding="utf-8")
    done = check(code)
    assert done.returncode == 1
    assert "`src/coder/advisor.py` is named with `advisor`" in done.stdout
