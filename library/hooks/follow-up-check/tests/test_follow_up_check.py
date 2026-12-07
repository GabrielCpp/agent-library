"""Which closing replies the follow-up check holds open, and which turns it lets end.

Every case runs the script as the harness does, with a transcript in its own `tmp_path`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "follow_up_check.py"


def user(text: str) -> dict[str, object]:
    return {"type": "user", "message": {"role": "user", "content": text}}


def reply(text: str) -> dict[str, object]:
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def skill_load(name: str) -> dict[str, object]:
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": name}}]}}


def run(tmp_path: Path, entries: list[dict[str, object]], **extra: object) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(entry) for entry in entries) + "\n", encoding="utf-8")
    call = {"session_id": "s1", "transcript_path": str(path), "stop_hook_active": False, **extra}
    environ = dict(os.environ)
    environ.pop("FOLLOW_UP_CHECK_OFF", None)
    return subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(call),
                          capture_output=True, text=True, env=environ, check=False)


def held(done: subprocess.CompletedProcess[str]) -> str | None:
    if not done.stdout.strip():
        return None
    decision = json.loads(done.stdout)
    assert decision["decision"] == "block"
    return decision["reason"]


@pytest.mark.parametrize("closing", [
    "Want me to wire the hook into the config too?",
    "Shall I also add tests for the parser?",
    "Would you like me to draft the migration?",
    "I can also rewrite the README if that helps.",
])
def test_an_offer_holds_the_turn(tmp_path: Path, closing: str) -> None:
    reason = held(run(tmp_path, [user("fix it"), reply(f"Fixed the parser.\n\n{closing}")]))
    assert reason is not None
    assert closing[:30] in reason
    assert "Load whole-first" in reason


def test_a_follow_up_holds_the_turn(tmp_path: Path) -> None:
    reason = held(run(tmp_path, [user("fix it"), reply("Fixed.\n\nFollow-up: the cache could move to SQLite.")]))
    assert reason is not None


def test_a_follow_up_naming_a_release_file_holds_the_turn(tmp_path: Path) -> None:
    closing = "Follow-up: change `release.yml` so verify and publish check out the release tags instead of main."
    assert held(run(tmp_path, [user("release it"), reply(f"Done.\n\n{closing}")])) is not None


@pytest.mark.parametrize("status", [
    "Story 3 is past its build and in a follow-up dev turn.",
    "The run has moved to the next step of the gate.",
    "It left the timer out as a follow-up; the plan records why.",
])
def test_a_status_line_that_names_a_follow_up_passes(tmp_path: Path, status: str) -> None:
    assert held(run(tmp_path, [user("status?"), reply(f"Checked the run.\n\n{status}")])) is None


@pytest.mark.parametrize("closing", ["**Next steps:**\n- migrate acme", "- Follow-ups: farrier needs a fix."])
def test_a_proposal_heading_holds_the_turn(tmp_path: Path, closing: str) -> None:
    assert held(run(tmp_path, [user("fix it"), reply(f"Fixed.\n\n{closing}")])) is not None


@pytest.mark.parametrize("closing", [
    "**Follow-up:** the cache could move to SQLite.",
    "**Follow-up**: the cache could move to SQLite.",
    "_Follow-up:_ the cache could move to SQLite.",
    "> Follow-up: the cache could move to SQLite.",
    "1. Follow-up: the cache could move to SQLite.",
    "Follow up: the cache could move to SQLite.",
    "Follow-up (optional): the cache could move to SQLite.",
    "Landed on the branch; follow-up: the cache could move to SQLite.",
    "**Follow-up.** The cache could move to SQLite.",
    "Follow-up. The cache could move to SQLite.",
    "FOLLOW-UP: the cache could move to SQLite.",
    "**FOLLOW-UP.** The cache could move to SQLite.",
    "follow up. the cache could move to SQLite.",
    "NEXT STEPS: migrate acme.",
    "One follow-up: other test files reuse the same ids, so they could fail under load.",
    "Another follow-up: the cache could move to SQLite.",
])
def test_a_follow_up_label_in_any_markup_holds_the_turn(tmp_path: Path, closing: str) -> None:
    assert held(run(tmp_path, [user("fix it"), reply(f"Fixed.\n\n{closing}")])) is not None


def test_a_follow_up_label_quoted_in_code_passes(tmp_path: Path) -> None:
    status = "The check now reads a numbered label, `1. Follow-up:`, and `> Follow-up:` as a proposal."
    assert held(run(tmp_path, [user("fix it"), reply(f"Fixed.\n\n{status}")])) is None


def test_a_follow_up_passes_once_whole_first_loaded(tmp_path: Path) -> None:
    entries = [user("plan"), skill_load("whole-first"), reply("ok"), user("fix it"),
               reply("Fixed.\n\nFollow-up: the cache could move to SQLite.")]
    assert held(run(tmp_path, entries)) is None


def test_a_follow_up_holds_when_whole_first_is_only_a_path_in_a_command(tmp_path: Path) -> None:
    listing = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
               "input": {"command": "wc -l method/whole-first/SKILL.md method/grill/SKILL.md"}}]}}
    output = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result",
              "tool_use_id": "t1", "content": "  185 method/whole-first/SKILL.md"}]}}
    entries = [user("plan"), listing, output, reply("ok"), user("fix it"),
               reply("Fixed.\n\nFollow-up: the cache could move to SQLite.")]
    assert held(run(tmp_path, entries)) is not None


def test_a_follow_up_passes_once_whole_first_read_as_a_file(tmp_path: Path) -> None:
    read = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read",
            "input": {"file_path": "/home/u/.claude/skills/whole-first/SKILL.md"}}]}}
    entries = [user("plan"), read, reply("ok"), user("fix it"),
               reply("Fixed.\n\nFollow-up: the cache could move to SQLite.")]
    assert held(run(tmp_path, entries)) is None


def test_an_offer_holds_even_after_whole_first_loaded(tmp_path: Path) -> None:
    entries = [user("plan"), skill_load("whole-first"), reply("ok"), user("fix it"),
               reply("Fixed.\n\nWant me to add the cache too?")]
    assert held(run(tmp_path, entries)) is not None


def test_an_offer_that_waits_on_a_push_passes(tmp_path: Path) -> None:
    done = run(tmp_path, [user("fix it"), reply("Committed on the branch.\n\nShall I push it?")])
    assert held(done) is None


def test_a_reply_with_no_offer_passes(tmp_path: Path) -> None:
    done = run(tmp_path, [user("fix it"), reply("Fixed the parser. The tests pass.")])
    assert held(done) is None


def test_an_offer_early_in_a_long_reply_passes(tmp_path: Path) -> None:
    body = "Shall I start? I started anyway.\n\n" + "The parser now reads every row.\n" * 40
    assert held(run(tmp_path, [user("fix it"), reply(body)])) is None


def test_a_held_turn_ends_the_second_time(tmp_path: Path) -> None:
    done = run(tmp_path, [user("fix it"), reply("Want me to add tests?")], stop_hook_active=True)
    assert held(done) is None


def test_the_reply_from_the_call_wins_over_the_transcript(tmp_path: Path) -> None:
    done = run(tmp_path, [user("fix it"), reply("Fixed.")], last_assistant_message="Fixed. Want me to add tests?")
    assert held(done) is not None


def test_only_the_reply_after_the_last_prompt_counts(tmp_path: Path) -> None:
    entries = [user("one"), reply("Want me to add tests?"), user("no, fix it"), skill_load("x")]
    assert held(run(tmp_path, entries)) is None


def test_unreadable_input_lets_the_turn_end(tmp_path: Path) -> None:
    done = subprocess.run([sys.executable, str(SCRIPT)], input="not json", capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout) == (0, "")


def test_a_label_quoted_in_code_passes_when_the_closing_window_starts_inside_the_span(tmp_path: Path) -> None:
    quoted = "- **Change:** the label ends in a colon or a period. So `**Follow-up.**`, `Follow-up.` and `Next steps.` count, as before."
    for filler in range(560, 700, 7):
        assert held(run(tmp_path, [user("fix it"), reply(f"Done.\n{quoted}\n{'z' * filler}")])) is None


def agy_user(text: str) -> dict[str, object]:
    return {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": f"<USER_REQUEST>\n{text}\n</USER_REQUEST>"}


def agy_reply(text: str) -> dict[str, object]:
    return {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": text}


def agy_skill_read(path: str) -> dict[str, object]:
    return {"source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": json.dumps(path)}}]}


def test_antigravity_offer_and_follow_up_hold_the_turn(tmp_path: Path) -> None:
    offer = held(run(tmp_path, [agy_user("fix it"), agy_reply("Fixed.\n\nWant me to add tests too?")]))
    assert offer is not None
    assert "Load whole-first" in offer

    follow_up = held(run(tmp_path, [agy_user("fix it"), agy_reply("Fixed.\n\nFollow-up: move cache to SQLite.")]))
    assert follow_up is not None


def test_antigravity_whole_first_read_and_slash_clear_follow_up_not_offer(tmp_path: Path) -> None:
    read_entries = [
        agy_user("plan"),
        agy_skill_read("/home/u/.agents/skills/whole-first/SKILL.md"),
        agy_reply("ok"),
        agy_user("fix it"),
        agy_reply("Fixed.\n\nFollow-up: move cache to SQLite."),
    ]
    assert held(run(tmp_path, read_entries)) is None

    slash_entries = [
        agy_user("/whole-first check it"),
        agy_reply("Fixed.\n\nFollow-up: move cache to SQLite."),
    ]
    assert held(run(tmp_path, slash_entries)) is None

    offer_entries = [
        agy_user("plan"),
        agy_skill_read("/home/u/.agents/skills/whole-first/SKILL.md"),
        agy_user("fix it"),
        agy_reply("Fixed.\n\nShall I add the cache too?"),
    ]
    assert held(run(tmp_path, offer_entries)) is not None


def test_antigravity_only_reply_after_latest_user_input_counts(tmp_path: Path) -> None:
    entries = [agy_user("one"), agy_reply("Want me to add tests?"), agy_user("no, fix it"), agy_reply("Fixed.")]
    assert held(run(tmp_path, entries)) is None
