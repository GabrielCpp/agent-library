"""What the one-system commit check refuses, and what it lets through."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_one_system.py"

TABLE = """[design-guard]
"src/engine" = "engine"
"src/engine/run" = "engine"
"src/coder" = "coder"
"src/coder/steps" = "coder/steps"
"""


def write(root: Path, rel: str, text: str = "x = 1\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, git: Callable[..., None]) -> Path:
    root = tmp_path / "acme"
    root.mkdir()
    write(root, ".agent-checks.toml", TABLE)
    write(root, "src/coder/a.py")
    write(root, "src/engine/old.py")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


def check(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=root, capture_output=True, text=True, check=False)


def stage(root: Path, git: Callable[..., None], *rels: str) -> None:
    for rel in rels:
        write(root, rel)
    git(root, "add", "-A")


def test_two_systems_are_refused_with_both_named(repo: Path, git: Callable[..., None]) -> None:
    stage(repo, git, "src/coder/b.py", "src/engine/b.py")
    done = check(repo)
    assert done.returncode == 1
    assert "The commit touches 2 systems. One commit changes one system:" in done.stderr
    assert "  coder:\n    src/coder/b.py\n" in done.stderr
    assert "  engine:\n    src/engine/b.py\n" in done.stderr
    assert "Split it: stage each system's files by path and commit each system on its own." in done.stderr


def test_nested_folders_of_one_system_pass(repo: Path, git: Callable[..., None]) -> None:
    stage(repo, git, "src/engine/b.py", "src/engine/run/c.py")
    assert check(repo).returncode == 0


def test_a_subsystem_belongs_to_its_parent_system(repo: Path, git: Callable[..., None]) -> None:
    stage(repo, git, "src/coder/b.py", "src/coder/steps/c.py")
    assert check(repo).returncode == 0


def test_files_under_no_mapped_folder_never_count(repo: Path, git: Callable[..., None]) -> None:
    stage(repo, git, "src/coder/b.py", "tests/x.py", "docs/a.md", "other/b.py")
    write(repo, ".agent-checks.toml", TABLE + "# edited\n")
    git(repo, "add", ".agent-checks.toml")
    assert check(repo).returncode == 0


def test_a_vendor_folder_belongs_to_no_system(repo: Path, git: Callable[..., None]) -> None:
    stage(repo, git, "src/coder/b.py", "src/engine/_vendor/core.sha256")
    assert check(repo).returncode == 0


def test_a_rename_across_systems_is_refused(repo: Path, git: Callable[..., None]) -> None:
    git(repo, "mv", "src/coder/a.py", "src/engine/a.py")
    done = check(repo)
    assert done.returncode == 1
    assert "src/coder/a.py" in done.stderr
    assert "src/engine/a.py" in done.stderr


def test_a_deletion_in_one_system_and_an_addition_in_another_is_refused(repo: Path, git: Callable[..., None]) -> None:
    git(repo, "rm", "-q", "src/engine/old.py")
    stage(repo, git, "src/coder/b.py")
    done = check(repo)
    assert done.returncode == 1
    assert "src/engine/old.py" in done.stderr
    assert "src/coder/b.py" in done.stderr


def test_a_pathspec_limits_the_paths_judged(repo: Path, git: Callable[..., None]) -> None:
    stage(repo, git, "src/coder/b.py", "src/engine/b.py")
    assert check(repo, "src/coder").returncode == 0


def test_the_table_is_read_from_the_index(repo: Path, git: Callable[..., None]) -> None:
    stage(repo, git, "src/coder/b.py", "src/engine/b.py")
    write(repo, ".agent-checks.toml", "[other]\nx = 1\n")
    assert check(repo).returncode == 1


def test_no_config_file_passes(tmp_path: Path, git: Callable[..., None]) -> None:
    root = tmp_path / "acme"
    root.mkdir()
    write(root, "src/coder/a.py")
    git(root, "init", "-q")
    git(root, "add", "-A")
    write(root, "src/engine/b.py")
    git(root, "add", "-A")
    assert check(root).returncode == 0


def test_each_finished_commit_since_the_base_is_judged_on_its_own(repo: Path, git: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_CHECKS_BASE", "HEAD~2")
    stage(repo, git, "src/coder/b.py")
    git(repo, "commit", "-qm", "coder")
    stage(repo, git, "src/engine/b.py")
    git(repo, "commit", "-qm", "engine")
    assert check(repo).returncode == 0
    stage(repo, git, "src/coder/c.py", "src/engine/c.py")
    git(repo, "commit", "-qm", "both")
    done = check(repo)
    assert done.returncode == 1
    assert "touches 2 systems" in done.stderr
    assert "src/coder/c.py" in done.stderr
    assert "src/coder/b.py" not in done.stderr
