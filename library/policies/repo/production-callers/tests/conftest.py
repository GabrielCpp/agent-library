from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_callers.py"

BASE = {
    "src/acme/a.py": "def base():\n    return 1\n",
    "tests/test_a.py": "from acme.a import base\n\n\ndef test_base():\n    assert base() == 1\n",
}

Stage = Callable[..., subprocess.CompletedProcess[str]]


def write(root: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        path = root / rel
        if text is None:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, git: Callable[..., None]) -> Path:
    root = tmp_path / "acme"
    root.mkdir()
    write(root, dict(BASE))
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


@pytest.fixture
def stage(git: Callable[..., None]) -> Stage:
    def run(root: Path, files: dict[str, str | None], *args: str, add: bool = True) -> subprocess.CompletedProcess[str]:
        write(root, files)
        if add:
            git(root, "add", "-A")
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=root, capture_output=True, text=True, check=False)

    return run
