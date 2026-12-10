"""Stage hookkit into the folder a hook installs from: `python stage.py TARGET`."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent / "src" / "hookkit"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: stage.py TARGET", file=sys.stderr)
        return 2
    shutil.copytree(PACKAGE, Path(argv[0]) / "hookkit", ignore=shutil.ignore_patterns("__pycache__"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
