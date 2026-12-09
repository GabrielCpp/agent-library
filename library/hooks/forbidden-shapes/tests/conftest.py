"""What every rule's tests share: a folder that looks like a checkout."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import pytest

FOLDER = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A directory that looks like a checkout, so root detection and doc naming have a target."""
    (tmp_path / ".git").mkdir()
    (tmp_path / "README.md").write_text("# a project\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    return tmp_path


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The forbidden-shapes guard, with both of its switches on."""
    monkeypatch.syspath_prepend(str(FOLDER))
    monkeypatch.delenv("CLAUDE_FORBIDDEN_SHAPES_OFF", raising=False)
    monkeypatch.delenv("CLAUDE_NO_COMMENTS_OFF", raising=False)
    return importlib.import_module("check_forbidden_shapes")
