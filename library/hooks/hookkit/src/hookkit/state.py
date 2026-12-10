"""Where a hook keeps what it remembers between calls."""

from __future__ import annotations

import os
from pathlib import Path


def state_dir(override: str, name: str) -> Path:
    """The folder the environment variable *override* names, else ~/.local/state/*name*."""
    named = os.environ.get(override)
    return Path(named) if named else Path.home() / ".local" / "state" / name
