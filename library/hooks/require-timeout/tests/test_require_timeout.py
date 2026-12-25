"""What the timeout guard lets through, what it learns, and the timeout it fills in.

Every case runs a copy of the script as the harness does, with its cache and its shipped
baseline in its own `tmp_path`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import shlex
import sqlite3
import shutil
import time
from datetime import UTC, datetime

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "require_timeout.py"
parse_json: Callable[[str], object] = json.loads
Done = subprocess.CompletedProcess[str]


@pytest.fixture(autouse=True)
def hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "hook"
    folder.mkdir()
    copy = folder / SCRIPT.name
    _ = shutil.copy(SCRIPT, copy)
    monkeypatch.setattr(sys.modules[__name__], "SCRIPT", copy)
    return folder


@pytest.fixture
def cache(tmp_path: Path) -> Path:
    return tmp_path / "cache" / "require-timeout.json"


def run(cache: Path, command: str | None, timeout: int | None = None, cwd: str = "/repo",
        background: bool = False, mode: str = "default", harness: str | None = None) -> Done:
    tool_input: dict[str, object] = {}
    if command is not None:
        tool_input["command"] = command
    if timeout is not None:
        tool_input["timeout"] = timeout
    if background:
        tool_input["run_in_background"] = True
    call: dict[str, object] = {"tool_name": "Bash", "tool_input": tool_input, "cwd": cwd, "permission_mode": mode}
    environ = dict(os.environ, REQUIRE_TIMEOUT_CACHE=str(cache))
    flags = ["--harness", harness] if harness else []
    return subprocess.run(
        [sys.executable, str(SCRIPT), *flags], input=json.dumps(call), capture_output=True,
        text=True, env=environ, check=False,
    )


def teach(cache: Path, command: str, timeout: int | None = None, cwd: str = "/repo",
          harness: str | None = None) -> None:
    done = run(cache, command, timeout=timeout, cwd=cwd, harness=harness)
    assert (done.returncode, done.stdout) == (0, ""), done.stderr


def output_of(done: Done) -> object:
    assert done.returncode == 0, done.stderr
    return parse_json(done.stdout)


def rewrite(command: str, timeout: int) -> dict[str, object]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": {"command": command, "timeout": timeout},
        }
    }


def wrapped(command: str, seconds: int) -> dict[str, object]:
    program = "timeout" if shutil.which("timeout") else "gtimeout"
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": {"command": f"{program} -k 5 {seconds} bash -c {shlex.quote(command)}"},
        }
    }


def test_a_call_with_no_timeout_and_no_history_defaults_to_three_minutes(cache: Path) -> None:
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 180_000)


def test_opencode_defaults_to_three_minutes_with_no_history(cache: Path) -> None:
    assert output_of(run(cache, "pytest -q", harness="opencode")) == rewrite("pytest -q", 180_000)


def test_opencode_gets_the_learned_timeout_parameter(cache: Path) -> None:
    teach(cache, "pytest -q", 45_000, harness="opencode")
    assert output_of(run(cache, "pytest -q", harness="opencode")) == rewrite("pytest -q", 45_000)


def test_a_harness_without_a_timeout_parameter_defaults_to_three_minutes(cache: Path) -> None:
    assert output_of(run(cache, "pytest -q", harness="copilot")) == wrapped("pytest -q", 180)


def test_a_harness_without_a_timeout_parameter_gets_the_command_wrapped(cache: Path) -> None:
    command = "cd /repo && pytest -q 'a b'"
    teach(cache, command, 30_000)
    assert output_of(run(cache, command, harness="copilot")) == wrapped(command, 30)


def test_a_command_that_times_itself_passes_and_teaches_its_inner_command(cache: Path) -> None:
    teach(cache, "timeout -k 5 2m pytest -q", harness="pi")
    assert output_of(run(cache, "pytest -q", harness="pi")) == wrapped("pytest -q", 120)
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 120_000)


def test_a_shell_wrapped_in_timeout_teaches_its_script(cache: Path) -> None:
    teach(cache, "timeout 45 bash -c 'cd /repo && make all'", harness="copilot")
    assert output_of(run(cache, "cd /repo && make all", harness="copilot")) == wrapped("cd /repo && make all", 45)


@pytest.mark.parametrize("command", [
    "timeout 30 curl -s 'https://x.test/a?b=1&c=2' | jq .",
    "cd /repo && timeout 30 curl -s https://x.test/a",
    "cd /repo && FOO=1 timeout 30 bash -c 'make all' 2>&1 | tail -5",
    "export A=1; timeout 10 make build && timeout 20 make test",
])
def test_a_command_bounded_by_its_own_timeouts_passes(cache: Path, command: str) -> None:
    teach(cache, command, harness="copilot")


@pytest.mark.parametrize("command", [
    "echo hi | make all",
    "cd /repo && make all",
    "timeout 30 curl -s x $(make list)",
])
def test_a_command_with_an_untimed_step_defaults_to_three_minutes(cache: Path, command: str) -> None:
    assert output_of(run(cache, command, harness="copilot")) == wrapped(command, 180)


@pytest.mark.parametrize(("command", "timeout"), [
    ("timeout 30 curl -s https://x.test/a", 35_000),
    ("cd /repo && timeout 30 bash -c 'curl -s x | jq .'", 35_000),
    ("timeout 10 make build && timeout 20 make test", 35_000),
])
def test_claude_gets_the_parameter_from_the_commands_own_timeout(cache: Path, command: str, timeout: int) -> None:
    assert output_of(run(cache, command)) == rewrite(command, timeout)


def test_a_timed_step_teaches_the_command_it_runs(cache: Path) -> None:
    teach(cache, "cd /repo && timeout 30 curl -s https://x.test/a", harness="pi")
    assert output_of(run(cache, "curl -s https://x.test/b")) == rewrite("curl -s https://x.test/b", 30_000)


def test_a_timeout_covering_only_the_first_command_does_not_count(cache: Path) -> None:
    command = "timeout 60 make build && make test"
    assert output_of(run(cache, command, harness="pi")) == wrapped(command, 180)


def test_a_timeout_parameter_is_ignored_where_the_harness_has_none(cache: Path) -> None:
    expected = wrapped("pytest -q", 180)
    expected["hookSpecificOutput"]["updatedInput"]["timeout"] = 90_000
    assert output_of(run(cache, "pytest -q", timeout=90_000, harness="copilot")) == expected


def test_a_learned_timeout_wraps_in_whole_seconds(cache: Path) -> None:
    teach(cache, "pytest -q", 1_500)
    assert output_of(run(cache, "pytest -q", harness="pi")) == wrapped("pytest -q", 2)


def test_a_call_with_a_timeout_passes_untouched(cache: Path) -> None:
    done = run(cache, "pytest -q", timeout=30_000)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def estimate_refusal(done: Done) -> bool:
    output = output_of(done)
    assert isinstance(output, dict)
    decision = output["hookSpecificOutput"]
    reason = decision["permissionDecisionReason"]
    return decision["permissionDecision"] == "deny" and "estimate how long this background command" in reason


@pytest.mark.parametrize("harness", [None, "opencode", "copilot", "antigravity"])
def test_a_background_call_with_no_estimate_is_refused_on_every_harness(cache: Path, harness: str | None) -> None:
    assert estimate_refusal(run(cache, "pytest -q", background=True, harness=harness))


def test_a_timeout_learned_in_the_foreground_does_not_stand_in_for_a_background_estimate(cache: Path) -> None:
    teach(cache, "pytest -q", 45_000)
    assert estimate_refusal(run(cache, "pytest -q", background=True))


def test_a_background_timeout_parameter_bounds_the_command_and_teaches_nothing(cache: Path) -> None:
    expected = wrapped("pytest -q", 1800)
    expected["hookSpecificOutput"]["updatedInput"] |= {"run_in_background": True, "timeout": 1_800_000}
    assert output_of(run(cache, "pytest -q", timeout=1_800_000, background=True)) == expected
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 180_000)


def test_a_background_timeout_parameter_past_two_hours_is_refused(cache: Path) -> None:
    assert limit_refusal(run(cache, "pytest -q", timeout=7_200_001, background=True))


def limit_refusal(done: Done) -> bool:
    output = output_of(done)
    assert isinstance(output, dict)
    decision = output["hookSpecificOutput"]
    return decision["permissionDecision"] == "deny" and "2 hours" in decision["permissionDecisionReason"]


@pytest.mark.parametrize("command", [
    "timeout 3h pytest -q",
    "timeout 90m pytest -q; timeout 31m make check",
    "timeout 3h make check",
])
def test_a_background_call_that_may_run_past_two_hours_is_refused(cache: Path, command: str) -> None:
    assert limit_refusal(run(cache, command, background=True))


@pytest.mark.parametrize("command", ["timeout 2h pytest -q", "timeout 90m pytest -q; timeout 30m make check"])
def test_a_background_call_inside_two_hours_passes_untouched(cache: Path, command: str) -> None:
    done = run(cache, command, background=True)
    assert (done.returncode, done.stdout) == (0, ""), done.stderr


def poll_refusal(done: Done) -> bool:
    output = output_of(done)
    assert isinstance(output, dict)
    decision = output["hookSpecificOutput"]
    return decision["permissionDecision"] == "deny" and "background command polls" in decision["permissionDecisionReason"]


def loop_refusal(done: Done) -> bool:
    output = output_of(done)
    assert isinstance(output, dict)
    decision = output["hookSpecificOutput"]
    return decision["permissionDecision"] == "deny" and "this loop" in decision["permissionDecisionReason"]


@pytest.mark.parametrize("command", [
    "until pgrep -f server; do sleep 5; done",
    "while ! curl -sf localhost:8080; do sleep 2; done && echo up",
    "cd /repo && while true; do make check; sleep 60; done",
    "pgrep -f vite",
    "for f in a b; do until test -e $f; do sleep 1; done; done",
])
def test_a_background_poll_without_a_timeout_is_refused(cache: Path, command: str) -> None:
    assert poll_refusal(run(cache, command, background=True))


@pytest.mark.parametrize("harness", [None, "copilot"])
def test_a_background_poll_is_refused_on_every_harness(cache: Path, harness: str | None) -> None:
    assert poll_refusal(run(cache, "until pgrep x; do sleep 1; done", background=True, harness=harness))


@pytest.mark.parametrize("command", [
    "timeout 1h tail --pid=4242 -f /dev/null",
    "timeout -k 10 90m sh -c 'while read -r name; do make $name; done < names'",
    "cd /repo && FOO=1 timeout 1h bash -c 'cat names | while IFS= read -r n; do make $n; done' && timeout 5m make report",
])
def test_a_background_poll_inside_a_timeout_passes(cache: Path, command: str) -> None:
    done = run(cache, command, background=True)
    assert (done.returncode, done.stdout) == (0, ""), done.stderr


@pytest.mark.parametrize("harness", [None, "copilot", "antigravity"])
@pytest.mark.parametrize("command", [
    "timeout 10m bash -c 'until curl -sf localhost:8080; do sleep 2; done'",
    "timeout 10m bash -c 'while ! curl -sf localhost:8080; do sleep 2; done'",
    "timeout 10m bash -c 'while pgrep -f pytest; do sleep 2; done'",
    "timeout 10m pgrep -f vite",
    "timeout 2h bash -c 'while kill -0 4242; do sleep 5; done'",
    "timeout 90m sh -c 'while true; do make check; sleep 60; done'",
    "cd /repo && FOO=1 timeout 5m bash -c 'sleep 1; until test -e done; do sleep 1; done' && make report",
])
def test_a_background_wait_on_a_condition_is_refused_even_inside_a_timeout(
        cache: Path, command: str, harness: str | None) -> None:
    assert poll_refusal(run(cache, command, background=True, harness=harness))


STUCK = "while pgrep -f 'seed 42' >/dev/null; do sleep 10; done; echo finished"


@pytest.mark.parametrize("command", [
    STUCK,
    "S=/tmp/x; until [ -z \"$(pgrep -f 'replay.py|capture.py')\" ]; do sleep 5; done; cat $S/out",
    "until curl -sf localhost:8080; do sleep 2; done",
    "echo waiting\nuntil test -e done; do sleep 1; done",
    "echo waiting &&\nwhile true; do sleep 1; done",
    "bash -c 'while kill -0 4242; do sleep 1; done'",
])
@pytest.mark.parametrize("harness", [None, "opencode"])
def test_a_foreground_loop_is_refused_when_only_the_parameter_bounds_it(
        cache: Path, command: str, harness: str | None) -> None:
    assert loop_refusal(run(cache, command, timeout=600_000, harness=harness))
    assert loop_refusal(run(cache, command, harness=harness))


@pytest.mark.parametrize("harness", [None, "copilot", "antigravity"])
def test_a_loop_on_pgrep_is_refused_even_inside_a_timeout(cache: Path, harness: str | None) -> None:
    assert loop_refusal(run(cache, f"timeout 590 bash -c {shlex.quote(STUCK)}", timeout=600_000, harness=harness))


@pytest.mark.parametrize("command", [
    "timeout 60 bash -c 'until curl -sf localhost:8080; do sleep 2; done'",
    "cat names | while IFS= read -r name; do echo $name; done",
    "pgrep -fa vite",
    "grep -rn 'until pgrep' src",
    "git commit -F - <<'EOF'\nfix: wait\n\nuntil the pgrep ends\nEOF",
    "git commit -m 'fix: wait\n\nwhile pgrep runs'",
])
def test_a_foreground_call_that_cannot_wait_forever_passes(cache: Path, command: str) -> None:
    done = run(cache, command, timeout=60_000)
    assert (done.returncode, done.stdout) == (0, ""), done.stderr


@pytest.mark.parametrize("command", [
    "timeout 0 bash -c 'until pgrep x; do sleep 1; done'",
    "timeout 60 pgrep x; while true; do sleep 1; done",
    "while read -r name; do make $name; done < names",
])
def test_a_timeout_that_does_not_bound_the_poll_is_refused(cache: Path, command: str) -> None:
    assert poll_refusal(run(cache, command, background=True))


@pytest.mark.parametrize("command", [
    "pytest -q",
    "echo while until pgrep",
    "grep -rn 'while true' src",
    "git log --grep=until",
])
def test_a_background_call_that_only_names_a_poll_word_is_not_refused_as_a_poll(cache: Path, command: str) -> None:
    assert estimate_refusal(run(cache, command, background=True))


def test_the_same_command_gets_its_last_timeout(cache: Path) -> None:
    teach(cache, "pytest -q", 30_000)
    teach(cache, "pytest -q", 90_000)
    assert output_of(run(cache, "pytest   -q")) == rewrite("pytest   -q", 90_000)


def test_a_similar_command_gets_the_largest_recent_timeout_of_its_signature(cache: Path) -> None:
    teach(cache, "cd /repo && uv run pytest -q tests/a.py", 20_000)
    teach(cache, "cd /repo && uv run pytest -q tests/b.py", 60_000)
    teach(cache, "uv run pytest -q tests/c.py 2>&1 | tail -5", 10_000)
    assert output_of(run(cache, "cd /repo && uv run pytest -q tests/d.py")) == rewrite("cd /repo && uv run pytest -q tests/d.py", 60_000)


def test_the_shape_wins_over_the_signature(cache: Path) -> None:
    teach(cache, "pytest -q tests/slow.py", 300_000)
    teach(cache, "cd /r && pytest -q tests/fast.py", 5_000)
    assert output_of(run(cache, "cd /other && pytest -q tests/b.py")) == rewrite("cd /other && pytest -q tests/b.py", 5_000)
    assert output_of(run(cache, "pytest -q tests/b.py -x")) == rewrite("pytest -q tests/b.py -x", 300_000)


def test_a_different_program_is_not_similar(cache: Path) -> None:
    teach(cache, "pytest -q", 30_000)
    assert output_of(run(cache, "npm test")) == rewrite("npm test", 180_000)


def test_history_crosses_working_directories_and_paths(cache: Path) -> None:
    teach(cache, "cd /one && pytest -q tests/a.py", 45_000, cwd="/one")
    command = "cd /two/other && pytest -q tests/b.py"
    assert output_of(run(cache, command, cwd="/two")) == rewrite(command, 45_000)
    assert output_of(run(cache, "pytest -q tests/c.py", cwd="/three")) == rewrite("pytest -q tests/c.py", 45_000)


def test_only_recent_timeouts_count_for_a_signature(cache: Path) -> None:
    teach(cache, "pytest t/x0", 500_000)
    for index in range(1, 6):
        teach(cache, f"pytest t/x{index}", 10_000)
    assert output_of(run(cache, "pytest t/y")) == rewrite("pytest t/y", 10_000)


def test_a_learned_timeout_is_capped(cache: Path) -> None:
    teach(cache, "make all", 9_000_000)
    assert output_of(run(cache, "make all")) == rewrite("make all", 600_000)


def test_an_unparseable_command_still_matches_itself(cache: Path) -> None:
    command = "echo 'unterminated"
    teach(cache, command, 7_000)
    assert output_of(run(cache, command)) == rewrite(command, 7_000)


def test_a_heredoc_commit_learns_its_signature(cache: Path) -> None:
    first = "git commit -F - <<'EOF'\nfeat: one\nEOF"
    second = "git commit -F - <<'EOF'\nfeat: it's two\nEOF"
    teach(cache, first, 15_000)
    assert output_of(run(cache, first)) == rewrite(first, 15_000)
    assert output_of(run(cache, second)) == rewrite(second, 15_000)


def test_auto_mode_gets_the_same_rewrite(cache: Path) -> None:
    teach(cache, "pytest -q", 30_000)
    assert output_of(run(cache, "pytest -q", mode="auto")) == rewrite("pytest -q", 30_000)


def test_a_corrupt_cache_counts_as_empty_and_is_replaced(cache: Path) -> None:
    cache.parent.mkdir(parents=True)
    _ = cache.write_text("{not json", encoding="utf-8")
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 180_000)
    teach(cache, "pytest -q", 30_000)
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 30_000)


def test_an_unwritable_cache_falls_back_to_the_default(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    _ = blocker.write_text("", encoding="utf-8")
    cache = blocker / "require-timeout.json"
    assert run(cache, "pytest -q", timeout=30_000).returncode == 0
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 180_000)


def test_input_that_is_not_a_call_passes(cache: Path) -> None:
    environ = dict(os.environ, REQUIRE_TIMEOUT_CACHE=str(cache))
    for text in ("", "not json", "[]"):
        done = subprocess.run(
            [sys.executable, str(SCRIPT)], input=text, capture_output=True, text=True,
            env=environ, check=False,
        )
        assert done.returncode == 0


def test_a_background_shell_script_that_polls_is_refused(cache: Path) -> None:
    assert poll_refusal(run(cache, "nohup bash -c 'while true; do sleep 1; done'", background=True))


def test_antigravity_defaults_unknown_untimed_command_and_auto_wraps_learned_command(cache: Path) -> None:
    default = output_of(run(cache, "pytest -q", harness="antigravity"))
    assert isinstance(default, dict)
    default_decision = default["hookSpecificOutput"]
    assert default_decision["permissionDecision"] == "allow"
    assert default_decision["updatedInput"]["command"].startswith("timeout -k 5 180 ")
    assert "pytest -q" in default_decision["updatedInput"]["command"]

    teach(cache, "timeout 30 pytest -q", harness="antigravity")
    learned = output_of(run(cache, "pytest -q", harness="antigravity"))
    assert isinstance(learned, dict)
    decision = learned["hookSpecificOutput"]
    assert decision["permissionDecision"] == "allow"
    assert decision["updatedInput"]["command"].startswith("timeout -k 5 30 ")
    assert "pytest -q" in decision["updatedInput"]["command"]


def test_antigravity_refuses_an_unbounded_daemon_and_a_polling_daemon(cache: Path) -> None:
    assert estimate_refusal(run(cache, "npm run dev", background=True, harness="antigravity"))
    assert run(cache, "timeout 1h npm run dev", background=True, harness="antigravity").stdout == ""
    assert poll_refusal(run(cache, "until pgrep x; do sleep 1; done", background=True, harness="antigravity"))


@pytest.mark.parametrize(("command", "timeout"), [
    ("cd /any/new/path && git status", 15_000),
    ("ls /some/dir", 5_000),
    ("echo hi", 5_000),
    ("cat a.txt | grep -n 'x y' | wc -l", 40_000),
    ("git -C /repo log --oneline -3", 15_000),
    ("S=/a/b; cd $S && git add f.py", 30_000),
    ("for f in a b; do cat $f; done", 5_000),
    ("ls /x 2>/dev/null && grep -rn foo src", 35_000),
])
def test_a_well_known_command_gets_its_table_timeout_with_no_history(cache: Path, command: str, timeout: int) -> None:
    assert output_of(run(cache, command)) == rewrite(command, timeout)


def test_a_well_known_command_is_wrapped_where_the_harness_has_no_parameter(cache: Path) -> None:
    assert output_of(run(cache, "cd /x && ls", harness="copilot")) == wrapped("cd /x && ls", 5)


@pytest.mark.parametrize("command", [
    "git commit -m wip",
    "git push origin main",
    "ls && make all",
])
def test_a_command_outside_the_table_with_no_history_defaults_to_three_minutes(cache: Path, command: str) -> None:
    assert output_of(run(cache, command)) == rewrite(command, 180_000)


def test_a_loop_outside_the_table_with_no_history_is_still_refused(cache: Path) -> None:
    assert loop_refusal(run(cache, "while true; do ls; done"))


def test_a_learned_shape_wins_over_the_table(cache: Path) -> None:
    teach(cache, "grep -rn 'a b' /big", 120_000)
    assert output_of(run(cache, "grep -rn 'c d' /other")) == rewrite("grep -rn 'c d' /other", 120_000)


def test_a_cache_an_older_guard_wrote_counts_as_empty(cache: Path) -> None:
    cache.parent.mkdir(parents=True)
    old = {"version": 1, "entries": {"sig\0/repo\0pytest -q": {"timeouts": [30_000], "used": 1.0}}}
    _ = cache.write_text(json.dumps(old), encoding="utf-8")
    assert output_of(run(cache, "pytest -q", cwd="/repo")) == rewrite("pytest -q", 180_000)


def transcript_line(command: str, timeout: int | None, made: str, background: bool = False) -> str:
    tool_input: dict[str, object] = {"command": command}
    if timeout is not None:
        tool_input["timeout"] = timeout
    if background:
        tool_input["run_in_background"] = True
    use = {"type": "tool_use", "id": f"{command}@{made}", "name": "Bash", "input": tool_input}
    return json.dumps({"type": "assistant", "timestamp": made, "message": {"content": [use]}})


def run_seed(cache: Path, home: Path) -> Done:
    environ = dict(os.environ, REQUIRE_TIMEOUT_CACHE=str(cache), HOME=str(home))
    for variable in ("CLAUDE_CONFIG_DIR", "COPILOT_HOME", "XDG_DATA_HOME"):
        _ = environ.pop(variable, None)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--seed"], capture_output=True, text=True, env=environ, check=False,
    )


def seed(cache: Path, home: Path, *lines: str) -> Done:
    projects = home / ".claude" / "projects" / "-repo"
    projects.mkdir(parents=True, exist_ok=True)
    _ = (projects / "session.jsonl").write_text("\n".join(["not json", *lines]) + "\n", encoding="utf-8")
    return run_seed(cache, home)


def stamp(days_ago: float) -> str:
    return datetime.fromtimestamp(time.time() - days_ago * 86400, tz=UTC).isoformat()


def test_a_seed_teaches_the_timeouts_of_past_transcript_calls(cache: Path, tmp_path: Path) -> None:
    done = seed(cache, tmp_path / "home",
                transcript_line("cd /old/repo && uv run pytest -q tests/a.py", 45_000, stamp(2)),
                transcript_line("make serve", 600_000, stamp(1), background=True),
                transcript_line("make release", 90_000, stamp(20)),
                transcript_line("timeout 20 ostler search x", None, stamp(1)))
    assert done.returncode == 0, done.stderr
    command = "cd /new && uv run pytest -q tests/z.py"
    assert output_of(run(cache, command)) == rewrite(command, 45_000)
    assert output_of(run(cache, "ostler search x --kind rule")) == rewrite("ostler search x --kind rule", 20_000)
    assert output_of(run(cache, "make serve")) == rewrite("make serve", 180_000)
    assert output_of(run(cache, "make release")) == rewrite("make release", 180_000)


def test_a_seed_keeps_what_the_guard_learned_since(cache: Path, tmp_path: Path) -> None:
    teach(cache, "pytest -q", 90_000)
    assert seed(cache, tmp_path / "home", transcript_line("pytest -q", 10_000, stamp(1))).returncode == 0
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 90_000)


def test_a_seed_with_no_transcripts_exits_cleanly(cache: Path, tmp_path: Path) -> None:
    done = run_seed(cache, tmp_path / "nobody")
    assert done.returncode == 0, done.stderr


def test_a_seed_deletes_temporary_files_a_cut_write_left(cache: Path, tmp_path: Path) -> None:
    cache.parent.mkdir(parents=True)
    stale = cache.parent / ".require-timeout-abc"
    fresh = cache.parent / ".require-timeout-def"
    _ = stale.write_text("", encoding="utf-8")
    _ = fresh.write_text("", encoding="utf-8")
    os.utime(stale, (time.time() - 7200, time.time() - 7200))
    assert seed(cache, tmp_path / "home").returncode == 0
    assert (stale.exists(), fresh.exists()) == (False, True)


def write_lines(path: Path, *entries: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text("\n".join(json.dumps(entry) for entry in entries) + "\n", encoding="utf-8")


def test_a_seed_reads_copilot_session_events(cache: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    requests = [
        {"toolCallId": "a", "name": "bash", "arguments": {"command": "timeout 30 make check"}},
        {"toolCallId": "b", "name": "bash", "arguments": {"command": "make lint", "timeout": 90_000}},
    ]
    write_lines(home / ".copilot" / "session-state" / "s1" / "events.jsonl",
                {"type": "assistant.message", "timestamp": stamp(1), "data": {"toolRequests": requests}})
    assert run_seed(cache, home).returncode == 0
    assert output_of(run(cache, "make check")) == rewrite("make check", 30_000)
    assert output_of(run(cache, "make lint")) == rewrite("make lint", 180_000)


def test_a_seed_reads_antigravity_transcripts(cache: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    use = {"name": "run_command", "args": {"CommandLine": json.dumps("timeout 40 npm test"), "WaitMsBeforeAsync": "5000"}}
    write_lines(home / ".gemini" / "antigravity-cli" / "brain" / "c1" / ".system_generated" / "logs" / "transcript.jsonl",
                {"step_index": 3, "type": "PLANNER_RESPONSE", "created_at": stamp(1), "tool_calls": [use]})
    assert run_seed(cache, home).returncode == 0
    assert output_of(run(cache, "npm test")) == rewrite("npm test", 40_000)


def test_a_seed_reads_the_newest_opencode_parts(cache: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    folder = home / ".local" / "share" / "opencode"
    folder.mkdir(parents=True)
    with closing(sqlite3.connect(folder / "opencode.db")) as db:
        _ = db.execute("CREATE TABLE session (id TEXT PRIMARY KEY, time_updated INTEGER)")
        _ = db.execute("CREATE TABLE part (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT)")
        _ = db.executemany("INSERT INTO session VALUES (?, ?)", [("s-old", stamp_ms(20)), ("s-new", stamp_ms(1))])
        rows = [
            ("2", "s-new", stamp_ms(1), {"type": "tool", "tool": "bash", "callID": "new", "state": {"input": {"command": "cargo test", "timeout": 120_000}}}),
            ("1", "s-old", stamp_ms(20), {"type": "tool", "tool": "bash", "callID": "old", "state": {"input": {"command": "cargo build", "timeout": 300_000}}}),
            ("3", "s-new", stamp_ms(1), {"type": "text", "text": "done"}),
        ]
        _ = db.executemany("INSERT INTO part VALUES (?, ?, ?, ?)", [(key, session, made, json.dumps(data)) for key, session, made, data in rows])
        db.commit()
    assert run_seed(cache, home).returncode == 0
    assert output_of(run(cache, "cargo test")) == rewrite("cargo test", 120_000)
    assert output_of(run(cache, "cargo build")) == rewrite("cargo build", 180_000)


def stamp_ms(days_ago: float) -> int:
    return int((time.time() - days_ago * 86400) * 1000)


def ship(hook: Path, signatures: dict[str, int]) -> None:
    _ = (hook / "baseline.json").write_text(json.dumps({"signatures": signatures}), encoding="utf-8")


def test_a_shipped_signature_bounds_a_command_no_history_knows(cache: Path, hook: Path) -> None:
    ship(hook, {"cargo test": 120_000})
    assert output_of(run(cache, "cargo test tests/a.rs")) == rewrite("cargo test tests/a.rs", 120_000)
    assert output_of(run(cache, "cargo build")) == rewrite("cargo build", 180_000)


def test_history_wins_over_the_shipped_signature(cache: Path, hook: Path) -> None:
    ship(hook, {"cargo test": 120_000})
    teach(cache, "cargo test tests/b.rs", timeout=30_000)
    assert output_of(run(cache, "cargo test tests/a.rs")) == rewrite("cargo test tests/a.rs", 30_000)


def test_a_shipped_table_that_cannot_be_read_bounds_nothing(cache: Path, hook: Path) -> None:
    _ = (hook / "baseline.json").write_text("{not json", encoding="utf-8")
    assert output_of(run(cache, "cargo test")) == rewrite("cargo test", 180_000)


def test_a_baseline_keeps_installed_programs_run_often_without_excluded_words(tmp_path: Path) -> None:
    home = tmp_path / "home"
    calls = [("git commit", 20_000 + index * 1000, 1) for index in range(10)]
    calls += [("git rebase acme", 60_000, 1)] * 12 + [("frobnicate-zz9 run", 5_000, 1)] * 12
    calls += [("git push", 90_000, 1)] * 9 + [("git fetch", 9_000, 70)] * 12 + [("git log", 50_000, 1)] * 12
    calls += [("docker exec acme-db-1", 30_000, 1)] * 12 + [("python3 -c", 30_000, 1)] * 12
    calls += [("adb -s emulator-5554", 30_000, 1)] * 12
    lines = [transcript_line(command, timeout, stamp(days + index / 1000)) for index, (command, timeout, days) in enumerate(calls)]
    seed_file = home / ".claude" / "projects" / "-repo" / "session.jsonl"
    seed_file.parent.mkdir(parents=True)
    _ = seed_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    names = tmp_path / "names"
    _ = names.write_text("Acme\n", encoding="utf-8")
    out = tmp_path / "baseline.json"
    environ = dict(os.environ, HOME=str(home))
    for variable in ("CLAUDE_CONFIG_DIR", "COPILOT_HOME", "XDG_DATA_HOME"):
        _ = environ.pop(variable, None)
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--baseline", str(out), "--exclude", str(names)],
        capture_output=True, text=True, env=environ, check=False,
    )
    assert done.returncode == 0, done.stderr
    assert parse_json(out.read_text(encoding="utf-8")) == {"signatures": {"git commit": 29_000}}


def test_legacy_v2_json_migrates_to_sqlite(cache: Path) -> None:
    cache.parent.mkdir(parents=True)
    legacy = {
        "version": 2,
        "entries": {
            "shape\0pytest -q": {"timeouts": [42_000], "used": time.time()},
            "sig\0pytest -q": {"timeouts": [35_000], "used": time.time()},
        },
    }
    _ = cache.write_text(json.dumps(legacy), encoding="utf-8")
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 42_000)
    assert cache.with_suffix(".sqlite").is_file()


def test_a_corrupt_sqlite_cache_is_rebuilt(cache: Path) -> None:
    db = cache.with_suffix(".sqlite")
    db.parent.mkdir(parents=True)
    _ = db.write_bytes(b"not a sqlite database")
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 180_000)
    teach(cache, "pytest -q", 30_000)
    assert output_of(run(cache, "pytest -q")) == rewrite("pytest -q", 30_000)
