from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

DESIGN = """# Coder

The coder walks one story through steps.

## Never knows

The run.

## Lexicon

- **Step**: one brief.
"""


@pytest.fixture
def code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, git: Callable[..., None]) -> Path:
    code = tmp_path / "acme"
    (code / "src" / "coder").mkdir(parents=True)
    (code / "src" / "coder" / "steps.py").write_text("class Step:\n    pass\n", encoding="utf-8")
    (code / ".agent-checks.toml").write_text('[design-guard]\n"src/coder" = "coder"\n', encoding="utf-8")
    git(code, "init", "-q")
    git(code, "add", "-A")
    git(code, "commit", "-qm", "base")
    product = tmp_path / "artifacts" / "products" / "acme"
    systems = tmp_path / "artifacts" / "services" / "acme" / "systems"
    systems.mkdir(parents=True)
    (systems / "coder.md").write_text(DESIGN, encoding="utf-8")
    git(tmp_path / "artifacts", "init", "-q")
    git(tmp_path / "artifacts", "add", "-A")
    git(tmp_path / "artifacts", "commit", "-qm", "base")
    fake = tmp_path / "bin" / "ostler"
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\nif [ "$4" = systems ]; then echo {systems}; else echo {product / "manuals" / "probe.md"}; fi\n', encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    return code
