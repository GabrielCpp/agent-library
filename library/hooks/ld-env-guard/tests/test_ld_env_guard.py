from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "ld_env_guard.py"


def verdict(tool: str, tool_input: dict[str, object]) -> str:
    call = {"tool_name": tool, "tool_input": tool_input}
    done = subprocess.run(
        [sys.executable, "-I", str(SCRIPT)], input=json.dumps(call), capture_output=True, text=True, check=True
    )
    return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] if done.stdout else "pass"


@pytest.mark.parametrize(
    ("tool", "tool_input", "expected"),
    [
        ("mcp__launchdarkly__get-flag", {"environmentKey": "production"}, "pass"),
        ("mcp__launchdarkly__search-flag-evaluations", {}, "pass"),
        ("mcp__launchdarkly__toggle-flag", {"environmentKey": "test"}, "pass"),
        ("mcp__launchdarkly__toggle-flag", {"environmentKey": "dev"}, "pass"),
        ("mcp__launchdarkly__toggle-flag", {"environmentKey": "production"}, "deny"),
        ("mcp__launchdarkly__toggle-flag", {"flagKey": "f"}, "deny"),
        ("mcp__launchdarkly__update-flag-targeting", {"environments": ["test", "production"]}, "deny"),
        ("mcp__launchdarkly__update-flag-targeting", {"environments": ["test"]}, "pass"),
        ("mcp__launchdarkly__copy-flag-config", {"source": "production", "target": "test"}, "deny"),
        ("mcp__launchdarkly__archive-flag", {"environmentKey": "test"}, "deny"),
        ("mcp__launchdarkly__apply-approval-request", {"environmentKey": "test"}, "deny"),
        ("mcp__playwright__browser_click", {}, "pass"),
        ("Bash", {"command": "ls"}, "pass"),
    ],
)
def test_the_guard_lets_through_only_reads_and_test_environment_edits(tool: str, tool_input: dict[str, object], expected: str) -> None:
    assert verdict(tool, tool_input) == expected
