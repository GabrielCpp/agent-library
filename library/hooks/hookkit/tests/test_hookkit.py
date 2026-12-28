"""What every hook relies on: reading a transcript, finding a pursued goal, answering a Stop call, staging."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from hookkit.cli import answer_stop, harness
from hookkit.goal import GoalTrail, sections
from hookkit.state import state_dir
from hookkit.transcript import entries, is_human_prompt

ROOT = Path(__file__).resolve().parents[1]


def transcript(tmp_path: Path, lines: list[str]) -> str:
    path = tmp_path / "session.jsonl"
    _ = path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def test_entries_skip_side_chains_and_unreadable_lines(tmp_path: Path) -> None:
    path = transcript(tmp_path, [
        json.dumps({"type": "user", "n": 1}),
        "not json",
        json.dumps([1, 2]),
        json.dumps({"type": "assistant", "isSidechain": True}),
        json.dumps({"type": "assistant", "n": 2}),
    ])
    assert [entry.get("n") for _line, entry in entries(path)] == [1, 2]


@pytest.mark.parametrize("transcript_path", [None, "", "/nowhere/session.jsonl"])
def test_entries_of_a_missing_transcript_are_none(transcript_path: object) -> None:
    assert list(entries(transcript_path)) == []


@pytest.mark.parametrize(
    ("entry", "human"),
    [
        ({"type": "user", "message": {"content": "fix it"}}, True),
        ({"type": "user", "message": {"content": [{"type": "text", "text": "fix it"}]}}, True),
        ({"type": "user", "message": {"content": [{"type": "tool_result"}]}}, False),
        ({"type": "user", "message": {"content": []}}, False),
        ({"type": "user", "isMeta": True, "message": {"content": "note"}}, False),
        ({"type": "user", "isCompactSummary": True, "message": {"content": "This session is being continued from a previous conversation."}}, False),
        ({"type": "user", "isVisibleInTranscriptOnly": True, "message": {"content": "summary"}}, False),
        ({"type": "user", "message": {"content": "<task-notification>\n<task-id>a1</task-id>\n<status>completed</status>\n</task-notification>"}}, False),
        ({"type": "user", "message": {"content": "<system-reminder>remember this</system-reminder>"}}, False),
        ({"type": "user", "message": {"content": "<bash-stdout>ok</bash-stdout><bash-stderr></bash-stderr>"}}, False),
        ({"type": "user", "message": {"content": "<local-command-stdout>ok</local-command-stdout>"}}, False),
        ({"type": "user", "message": {"content": "<local-command-caveat>caveat</local-command-caveat>"}}, False),
        ({"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]}}, False),
        ({"type": "user", "message": {"content": "This session is being continued from a previous conversation that ran out of context."}}, False),
        ({"type": "user", "promptSource": "system", "origin": {"kind": "task-notification"}, "message": {"content": 'Background agent "x" was stopped by the user.'}}, False),
        ({"type": "user", "origin": {"kind": "peer", "handback": True}, "message": {"content": "Subagent report."}}, False),
        ({"type": "user", "promptSource": "typed", "origin": {"kind": "human"}, "message": {"content": "fix it"}}, True),
        ({"type": "user", "message": {"content": "<command-name>/pursue-goal</command-name>"}}, True),
        ({"type": "user", "message": {"content": "<command-message>step-back</command-message>"}}, True),
        ({"type": "user", "message": {"content": "<bash-input>git status</bash-input>"}}, True),
        ({"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "fix it"}, True),
        ({"type": "assistant", "message": {"content": "done"}}, False),
    ],
)
def test_a_human_prompt_is_what_a_person_typed(entry: dict[str, object], human: bool) -> None:
    assert is_human_prompt(entry) is human


def test_sections_returns_every_matching_heading_in_order() -> None:
    text = "## Bet\n\nClosed bet.\n\n## Bet (Bet 2)\n\nActive bet.\n\n## Open tracks\n\n- T1\n"
    assert sections(text, "Bet") == ["Closed bet.", "Active bet."]
    assert sections(text, "Missing") == []


def goal_call(path: Path) -> dict[str, object]:
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": str(path)}}]}}


def test_a_goal_counts_once_the_skill_loads_and_its_file_exists(tmp_path: Path) -> None:
    goal = tmp_path / "goal" / "GOAL.md"
    goal.parent.mkdir()
    _ = goal.write_text("# goal\n", encoding="utf-8")
    trail = GoalTrail()
    trail.see(goal_call(goal))
    assert trail.path is None
    trail.see({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "pursue-goal"}}]}})
    assert trail.path == goal


def test_a_typed_goal_command_counts_only_from_the_user(tmp_path: Path) -> None:
    goal = tmp_path / "GOAL.md"
    _ = goal.write_text("# goal\n", encoding="utf-8")
    said = f"<command-name>/pursue-goal</command-name> {goal}"
    quoted = GoalTrail()
    quoted.see({"type": "assistant", "message": {"content": said}})
    typed = GoalTrail()
    typed.see({"type": "user", "message": {"content": said}})
    assert (quoted.path, typed.path) == (None, goal)


def test_a_named_goal_file_that_is_gone_is_no_goal(tmp_path: Path) -> None:
    trail = GoalTrail()
    trail.see({"type": "user", "message": {"content": f"<command-name>/pursue-goal</command-name> {tmp_path}/GOAL.md"}})
    assert trail.pursuing and trail.path is None


def test_antigravity_user_input_and_planner_tool_calls_track_goal(tmp_path: Path) -> None:
    goal = tmp_path / "goal" / "GOAL.md"
    goal.parent.mkdir()
    _ = goal.write_text("# goal\n", encoding="utf-8")

    by_read = GoalTrail()
    by_read.see({
        "type": "PLANNER_RESPONSE",
        "tool_calls": [
            {"name": "read_file", "args": {"Path": json.dumps("/home/u/.gemini/config/skills/pursue-goal/SKILL.md")}},
            {"name": "read_file", "args": {"Path": json.dumps(str(goal))}},
        ],
    })
    assert by_read.path == goal

    by_prompt = GoalTrail()
    by_prompt.see({"type": "USER_INPUT", "content": f"Run /pursue-goal on {goal}"})
    assert by_prompt.path == goal

    plain_read = GoalTrail()
    plain_read.see({
        "type": "PLANNER_RESPONSE",
        "tool_calls": [{"name": "read_file", "args": {"Path": str(goal)}}],
    })
    assert plain_read.path is None


def test_state_dir_follows_its_variable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOOKKIT_TEST_STATE", str(tmp_path))
    assert state_dir("HOOKKIT_TEST_STATE", "kept") == tmp_path
    monkeypatch.delenv("HOOKKIT_TEST_STATE")
    assert state_dir("HOOKKIT_TEST_STATE", "kept") == Path.home() / ".local" / "state" / "kept"


@pytest.mark.parametrize(
    ("argv", "named"),
    [([], "claude"), (["--harness", "codex"], "codex"), (["--harness"], "claude")],
)
def test_harness_defaults_to_claude(argv: list[str], named: str) -> None:
    assert harness(argv) == named


@pytest.mark.parametrize("stdin", ["not json", "[1]", ""])
def test_a_stop_call_it_cannot_read_lets_the_turn_end(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stdin: str
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    assert answer_stop(lambda _call: {"decision": "block"}) == 0
    assert capsys.readouterr().out == ""


def test_a_stop_call_prints_the_verdict(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"session_id": "s"}'))
    assert answer_stop(lambda call: {"decision": "block", "reason": str(call["session_id"])}) == 0
    assert json.loads(capsys.readouterr().out) == {"decision": "block", "reason": "s"}


def test_stage_copies_the_package_beside_a_hook(tmp_path: Path) -> None:
    done = subprocess.run([sys.executable, str(ROOT / "stage.py"), str(tmp_path)], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    staged = sorted(p.name for p in (tmp_path / "hookkit").iterdir())
    assert "__pycache__" not in staged and "transcript.py" in staged
    probe = subprocess.run(
        [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import hookkit.goal; print(hookkit.goal.__file__)", str(tmp_path)],
        capture_output=True, text=True, check=False,
    )
    assert probe.stdout.startswith(str(tmp_path)), probe.stderr
