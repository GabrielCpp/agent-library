from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_callers.py"
Stage = Callable[..., subprocess.CompletedProcess[str]]
BASE_A = "def base():\n    return 1\n"
BASE_T = "from acme.a import base\n\n\ndef test_base():\n    assert base() == 1\n"
A = "src/acme/a.py"
T = "tests/test_a.py"
HELPER = BASE_A + "\n\ndef helper():\n    return 2\n"
CALLED_BY_TEST = (BASE_T + "\n\ndef test_helper():\n    assert helper() == 2\n").replace("import base", "import base, helper")
CALLER = "from acme.a import helper\n\nVALUE = helper()\n"


def test_a_function_only_a_test_calls_is_refused(repo: Path, stage: Stage) -> None:
    done = stage(repo, {A: HELPER, T: CALLED_BY_TEST})
    assert done.returncode == 1
    assert "src/acme/a.py:5 helper (only a test calls it)" in done.stderr
    assert "A test is not a caller" in done.stderr


def test_a_production_caller_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HELPER, T: CALLED_BY_TEST, "src/acme/b.py": CALLER}).returncode == 0


def test_an_uncalled_function_is_refused(repo: Path, stage: Stage) -> None:
    done = stage(repo, {A: HELPER})
    assert done.returncode == 1
    assert "src/acme/a.py:5 helper (nothing calls it)" in done.stderr


def test_a_method_is_named_by_its_qualified_name(repo: Path, stage: Stage) -> None:
    done = stage(repo, {A: BASE_A + "\n\nclass Box:\n    def spare(self):\n        return 1\n\n\nBOX = Box()\n"})
    assert done.returncode == 1
    assert "src/acme/a.py:6 Box.spare (nothing calls it)" in done.stderr


def test_recursion_alone_is_refused(repo: Path, stage: Stage) -> None:
    done = stage(repo, {A: BASE_A + "\n\ndef loop(n):\n    return loop(n - 1)\n"})
    assert done.returncode == 1
    assert "loop (nothing calls it)" in done.stderr


def test_a_registered_function_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: BASE_A + "\n\n@app.route('/')\ndef index():\n    return 1\n"}).returncode == 0


def test_a_property_with_no_reader_is_refused(repo: Path, stage: Stage) -> None:
    done = stage(repo, {A: BASE_A + "\n\nclass Box:\n    @property\n    def size(self):\n        return 1\n"})
    assert done.returncode == 1
    assert "Box.size" in done.stderr


def test_a_dunder_and_a_pytest_hook_pass(repo: Path, stage: Stage) -> None:
    text = BASE_A + "\n\nclass Box:\n    def __len__(self):\n        return 1\n\n\nBOX = Box()\n\n\ndef pytest_configure(config):\n    return config\n"
    assert stage(repo, {A: text}).returncode == 0


def test_a_name_in_all_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HELPER, "src/acme/__init__.py": '__all__ = ["helper"]\n'}).returncode == 0


def test_a_getattr_name_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HELPER, "src/acme/b.py": 'VALUE = getattr(object, "helper")\n'}).returncode == 0


def test_a_project_script_entry_passes(repo: Path, stage: Stage) -> None:
    toml = '[project.scripts]\nacme = "acme.a:helper"\n'
    assert stage(repo, {A: HELPER, "pyproject.toml": toml}).returncode == 0


def test_a_backticked_mention_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HELPER, "docs/api.md": "Call `helper` to start.\n"}).returncode == 0


def test_a_fenced_mention_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HELPER, "docs/api.md": "```python\nhelper()\n```\n"}).returncode == 0


def test_a_plain_prose_mention_is_refused(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HELPER, "docs/api.md": "Call helper to start.\n"}).returncode == 1


HANDLER = BASE_A + "\n\nclass Handler(BaseHTTPRequestHandler):\n    def do_GET(self):\n        return 1\n\n\nSERVER = Handler()\n"
CONFIG = '[check-production-callers]\nhooks = ["do_*"]\n'


def test_a_hook_method_on_an_external_base_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HANDLER, ".agent-checks.toml": CONFIG}).returncode == 0


def test_a_hook_name_with_no_configured_hooks_is_refused(repo: Path, stage: Stage) -> None:
    done = stage(repo, {A: HANDLER})
    assert done.returncode == 1
    assert "Handler.do_GET" in done.stderr


def test_a_hook_name_on_a_plain_class_is_refused(repo: Path, stage: Stage) -> None:
    text = BASE_A + "\n\nclass Handler:\n    def do_GET(self):\n        return 1\n\n\nSERVER = Handler()\n"
    done = stage(repo, {A: text, ".agent-checks.toml": CONFIG})
    assert done.returncode == 1
    assert "Handler.do_GET" in done.stderr


def test_a_repo_base_that_is_itself_plain_is_refused(repo: Path, stage: Stage) -> None:
    text = BASE_A + "\n\nclass Plain:\n    pass\n\n\nclass Handler(Plain):\n    def do_GET(self):\n        return 1\n"
    done = stage(repo, {A: text, ".agent-checks.toml": CONFIG, "src/acme/b.py": "from acme.a import Plain\n\n\nclass Use(Plain):\n    pass\n"})
    assert "Handler.do_GET" in done.stderr


def test_a_repo_class_named_like_an_external_base_resolves_through_its_import(repo: Path, stage: Stage) -> None:
    files = {
        ".agent-checks.toml": CONFIG,
        "src/acme/screen.py": "from textual.screen import Screen as Screen\n",
        "src/acme/views.py": "from .screen import Screen\n\n\nclass Home(Screen):\n    def do_GET(self):\n        return 1\n\n\nclass Use:\n    pass\n",
        "src/acme/c.py": "from acme.views import Home, Use\n\nHOME = Home\nUSE = Use\n",
    }
    assert stage(repo, files).returncode == 0


def test_a_repo_class_with_an_internal_base_chain_is_refused(repo: Path, stage: Stage) -> None:
    files = {
        ".agent-checks.toml": CONFIG,
        "src/acme/base.py": "class Screen:\n    pass\n",
        "src/acme/views.py": "from .base import Screen\n\n\nclass Home(Screen):\n    def do_GET(self):\n        return 1\n",
        "src/acme/c.py": "from acme.views import Home\n\nHOME = Home\n",
    }
    done = stage(repo, files)
    assert done.returncode == 1
    assert "Home.do_GET" in done.stderr


def test_a_function_moved_between_files_passes(repo: Path, stage: Stage, git: Callable[..., None]) -> None:
    text = BASE_A + "\n\ndef helper():\n    return 2\n"
    stage(repo, {A: text, T: CALLED_BY_TEST})
    git(repo, "commit", "-qm", "helper")
    moved = stage(repo, {A: BASE_A, "src/acme/c.py": "def helper():\n    return 2\n"})
    assert moved.returncode == 0


def test_new_code_in_a_test_file_is_not_judged(repo: Path, stage: Stage) -> None:
    assert stage(repo, {T: BASE_T + "\n\ndef util():\n    return 1\n"}).returncode == 0


def test_a_pathspec_that_excludes_the_file_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HELPER}, "docs").returncode == 0


def test_a_change_in_the_working_tree_only_passes(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: HELPER}, add=False).returncode == 0


def test_a_file_with_a_syntax_error_is_skipped(repo: Path, stage: Stage) -> None:
    assert stage(repo, {A: "def broken(:\n"}).returncode == 0


def test_a_repo_with_no_head_passes(tmp_path: Path, git: Callable[..., None]) -> None:
    root = tmp_path / "fresh"
    root.mkdir()
    git(root, "init", "-q")
    (root / "a.py").write_text("def lone():\n    return 1\n", encoding="utf-8")
    git(root, "add", "-A")
    done = subprocess.run([sys.executable, str(SCRIPT)], cwd=root, capture_output=True, text=True, check=False)
    assert done.returncode == 0


def test_a_hyphenated_word_in_a_span_is_not_a_mention(repo: Path, stage: Stage) -> None:
    text = BASE_A + "\n\ndef facing():\n    return 2\n"
    done = stage(repo, {A: text, "docs/api.md": "```\nthe agent-facing markdown\n```\n"})
    assert done.returncode == 1
    assert "facing (nothing calls it)" in done.stderr


def test_a_finished_commit_since_the_base_is_judged(repo: Path, stage: Stage, git: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    assert stage(repo, {A: HELPER}).returncode == 1
    git(repo, "commit", "-qm", "helper")
    assert stage(repo, {}).returncode == 0
    monkeypatch.setenv("AGENT_CHECKS_BASE", "HEAD~1")
    done = stage(repo, {})
    assert done.returncode == 1
    assert "helper (nothing calls it)" in done.stderr
