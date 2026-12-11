from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

Stage = Callable[..., subprocess.CompletedProcess[str]]
BASE_A = "def base():\n    return 1\n"
BASE_T = "from acme.a import base\n\n\ndef test_base():\n    assert base() == 1\n"
A = "src/acme/a.py"
B = "src/acme/b.py"
T = "tests/test_a.py"
HELPER = BASE_A + "\n\ndef helper():\n    return 2\n"
TEST = (BASE_T + "\n\ndef test_helper():\n    assert helper() == 2\n").replace("import base", "import base, helper")
CALL = "from acme.a import helper\n\n\ndef run():\n    return helper()\n"
TWO_CALLS = "from acme.a import helper\n\n\ndef run():\n    return helper()\n\n\ndef again():\n    return helper()\n"
ONE_CALL = "from acme.a import helper\n\n\ndef run():\n    return helper()\n\n\ndef again():\n    return 0\n"
NO_CALL = "def run():\n    return 0\n\n\ndef again():\n    return 0\n"


def land(repo: Path, stage: Stage, git: Callable[..., None], files: dict[str, str | None]) -> None:
    stage(repo, files)
    git(repo, "commit", "-qm", "wire")


def test_removing_the_last_production_call_is_refused(repo: Path, stage: Stage, git: Callable[..., None]) -> None:
    land(repo, stage, git, {A: HELPER, T: TEST, B: CALL})
    done = stage(repo, {B: NO_CALL})
    assert done.returncode == 1
    assert "The commit removes the last production caller of:" in done.stderr
    assert "src/acme/a.py:5 helper (only a test calls it)" in done.stderr


def test_removing_one_of_two_production_calls_passes(repo: Path, stage: Stage, git: Callable[..., None]) -> None:
    land(repo, stage, git, {A: HELPER, T: TEST, B: TWO_CALLS})
    assert stage(repo, {B: ONE_CALL}).returncode == 0


def test_removing_the_last_call_of_a_function_no_test_calls_is_refused(repo: Path, stage: Stage, git: Callable[..., None]) -> None:
    land(repo, stage, git, {A: HELPER, B: CALL})
    done = stage(repo, {B: NO_CALL})
    assert done.returncode == 1
    assert "helper (nothing calls it)" in done.stderr
