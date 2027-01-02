"""Tests for the ai-artifacts structural guard inside forbidden-shapes."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from payloads import edit, write


def _init_git(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
    (repo / "README.md").write_text("# artifacts\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)


@pytest.fixture
def artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "ai-artifacts"
    repo.mkdir()
    _init_git(repo)
    monkeypatch.setenv("STABLEMATE_ARTIFACTS_DIR", str(repo))
    monkeypatch.delenv("CLAUDE_ARTIFACTS_GUARD_OFF", raising=False)
    return repo


def test_allows_freeform_html_mockup_and_service_book_python(guard: Any, artifacts: Path) -> None:
    mockup = artifacts / "products" / "acme" / "mockups" / "login" / "mockup.html"
    book_py = artifacts / "services" / "api-service" / "app" / "screens" / "login.py"
    note = artifacts / "notes" / "scratch.md"

    assert guard.hook_decision(write(mockup, "<!doctype html><h1>Login</h1>\n")) is None
    assert guard.hook_decision(write(book_py, "def login():\n    return True\n")) is None
    assert guard.hook_decision(write(note, "# scratch\n")) is None


def test_denies_direct_managed_markdown_writes_with_ostler_hints(guard: Any, artifacts: Path) -> None:
    manual = artifacts / "products" / "acme" / "manuals" / "login" / "manual.md"
    feature = artifacts / "products" / "acme" / "features" / "auth" / "session-design" / "page.md"
    nested_feature = artifacts / "products" / "acme" / "features" / "auth" / "session-design" / "tokens" / "page.md"
    system = artifacts / "services" / "api-service" / "systems" / "acme" / "auth.md"
    milestone = artifacts / "products" / "acme" / "milestones" / "0001-mvp" / "milestone.md"
    story = artifacts / "epics" / "ACME-001" / "stories" / "ACME-001-01" / "story.md"

    r_manual = guard.hook_decision(write(manual, "# Login\n"))
    assert r_manual is not None and "ostler manual" in r_manual

    r_feature = guard.hook_decision(edit(feature, "old", "new"))
    assert r_feature is not None and "ostler feature" in r_feature

    r_nested = guard.hook_decision(write(nested_feature, "# Tokens\n"))
    assert r_nested is not None and "ostler feature" in r_nested

    r_system = guard.hook_decision(write(system, "# Auth\n"))
    assert r_system is not None and "ostler system" in r_system

    r_milestone = guard.hook_decision(write(milestone, "# MVP\n"))
    assert r_milestone is not None and "ostler" in r_milestone

    r_story = guard.hook_decision(edit(story, "old", "new"))
    assert r_story is not None and "ostler" in r_story


def test_denies_forbidden_paths_flat_manual_flat_mockup_flat_feature_target_and_stray(guard: Any, artifacts: Path) -> None:
    flat_manual = artifacts / "products" / "acme" / "manuals" / "login.md"
    flat_mockup = artifacts / "products" / "acme" / "mockups" / "login.html"
    flat_feature_top = artifacts / "products" / "acme" / "features" / "auth.md"
    flat_feature_area = artifacts / "products" / "acme" / "features" / "auth" / "session.md"
    retired_target = artifacts / "products" / "acme" / "milestones" / "0001-mvp" / "target" / "manuals" / "login.md"
    stray_milestone = artifacts / "products" / "acme" / "milestones" / "0001-mvp" / "extra.md"
    unknown_top = artifacts / "random" / "file.md"

    for path in (flat_manual, flat_mockup, flat_feature_top, flat_feature_area, retired_target, stray_milestone, unknown_top):
        reason = guard.hook_decision(write(path, "content\n"))
        assert reason is not None, f"expected denial for {path}"


def test_denies_shell_redirect_and_catches_shell_side_effects_with_ratchet(
    guard: Any, artifacts: Path, tmp_path: Path
) -> None:
    # Pre-existing legacy forbidden file already dirty before the Bash call must NOT trigger ratchet!
    legacy = artifacts / "products" / "globex" / "manuals" / "legacy.md"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("# Legacy\n", encoding="utf-8")

    # Direct shell redirect into managed markdown is blocked up front
    bad_redirect = {
        "tool_name": "Bash",
        "tool_use_id": "call-redirect",
        "cwd": str(tmp_path),
        "tool_input": {"command": f"echo '# hi' > {artifacts}/products/acme/manuals/login/manual.md"},
    }
    assert guard.hook_decision(bad_redirect) is not None

    # Legitimate ostler command with stdin heredoc passes PreToolUse AND PostToolUse
    good_ostler = {
        "tool_name": "Bash",
        "tool_use_id": "call-ostler-ok",
        "cwd": str(tmp_path),
        "tool_input": {"command": "ostler manual edit login --title Login <<'EOF'\n# Login\nEOF"},
    }
    assert guard.hook_decision(good_ostler) is None
    # Simulate ostler writing a valid canonical manual
    canon_manual = artifacts / "products" / "acme" / "manuals" / "login" / "manual.md"
    canon_manual.parent.mkdir(parents=True, exist_ok=True)
    canon_manual.write_text(
        "---\ntype: manual\n---\n\n# Login\n\n## U0. Sign in\n\n1. Open app.\n",
        encoding="utf-8",
    )
    assert guard.tool_after_decision(good_ostler) is None

    # Shell command that secretly writes a forbidden flat manual via python3 is caught by PostToolUse
    sneaky = {
        "tool_name": "Bash",
        "tool_use_id": "call-sneaky",
        "cwd": str(tmp_path),
        "tool_input": {"command": "python3 -c 'pass'"},
    }
    assert guard.hook_decision(sneaky) is None
    bad_flat = artifacts / "products" / "acme" / "manuals" / "oops.md"
    bad_flat.write_text("# Oops\n", encoding="utf-8")
    after_reason = guard.tool_after_decision(sneaky)
    assert after_reason is not None and "flat manual" in after_reason
    bad_flat.unlink()

    # Shell command that writes a bare U0 into a manual is caught by PostToolUse
    bare_uc = {
        "tool_name": "Bash",
        "tool_use_id": "call-bare-uc",
        "cwd": str(tmp_path),
        "tool_input": {"command": "python3 -c 'pass'"},
    }
    assert guard.hook_decision(bare_uc) is None
    canon_manual.write_text(
        "---\ntype: manual\n---\n\n# Login\n\n## U1. Reset\n\nStarts from U0.\n",
        encoding="utf-8",
    )
    bare_reason = guard.tool_after_decision(bare_uc)
    assert bare_reason is not None and "bare use-case reference `U0`" in bare_reason


def test_ignores_writes_outside_artifacts_dir(guard: Any, artifacts: Path, project: Path) -> None:
    other = project / "docs" / "notes.md"
    assert guard.hook_decision(write(other, "# Outside artifacts\n")) is None
