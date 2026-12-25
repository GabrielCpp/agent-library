"""When the goal-steer hook holds a turn open, and when it lets the turn end.

Every case runs the script as the harness does, with a goal folder and a transcript in its own `tmp_path`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "goal_steer.py"


def user(text: str) -> dict[str, object]:
    return {"type": "user", "message": {"role": "user", "content": text}}


def result(text: str) -> dict[str, object]:
    return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": text}]}}


def tool(name: str, given: dict[str, object]) -> dict[str, object]:
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t", "name": name, "input": given}]}}


def folder(tmp_path: Path, goal: str = "# Goal\n", tracks: str = "## Bet\n\nThe planner as built.\n- `Tracks: 1 of 4`\n\n## Open tracks\n\n- T1. Build the thing\n") -> Path:
    notes = tmp_path / "notes"
    notes.mkdir(exist_ok=True)
    (notes / "GOAL.md").write_text(goal, encoding="utf-8")
    (notes / "TRACKS.md").write_text(tracks, encoding="utf-8")
    return notes / "GOAL.md"


def pursuing(goal: Path, *extra: dict[str, object]) -> list[dict[str, object]]:
    return [user("pursue it"), tool("Skill", {"skill": "pursue-goal"}), tool("Read", {"file_path": str(goal)}), *extra]


def run(
    tmp_path: Path,
    entries: list[dict[str, object]],
    call_extra: dict[str, object] | None = None,
    **environ_extra: str,
) -> dict[str, object] | None:
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(entry) for entry in entries) + "\n", encoding="utf-8")
    call: dict[str, object] = {"session_id": "s1", "transcript_path": str(path), "stop_hook_active": False}
    if call_extra:
        call.update(call_extra)
    environ = {key: value for key, value in os.environ.items() if key != "GOAL_STEER_OFF"}
    environ.update(GOAL_STEER_STATE_DIR=str(tmp_path / "state"), **environ_extra)
    done = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(call),
                          capture_output=True, text=True, env=environ, check=False)
    assert done.returncode == 0
    return json.loads(done.stdout) if done.stdout.strip() else None


def test_an_open_track_holds_the_turn_and_names_it(tmp_path: Path) -> None:
    held = run(tmp_path, pursuing(folder(tmp_path)))
    assert held is not None and held["decision"] == "block"
    assert 'top open track is: "T1. Build the thing"' in held["reason"]


def test_a_session_that_never_loaded_pursue_goal_ends(tmp_path: Path) -> None:
    goal = folder(tmp_path)
    assert run(tmp_path, [user("hi"), tool("Read", {"file_path": str(goal)})]) is None


def test_a_met_goal_ends(tmp_path: Path) -> None:
    assert run(tmp_path, pursuing(folder(tmp_path, goal="# Goal\n\n## Met\n\nThe operator: done.\n"))) is None


def test_an_open_question_ends(tmp_path: Path) -> None:
    goal = folder(tmp_path, goal="# Goal\n\n## Open question\n\nFork: copy or own planner?\n\n## Readings\n")
    assert run(tmp_path, pursuing(goal)) is None


def test_an_empty_open_question_section_still_holds(tmp_path: Path) -> None:
    goal = folder(tmp_path, goal="# Goal\n\n## Open question\n\n## Readings\n")
    assert run(tmp_path, pursuing(goal)) is not None


def test_running_background_work_ends(tmp_path: Path) -> None:
    launched = result("Command running in background with ID: b9abc. Output is being written to: x")
    assert run(tmp_path, pursuing(folder(tmp_path), launched)) is None


def test_a_launch_phrase_quoted_inside_other_output_is_not_a_launch(tmp_path: Path) -> None:
    quoted = result("grep found: Command running in background with ID: b6")
    assert run(tmp_path, pursuing(folder(tmp_path), quoted)) is not None


def test_an_agent_resumed_after_its_notification_runs_again(tmp_path: Path) -> None:
    launched = result("Async agent launched successfully. agentId: a1b2c3 (internal ID)")
    ended = user("<task-notification>\n<task-id>a1b2c3</task-id>\n<status>completed</status>\n</task-notification>")
    resumed = result('{"success":true,"message":"Resuming agent a1b2c3","resumedAgentId":"a1b2c3"}')
    assert run(tmp_path, pursuing(folder(tmp_path), launched, ended, resumed)) is None


def test_an_agent_waiting_on_its_own_background_work_still_runs(tmp_path: Path) -> None:
    launched = result("Async agent launched successfully. agentId: a1b2c3 (internal ID)")
    waiting = user("<task-notification>\n<task-id>a1b2c3</task-id>\n<status>completed</status>\n"
                   "<summary>Agent \"x\" is waiting on its own background work</summary>\n</task-notification>")
    assert run(tmp_path, pursuing(folder(tmp_path), launched, waiting)) is None


def test_finished_background_work_holds_again(tmp_path: Path) -> None:
    launched = result("Async agent launched successfully. agentId: a1b2c3 (internal ID)")
    ended = user("<task-notification>\n<task-id>a1b2c3</task-id>\n<status>completed</status>\n</task-notification>")
    assert run(tmp_path, pursuing(folder(tmp_path), launched, ended)) is not None


def test_a_notification_stored_as_a_queue_entry_ends_the_task(tmp_path: Path) -> None:
    launched = result("Command running in background with ID: b9abc.")
    queued = {"type": "queue-operation", "operation": "enqueue",
              "content": "<task-notification>\n<task-id>b9abc</task-id>\n<status>failed</status>\n</task-notification>"}
    assert run(tmp_path, pursuing(folder(tmp_path), launched, queued)) is not None


def test_a_typed_command_and_a_goal_named_in_a_prompt_start_steering(tmp_path: Path) -> None:
    goal = folder(tmp_path)
    entries = [user("<command-name>/pursue-goal</command-name>"), user(f"Work until {goal} goals is reached")]
    assert run(tmp_path, entries) is not None


def test_a_stopped_background_task_holds_again(tmp_path: Path) -> None:
    launched = result("Command running in background with ID: b9abc.")
    stopped = result('{"message":"Successfully stopped task: b9abc (sleep)"}')
    assert run(tmp_path, pursuing(folder(tmp_path), launched, stopped)) is not None


def test_a_bet_with_no_open_track_asks_for_tracks_or_its_end(tmp_path: Path) -> None:
    held = run(tmp_path, pursuing(folder(tmp_path, tracks="## Bet\n\nThe planner.\nTracks: 0 of 3\n\n## Spent bets\n\n- The copy\n")))
    assert held is not None
    assert "has no open track" in held["reason"] and "step-back" in held["reason"]


def test_a_missing_bet_holds_the_turn_and_names_no_track(tmp_path: Path) -> None:
    held = run(tmp_path, pursuing(folder(tmp_path, tracks="## Open tracks\n\n- T1. Build the thing\n")))
    assert held is not None
    assert "has no `## Bet`" in held["reason"] and "T1" not in held["reason"]


def test_an_empty_bet_section_counts_as_missing(tmp_path: Path) -> None:
    held = run(tmp_path, pursuing(folder(tmp_path, tracks="## Bet\n\n## Open tracks\n\n- T1. Build the thing\n")))
    assert held is not None and "has no `## Bet`" in held["reason"]


def test_a_bet_that_used_its_tracks_holds_the_turn_and_names_no_track(tmp_path: Path) -> None:
    tracks = "## Bet\n\nThe planner.\n- Tracks: 4 of 4\n\n## Open tracks\n\n- T5. One more rule\n"
    held = run(tmp_path, pursuing(folder(tmp_path, tracks=tracks)))
    assert held is not None
    assert "used its tracks (4 of 4)" in held["reason"] and "T5" not in held["reason"]


def test_the_third_stop_with_the_folder_unchanged_ends(tmp_path: Path) -> None:
    entries = pursuing(folder(tmp_path))
    assert run(tmp_path, entries) is not None
    assert run(tmp_path, entries) is not None
    assert run(tmp_path, entries) is None


def test_a_changed_folder_resets_the_limit(tmp_path: Path) -> None:
    goal = folder(tmp_path)
    entries = pursuing(goal)
    run(tmp_path, entries)
    run(tmp_path, entries)
    (goal.parent / "TRIED.md").write_text("- T0 ended\n", encoding="utf-8")
    assert run(tmp_path, entries) is not None


def test_the_off_switch_ends(tmp_path: Path) -> None:
    assert run(tmp_path, pursuing(folder(tmp_path)), GOAL_STEER_OFF="1") is None


def test_antigravity_transcript_holds_open_track(tmp_path: Path) -> None:
    goal = folder(tmp_path)
    entries = [
        {
            "type": "PLANNER_RESPONSE",
            "tool_calls": [
                {"name": "read_file", "args": {"Path": json.dumps("/home/u/.gemini/config/skills/pursue-goal/SKILL.md")}},
                {"name": "read_file", "args": {"Path": json.dumps(str(goal))}},
            ],
        }
    ]
    held = run(tmp_path, entries, call_extra={"aborted": False, "fully_idle": True})
    assert held is not None and held["decision"] == "block"
    assert 'top open track is: "T1. Build the thing"' in held["reason"]


def test_aborted_stop_and_not_fully_idle_end(tmp_path: Path) -> None:
    entries = pursuing(folder(tmp_path))
    assert run(tmp_path, entries, call_extra={"aborted": True}) is None
    assert run(tmp_path, entries, call_extra={"fully_idle": False}) is None


def test_ready_for_review_ends_when_non_empty_and_holds_when_empty(tmp_path: Path) -> None:
    ready = folder(tmp_path, goal="# Goal\n\n## Ready for review\n\nAll use cases verified.\n")
    assert run(tmp_path, pursuing(ready)) is None
    empty = folder(tmp_path, goal="# Goal\n\n## Ready for review\n\n## Readings\n")
    assert run(tmp_path, pursuing(empty)) is not None


def test_delivery_mode_skips_bet_and_steers_or_asks_for_ready_for_review(tmp_path: Path) -> None:
    goal = folder(tmp_path, goal="# Goal\n\nMode: delivery\n", tracks="## Open tracks\n\n- S1. Build harness\n")
    held = run(tmp_path, pursuing(goal))
    assert held is not None and 'top open track is: "S1. Build harness"' in held["reason"]
    (goal.parent / "TRACKS.md").write_text("## Open tracks\n", encoding="utf-8")
    done = run(tmp_path, pursuing(goal))
    assert done is not None and "Ready for review" in done["reason"]


def test_placeholder_open_question_still_holds_while_real_question_ends(tmp_path: Path) -> None:
    for body in ("None.", "N/A", "-", "None (cleared)"):
        sub = tmp_path / body.replace("/", "_").replace(" ", "_")
        sub.mkdir()
        goal = folder(sub, goal=f"# Goal\n\n## Open question\n\n{body}\n")
        assert run(sub, pursuing(goal)) is not None, body
    for body in ("None of the approaches work — should we fork?", "- Fork: copy or own planner?"):
        sub = tmp_path / ("real_" + str(abs(hash(body))))
        sub.mkdir()
        goal = folder(sub, goal=f"# Goal\n\n## Open question\n\n{body}\n")
        assert run(sub, pursuing(goal)) is None, body


def test_unchecked_or_placeholder_ready_for_review_still_holds(tmp_path: Path) -> None:
    for name, body in (
        ("all_unchecked", "- [ ] Screen passes\n- [ ] Held-out passes\n"),
        ("mixed", "- [x] Screen passes\n- [ ] Held-out passes\n"),
        ("placeholder", "None.\n"),
    ):
        sub = tmp_path / name
        sub.mkdir()
        goal = folder(sub, goal=f"# Goal\n\n## Ready for review\n\n{body}")
        assert run(sub, pursuing(goal)) is not None, name
    done_dir = tmp_path / "all_checked"
    done_dir.mkdir()
    goal = folder(done_dir, goal="# Goal\n\n## Ready for review\n\n- [x] Screen passes\n- [x] Held-out passes\n")
    assert run(done_dir, pursuing(goal)) is None


def test_placeholder_bet_returns_no_bet(tmp_path: Path) -> None:
    tracks = "## Bet\n\nNone (Bet 3 closed 2026-12-20).\n\n## Open tracks\n"
    held = run(tmp_path, pursuing(folder(tmp_path, tracks=tracks)))
    assert held is not None and "has no `## Bet`" in held["reason"]
    assert "without pausing for operator approval" in held["reason"]


def test_placeholder_open_track_is_ignored(tmp_path: Path) -> None:
    tracks = "## Bet\n\nThe planner.\n- Tracks: 0 of 3\n\n## Open tracks\n\n- None.\n"
    held = run(tmp_path, pursuing(folder(tmp_path, tracks=tracks)))
    assert held is not None and "has no open track" in held["reason"]


def test_no_bet_routes_post_bet_pivots_through_mechanism_search_and_checker(tmp_path: Path) -> None:
    held = run(tmp_path, pursuing(folder(tmp_path, tracks="## Open tracks\n")))
    assert held is not None
    reason = held["reason"]
    for phrase in ("mechanism-search.md", "Ground:", "Changes:", "fresh-context checker"):
        assert phrase in reason


def test_bets_md_change_resets_stale_limit(tmp_path: Path) -> None:
    goal = folder(tmp_path)
    entries = pursuing(goal)
    run(tmp_path, entries)
    run(tmp_path, entries)
    (goal.parent / "BETS.md").write_text("# Bets\n\n- Bet 1 ended.\n", encoding="utf-8")
    assert run(tmp_path, entries) is not None


def rung(tmp_path: Path, check: str) -> dict[str, object]:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "rungs.toml").write_text(f'[[rung]]\nholds = "It grows alone"\ncheck = "{check}"\n', encoding="utf-8")
    return {"cwd": str(repo)}


def test_a_rung_that_does_not_hold_comes_before_the_open_track(tmp_path: Path) -> None:
    held = run(tmp_path, pursuing(folder(tmp_path)), rung(tmp_path, "echo hero 3 died; false"), RUNGS_STATE_DIR=str(tmp_path / "rungs"))
    assert held is not None and "It grows alone" in held["reason"] and "hero 3 died" in held["reason"]
    assert "Build the thing" not in held["reason"]


def test_a_rung_that_does_not_hold_outranks_ready_for_review(tmp_path: Path) -> None:
    goal = folder(tmp_path, goal="# Goal\n\n## Ready for review\n\nAll done.\n")
    assert run(tmp_path, pursuing(goal), rung(tmp_path, "false"), RUNGS_STATE_DIR=str(tmp_path / "rungs")) is not None


def test_a_rung_that_holds_leaves_the_track_steering_alone(tmp_path: Path) -> None:
    held = run(tmp_path, pursuing(folder(tmp_path)), rung(tmp_path, "true"), RUNGS_STATE_DIR=str(tmp_path / "rungs"))
    assert held is not None and "Build the thing" in held["reason"]
