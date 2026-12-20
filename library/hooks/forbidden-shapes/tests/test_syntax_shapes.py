"""What the syntax-tree shapes refuse and let through, and what the typed worktree check reads.

Cases that need `ast-grep` skip on a machine without it. The typed check runs against a fake
`errcheck`, so its cases run everywhere.
"""

from __future__ import annotations

import importlib
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from payloads import write as _write

needs_ast_grep = pytest.mark.skipif(shutil.which("ast-grep") is None, reason="ast-grep is not installed")


@pytest.fixture
def syntax(guard: Any) -> Any:
    return importlib.import_module("syntax_shapes")


NIL_ERROR_GO = (
    "package site\n\nfunc name(c Case) (string, error) {\n"
    "\tlocation, err := lookup(c)\n"
    "\tif err != nil || location.Name == \"\" {\n"
    "\t\treturn \"\", fmt.Errorf(\"case %s has no location name: %v\", c.ID, err)\n"
    "\t}\n\treturn location.Name, nil\n}\n"
)
SPLIT_ERROR_GO = (
    "package site\n\nfunc name(c Case) (string, error) {\n"
    "\tlocation, err := lookup(c)\n"
    "\tif err != nil {\n\t\treturn \"\", fmt.Errorf(\"look up case %s: %w\", c.ID, err)\n\t}\n"
    "\tif location.Name == \"\" {\n\t\treturn \"\", fmt.Errorf(\"case %s has no location name\", c.ID)\n\t}\n"
    "\treturn location.Name, nil\n}\n"
)


@needs_ast_grep
def test_denies_an_error_read_under_an_or_guard_in_go(guard: Any, project: Path) -> None:
    reason = guard.hook_decision(_write(project / "src" / "site.go", NIL_ERROR_GO))
    assert reason is not None
    assert "`||` guard" in reason
    assert 'if err != nil || location.Name == "" {' in reason


@needs_ast_grep
def test_allows_one_branch_per_cause(guard: Any, project: Path) -> None:
    assert guard.hook_decision(_write(project / "src" / "site.go", SPLIT_ERROR_GO)) is None


@needs_ast_grep
def test_allows_an_or_guard_whose_body_never_reads_the_error(guard: Any, project: Path) -> None:
    body = (
        "package site\n\nfunc ok(c Case) bool {\n\t_, err := lookup(c)\n"
        "\tif err != nil || c.Skip {\n\t\treturn false\n\t}\n\treturn true\n}\n"
    )
    assert guard.hook_decision(_write(project / "src" / "site.go", body)) is None


@needs_ast_grep
def test_denies_an_error_thrown_under_an_or_guard_in_typescript(guard: Any, project: Path) -> None:
    body = "export async function load() {\n  const { data, error } = await fetchRows();\n  if (error || !data) {\n    throw error;\n  }\n  return data;\n}\n"
    reason = guard.hook_decision(_write(project / "src" / "load.ts", body))
    assert reason is not None
    assert "if (error || !data) {" in reason


@needs_ast_grep
def test_denies_a_url_literal_inline_in_go(guard: Any, project: Path) -> None:
    body = (
        "package site\n\nfunc link(env string, id int) string {\n"
        "\treturn fmt.Sprintf(\"https://%s.discover.example.cloud/video-details/%d\", env, id)\n}\n"
    )
    reason = guard.hook_decision(_write(project / "src" / "link.go", body))
    assert reason is not None
    assert "URL literal" in reason


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("link.go", 'package site\n\nconst discoverHost = "https://%s.discover.example.cloud"\n'),
        ("link.ts", 'export const DISCOVER = "https://discover.example.cloud";\n'),
        ("link.py", 'DISCOVER = "https://discover.example.cloud"\n'),
        ("link.py", 'def f():\n    """See https://example.com/docs for the format."""\n'),
    ],
)
@needs_ast_grep
def test_allows_a_url_in_a_named_constant_or_a_docstring(guard: Any, project: Path, name: str, body: str) -> None:
    assert guard.hook_decision(_write(project / "src" / name, body)) is None


@needs_ast_grep
def test_denies_a_url_literal_inside_a_python_function(guard: Any, project: Path) -> None:
    body = 'def link():\n    return "https://discover.example.cloud/video"\n'
    assert guard.hook_decision(_write(project / "src" / "link.py", body)) is not None


@needs_ast_grep
def test_allows_a_url_literal_in_a_test_file(guard: Any, project: Path) -> None:
    body = 'def test_link():\n    assert link() == "https://discover.example.cloud/video"\n'
    assert guard.hook_decision(_write(project / "tests" / "test_link.py", body)) is None


@needs_ast_grep
def test_denies_an_env_name_spelled_twice_in_go(guard: Any, project: Path) -> None:
    body = (
        "package config\n\nfunc host() string {\n\tif os.Getenv(\"LOCALSTACK_PORT\") == \"\" {\n"
        "\t\treturn \"\"\n\t}\n\treturn os.Getenv(\"LOCALSTACK_PORT\")\n}\n"
    )
    reason = guard.hook_decision(_write(project / "src" / "config.go", body))
    assert reason is not None
    assert "LOCALSTACK_PORT" in reason


@needs_ast_grep
def test_allows_an_env_name_read_once(guard: Any, project: Path) -> None:
    body = "import os\n\n\ndef port():\n    return os.environ.get(\"LOCALSTACK_PORT\", \"4566\")\n"
    assert guard.hook_decision(_write(project / "src" / "config.py", body)) is None


@needs_ast_grep
def test_denies_four_results_and_a_double_blank_in_go(guard: Any, project: Path) -> None:
    body = (
        "package cases\n\nfunc build(id string) (Candidate, *Case, *Assessment, error) {\n"
        "\treturn Candidate{}, nil, nil, nil\n}\n\nfunc use() {\n\tc, _, _, err := build(\"a\")\n\t_, _ = c, err\n}\n"
    )
    reason = guard.hook_decision(_write(project / "src" / "build.go", body))
    assert reason is not None
    assert "(Candidate, *Case, *Assessment, error)" in reason


@needs_ast_grep
def test_allows_two_results_and_one_blank(guard: Any, project: Path) -> None:
    body = "package cases\n\nfunc build(id string) (*Case, error) {\n\treturn nil, nil\n}\n\nfunc use() {\n\t_, err := build(\"a\")\n\tprintln(err)\n}\n"
    assert guard.hook_decision(_write(project / "src" / "build.go", body)) is None


def test_a_missing_ast_grep_lets_the_write_through(
    guard: Any, syntax: Any, project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(syntax.shutil, "which", lambda _name: None)
    monkeypatch.setattr(syntax, "_told", set())
    assert guard.hook_decision(_write(project / "src" / "site.go", NIL_ERROR_GO)) is None
    assert "ast-grep is not on PATH" in capsys.readouterr().err


def test_added_lines_reads_the_new_side_of_each_hunk(syntax: Any) -> None:
    diff = "@@ -3,0 +4,2 @@\n+a\n+b\n@@ -10 +12 @@\n-c\n+d\n@@ -20,3 +23,0 @@\n-e\n"
    assert syntax.added_lines(diff) == {4, 5, 12}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _go_module(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "go.mod").write_text("module example.com/m\n", encoding="utf-8")
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "bind.go").write_text("package cfg\n\nfunc a() {}\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "base")
    return tmp_path


def _fake_errcheck(syntax: Any, monkeypatch: pytest.MonkeyPatch, report: str) -> list[list[str]]:
    calls: list[list[str]] = []
    real, real_which = subprocess.run, shutil.which

    def run(command: list[str], **kwargs: Any) -> Any:
        if command[0] != "/bin/errcheck":
            return real(command, **kwargs)
        calls.append(command)
        return subprocess.CompletedProcess(command, 1, stdout=report, stderr="")

    monkeypatch.setattr(syntax.shutil, "which", lambda name: "/bin/errcheck" if name == "errcheck" else real_which(name))
    monkeypatch.setattr(syntax.subprocess, "run", run)
    return calls


def test_after_denies_a_dropped_error_on_an_added_line(
    guard: Any, syntax: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _go_module(tmp_path)
    (root / "cfg" / "bind.go").write_text(
        "package cfg\n\nfunc a() {}\n\nfunc b() {\n\tviper.BindEnv(\"k\", \"K\")\n}\n", encoding="utf-8"
    )
    calls = _fake_errcheck(syntax, monkeypatch, "cfg/bind.go:6:14:\tviper.BindEnv(\"k\", \"K\")\n")
    reason = guard.after_decision({"cwd": str(root)})
    assert reason is not None
    assert "dropped error" in reason
    assert "cfg/bind.go:6" in reason
    assert calls == [["/bin/errcheck", "./cfg"]]


def test_after_allows_a_dropped_error_the_worktree_did_not_add(
    guard: Any, syntax: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _go_module(tmp_path)
    (root / "cfg" / "bind.go").write_text("package cfg\n\nfunc a() {}\n\nfunc c() {}\n", encoding="utf-8")
    _fake_errcheck(syntax, monkeypatch, "cfg/bind.go:3:1:\told()\n")
    assert guard.after_decision({"cwd": str(root)}) is None


def test_after_reads_every_line_of_a_new_go_file(
    guard: Any, syntax: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _go_module(tmp_path)
    (root / "cfg" / "fresh.go").write_text("package cfg\n\nfunc d() {\n\tclose()\n}\n", encoding="utf-8")
    _fake_errcheck(syntax, monkeypatch, "cfg/fresh.go:4:2:\tclose()\n")
    reason = guard.after_decision({"cwd": str(root)})
    assert reason is not None
    assert "cfg/fresh.go:4" in reason


def test_after_lets_the_stop_through_without_errcheck(
    guard: Any, syntax: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _go_module(tmp_path)
    (root / "cfg" / "fresh.go").write_text("package cfg\n\nfunc d() {\n\tclose()\n}\n", encoding="utf-8")
    real_which = shutil.which
    monkeypatch.setattr(syntax.shutil, "which", lambda name: None if name in ("errcheck", "ast-grep") else real_which(name))
    assert guard.after_decision({"cwd": str(root)}) is None


def test_syntax_checks_skip_ast_grep_when_no_candidate_tokens_exist(
    guard: Any, syntax: Any, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_run(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"unexpected subprocess call: {args}")

    monkeypatch.setattr(syntax.subprocess, "run", fail_run)
    assert guard.hook_decision(_write(project / "src" / "plain.py", "def f(x):\n    return x + 1\n")) is None
    assert guard.hook_decision(_write(project / "src" / "plain.ts", "export const add = (a: number, b: number) => a + b;\n")) is None
    assert guard.hook_decision(_write(project / "src" / "plain.go", "package p\n\nfunc add(a, b int) int { return a + b }\n")) is None
