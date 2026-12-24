"""What the file-length ceiling check refuses, and what it lets through."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_ceilings.py"
CONFIG = ".agent-checks.toml"


def table(**ceilings: object) -> str:
    rows = "".join(f'"{path}" = {value}\n' for path, value in ceilings.items())
    return f"[check-file-length.ceilings]\n{rows}"


def put(root: Path, text: str | None) -> None:
    path = root / CONFIG
    if text is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, git: Callable[..., None]) -> Path:
    root = tmp_path / "acme"
    root.mkdir()
    put(root, '[check-file-length.ceilings]\n"a.py" = 538\n"old.py" = 608\n')
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


def commit_with(root: Path, git: Callable[..., None], text: str | None, *args: str) -> subprocess.CompletedProcess[str]:
    put(root, text)
    git(root, "add", "-A")
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=root, capture_output=True, text=True, check=False)


def test_a_raised_ceiling_is_refused(repo: Path, git: Callable[..., None]) -> None:
    done = commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 541\n"old.py" = 608\n')
    assert done.returncode == 1
    assert "The commit raises a file-length ceiling. A ceiling never rises:" in done.stderr
    assert "  a.py: 538 -> 541" in done.stderr
    assert "Split the file under its ceiling." in done.stderr


def test_a_lowered_ceiling_passes(repo: Path, git: Callable[..., None]) -> None:
    assert commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 500\n"old.py" = 608\n').returncode == 0


def test_a_deleted_entry_passes(repo: Path, git: Callable[..., None]) -> None:
    assert commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 538\n').returncode == 0


def test_a_new_entry_under_a_dropped_one_passes(repo: Path, git: Callable[..., None]) -> None:
    assert commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 538\n"new.py" = 517\n').returncode == 0


def test_a_new_entry_above_every_dropped_one_is_refused(repo: Path, git: Callable[..., None]) -> None:
    done = commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 538\n"new.py" = 700\n')
    assert done.returncode == 1
    assert "  new.py: new at 700, and the commit drops no entry that high" in done.stderr


def test_a_new_entry_with_nothing_dropped_is_refused(repo: Path, git: Callable[..., None]) -> None:
    done = commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 538\n"old.py" = 608\n"new.py" = 10\n')
    assert done.returncode == 1
    assert "  new.py: new at 10, and the commit drops no entry that high" in done.stderr


def test_two_new_entries_under_one_dropped_entry_pass(repo: Path, git: Callable[..., None]) -> None:
    assert commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 538\n"n1.py" = 300\n"n2.py" = 400\n').returncode == 0


def test_a_commit_that_does_not_stage_the_config_passes(repo: Path, git: Callable[..., None]) -> None:
    (repo / "x.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "x.py")
    put(repo, table(**{"a.py": 900}))
    assert subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False).returncode == 0


def test_a_raise_in_the_working_tree_only_passes(repo: Path, git: Callable[..., None]) -> None:
    put(repo, '[check-file-length.ceilings]\n"a.py" = 900\n"old.py" = 608\n')
    assert subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False).returncode == 0


def test_no_table_at_head_passes(tmp_path: Path, git: Callable[..., None]) -> None:
    root = tmp_path / "acme"
    root.mkdir()
    put(root, "[other]\nx = 1\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    assert commit_with(root, git, table(**{"a.py": 900})).returncode == 0


def test_an_unparsable_staged_config_is_refused(repo: Path, git: Callable[..., None]) -> None:
    done = commit_with(repo, git, "[check-file-length.ceilings\n")
    assert done.returncode == 1
    assert CONFIG in done.stderr


def test_a_non_integer_ceiling_is_refused_by_name(repo: Path, git: Callable[..., None]) -> None:
    done = commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = "big"\n')
    assert done.returncode == 1
    assert "a.py" in done.stderr


def test_a_pathspec_that_excludes_the_config_passes(repo: Path, git: Callable[..., None]) -> None:
    done = commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 541\n"old.py" = 608\n', "src")
    assert done.returncode == 0


def test_a_ceiling_raised_in_a_finished_commit_is_refused(repo: Path, git: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    assert commit_with(repo, git, '[check-file-length.ceilings]\n"a.py" = 541\n"old.py" = 608\n').returncode == 1
    git(repo, "commit", "-qm", "raise")
    monkeypatch.setenv("AGENT_CHECKS_BASE", "HEAD~1")
    done = subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)
    assert done.returncode == 1
    assert "  a.py: 538 -> 541" in done.stderr
