"""When the clock hook stays quiet, when it blocks a call, and what resets it.

Every case runs the script as the harness does, with its state in its own `tmp_path`.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "clock.py"
START = 1_800_000_000
MIN = 60


def stamp(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(epoch: float, content: object = "do the thing", **extra: object) -> dict[str, object]:
    return {"type": "user", "timestamp": stamp(epoch), "message": {"role": "user", "content": content}, **extra}


def write(path: Path, entries: list[dict[str, object]]) -> Path:
    path.write_text("\n".join(json.dumps(entry) for entry in entries) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def transcript(tmp_path: Path) -> Path:
    return write(tmp_path / "t.jsonl", [user(START)])


def run(tmp_path: Path, at: float, transcript: Path | None, session: str = "s1",
        stdin: str | None = None, harness: str | None = None,
        inject: bool = False) -> subprocess.CompletedProcess[str]:
    call = {"session_id": session, "tool_name": "Bash", "transcript_path": str(transcript) if transcript else None}
    environ = dict(os.environ, CLOCK_HOOK_STATE_DIR=str(tmp_path / "state"), CLOCK_HOOK_NOW=str(at),
                   COPILOT_HOME=str(tmp_path / "copilot"), XDG_DATA_HOME=str(tmp_path / "data"))
    environ.pop("CLOCK_HOOK_MINUTES", None)
    flags = ["--harness", harness] if harness else []
    if inject:
        flags.append("--inject")
    return subprocess.run(
        [sys.executable, str(SCRIPT), *flags], input=json.dumps(call) if stdin is None else stdin,
        capture_output=True, text=True, env=environ, check=False,
    )


def test_under_the_interval_passes(tmp_path: Path, transcript: Path) -> None:
    done = run(tmp_path, START + 44 * MIN, transcript)
    assert (done.returncode, done.stderr) == (0, "")


def test_past_the_interval_blocks_with_the_elapsed_time(tmp_path: Path, transcript: Path) -> None:
    done = run(tmp_path, START + 90 * MIN, transcript)
    assert done.returncode == 2
    assert done.stderr.startswith("Clock: 1 h 30 min since the request (")
    assert "when the next 45 min buy nothing new" in done.stderr


def test_the_nudge_routes_to_the_judging_skills(tmp_path: Path, transcript: Path) -> None:
    done = run(tmp_path, START + 50 * MIN, transcript)
    assert done.returncode == 2
    assert "load root-cause with the Skill tool. Its purpose is the user's request." in done.stderr
    assert "Write the 3-step causal chain for the work in hand:" in done.stderr
    assert "Load step-back when the same kind of attempt has repeated" in done.stderr
    assert "Load vet-proposal when the work in hand is something the request did not name" in done.stderr
    assert done.stderr.rstrip().endswith("Then retry the call.")


def test_minutes_only_when_under_an_hour(tmp_path: Path, transcript: Path) -> None:
    done = run(tmp_path, START + 50 * MIN, transcript)
    assert done.returncode == 2
    assert "Clock: 50 min since the request" in done.stderr


def test_the_call_after_a_nudge_passes(tmp_path: Path, transcript: Path) -> None:
    assert run(tmp_path, START + 50 * MIN, transcript).returncode == 2
    assert run(tmp_path, START + 50 * MIN + 1, transcript).returncode == 0


def test_another_interval_later_blocks_again_on_churn(tmp_path: Path, transcript: Path) -> None:
    assert run(tmp_path, START + 50 * MIN, transcript).returncode == 2
    write(transcript, [
        user(START),
        {"type": "user", "timestamp": stamp(START + 60 * MIN), "message": {"content": [{"type": "tool_result", "is_error": True, "content": "boom"}]}},
        {"type": "user", "timestamp": stamp(START + 70 * MIN), "message": {"content": [{"type": "tool_result", "is_error": True, "content": "boom"}]}},
    ])
    assert run(tmp_path, START + 94 * MIN, transcript).returncode == 0
    done = run(tmp_path, START + 96 * MIN, transcript)
    assert done.returncode == 2
    assert "Churn: 2 failing tool outputs." in done.stderr


def test_no_repeat_nudge_without_churn(tmp_path: Path, transcript: Path) -> None:
    assert run(tmp_path, START + 50 * MIN, transcript).returncode == 2
    assert run(tmp_path, START + 96 * MIN, transcript).returncode == 0


def test_a_new_human_prompt_resets(tmp_path: Path, transcript: Path) -> None:
    assert run(tmp_path, START + 50 * MIN, transcript).returncode == 2
    later = START + 100 * MIN
    write(transcript, [user(START), user(later - 10 * MIN)])
    assert run(tmp_path, later, transcript).returncode == 0
    assert run(tmp_path, later + 40 * MIN, transcript).returncode == 2


def test_tool_results_and_meta_entries_are_not_the_request(tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", [
        user(START),
        user(START + 40 * MIN, [{"type": "tool_result", "content": "ok"}]),
        user(START + 41 * MIN, "meta", isMeta=True),
    ])
    done = run(tmp_path, START + 50 * MIN, path)
    assert done.returncode == 2
    assert "Clock: 50 min" in done.stderr


def test_a_human_prompt_given_as_text_blocks_counts(tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", [user(START), user(START + 40 * MIN, [{"type": "text", "text": "hi"}])])
    assert run(tmp_path, START + 50 * MIN, path).returncode == 0


def test_a_missing_transcript_falls_back_to_first_seen(tmp_path: Path) -> None:
    missing = tmp_path / "none.jsonl"
    assert run(tmp_path, START, missing).returncode == 0
    assert run(tmp_path, START + 44 * MIN, missing).returncode == 0
    done = run(tmp_path, START + 46 * MIN, missing)
    assert done.returncode == 2
    assert "Clock: 46 min" in done.stderr


@pytest.mark.parametrize("stdin", ["", "not json", "[1]", '{"session_id": 5}'])
def test_garbage_input_passes(tmp_path: Path, stdin: str) -> None:
    done = run(tmp_path, START + 90 * MIN, None, stdin=stdin)
    assert (done.returncode, done.stderr) == (0, "")


def codex_turn(epoch: float, parent: str | None = None) -> dict[str, object]:
    attribution = {"turn_id": f"t{epoch}", "turn_trigger": "exec", "parent_turn_id": parent}
    return {"timestamp": stamp(epoch), "type": "event_msg", "payload": {"type": "task_started", "turn_attribution": attribution}}


def codex_prompt(epoch: float) -> dict[str, object]:
    content = [{"type": "input_text", "text": "do the thing"}]
    return {"timestamp": stamp(epoch), "type": "response_item", "payload": {"type": "message", "role": "user", "content": content}}


def test_a_codex_turn_start_is_the_request(tmp_path: Path) -> None:
    log = write(tmp_path / "rollout.jsonl", [
        codex_turn(START), codex_prompt(START),
        codex_turn(START + 60 * MIN), codex_prompt(START + 60 * MIN),
        codex_prompt(START + 100 * MIN),
    ])
    assert run(tmp_path, START + 104 * MIN, log).returncode == 0
    done = run(tmp_path, START + 106 * MIN, log)
    assert done.returncode == 2
    assert "Clock: 46 min since the request" in done.stderr


def test_a_codex_turn_a_parent_turn_started_is_not_the_request(tmp_path: Path) -> None:
    log = write(tmp_path / "rollout.jsonl", [codex_turn(START), codex_turn(START + 40 * MIN, parent="t0")])
    assert run(tmp_path, START + 50 * MIN, log).returncode == 2


def agy_step(epoch: float, source: str, kind: str) -> dict[str, object]:
    created = datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"step_index": 0, "source": source, "type": kind, "status": "DONE", "created_at": created}


def test_an_antigravity_user_step_is_the_request(tmp_path: Path) -> None:
    log = write(tmp_path / "transcript_full.jsonl", [
        agy_step(START, "USER_EXPLICIT", "USER_INPUT"),
        agy_step(START + 60 * MIN, "USER_EXPLICIT", "USER_INPUT"),
        agy_step(START + 100 * MIN, "SYSTEM", "SYSTEM_MESSAGE"),
        agy_step(START + 101 * MIN, "MODEL", "PLANNER_RESPONSE"),
    ])
    assert run(tmp_path, START + 104 * MIN, log, harness="antigravity").returncode == 0
    done = run(tmp_path, START + 106 * MIN, log, harness="antigravity")
    assert done.returncode == 2
    assert "Clock: 46 min since the request" in done.stderr


def copilot_message(epoch: float, source: str | None = None) -> dict[str, object]:
    data: dict[str, object] = {"content": "do the thing"}
    if source:
        data["source"] = source
    return {"type": "user.message", "timestamp": stamp(epoch), "data": data}


def copilot_log(tmp_path: Path, session: str, entries: list[dict[str, object]]) -> None:
    folder = tmp_path / "copilot" / "session-state" / session
    folder.mkdir(parents=True)
    write(folder / "events.jsonl", entries)


def test_a_copilot_user_message_is_the_request(tmp_path: Path) -> None:
    copilot_log(tmp_path, "c1", [
        copilot_message(START), copilot_message(START + 60 * MIN),
        copilot_message(START + 100 * MIN, source="autopilot"),
        copilot_message(START + 101 * MIN, source="agent-7"),
    ])
    assert run(tmp_path, START + 104 * MIN, None, session="c1", harness="copilot").returncode == 0
    done = run(tmp_path, START + 106 * MIN, None, session="c1", harness="copilot")
    assert done.returncode == 2
    assert "Clock: 46 min since the request" in done.stderr


def opencode_db(tmp_path: Path) -> sqlite3.Connection:
    folder = tmp_path / "data" / "opencode"
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "opencode.db")
    db.executescript(
        "create table if not exists session (id text primary key, parent_id text);"
        "create table if not exists message (id text primary key, session_id text, time_created integer, data text);"
        "create table if not exists part (id text primary key, message_id text, session_id text, data text);"
    )
    return db


def opencode_message(db: sqlite3.Connection, session: str, epoch: float, role: str = "user",
                     parts: list[dict[str, object]] | None = None) -> None:
    mid = f"m{db.execute('select count(*) from message').fetchone()[0]}"
    db.execute("insert into message values (?, ?, ?, ?)", (mid, session, int(epoch * 1000), json.dumps({"role": role})))
    for index, part in enumerate(parts if parts is not None else [{"type": "text", "text": "do"}]):
        db.execute("insert into part values (?, ?, ?, ?)", (f"{mid}p{index}", mid, session, json.dumps(part)))
    db.commit()


def test_an_opencode_user_text_is_the_request(tmp_path: Path) -> None:
    db = opencode_db(tmp_path)
    db.execute("insert into session values ('root', null), ('child', 'root')")
    opencode_message(db, "root", START)
    opencode_message(db, "root", START + 60 * MIN)
    opencode_message(db, "root", START + 61 * MIN, role="assistant")
    opencode_message(db, "root", START + 100 * MIN, parts=[{"type": "compaction"}])
    opencode_message(db, "root", START + 101 * MIN, parts=[{"type": "text", "text": "Continue", "synthetic": True}])
    opencode_message(db, "child", START + 102 * MIN)
    assert run(tmp_path, START + 104 * MIN, None, session="child", harness="opencode").returncode == 0
    done = run(tmp_path, START + 106 * MIN, None, session="child", harness="opencode")
    assert done.returncode == 2
    assert "Clock: 46 min since the request" in done.stderr


def test_a_missing_harness_store_falls_back_to_first_seen(tmp_path: Path) -> None:
    for harness in ("copilot", "opencode"):
        session = f"none-{harness}"
        assert run(tmp_path, START, None, session=session, harness=harness).returncode == 0
        assert run(tmp_path, START + 50 * MIN, None, session=session, harness=harness).returncode == 2


def tool_use(epoch: float, ident: str, command: str) -> dict[str, object]:
    block = {"type": "tool_use", "id": ident, "name": "Bash", "input": {"command": command}}
    return {"type": "assistant", "timestamp": stamp(epoch), "message": {"role": "assistant", "content": [block]}}


def tool_result(epoch: float, ident: str) -> dict[str, object]:
    return user(epoch, [{"type": "tool_result", "tool_use_id": ident, "content": "ok"}])


def test_long_waits_past_a_third_are_named_with_the_longest(tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", [
        user(START),
        tool_use(START + 1 * MIN, "a", "cargo test --workspace"), tool_result(START + 21 * MIN, "a"),
        tool_use(START + 22 * MIN, "b", "cargo test -p app --test screens"), tool_result(START + 40 * MIN, "b"),
        tool_use(START + 41 * MIN, "c", "git status"), tool_result(START + 41 * MIN + 5, "c"),
    ])
    done = run(tmp_path, START + 60 * MIN, path)
    assert done.returncode == 2
    assert "Waiting: 38 min of the 1 h 0 min went to 2 tool calls that each took over 2 min." in done.stderr
    assert "The longest: 20 min on `cargo test --workspace`, 18 min on `cargo test -p app --test screens`." in done.stderr
    assert "git status" not in done.stderr
    assert done.stderr.rstrip().endswith("Then retry the call.")


def test_short_waits_add_no_line(tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", [
        user(START),
        tool_use(START + 1 * MIN, "a", "cargo test"), tool_result(START + 11 * MIN, "a"),
    ])
    done = run(tmp_path, START + 60 * MIN, path)
    assert done.returncode == 2
    assert "Waiting:" not in done.stderr


def test_waits_before_the_request_do_not_count(tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", [
        tool_use(START - 40 * MIN, "a", "cargo test"), tool_result(START - 1 * MIN, "a"),
        user(START),
    ])
    done = run(tmp_path, START + 60 * MIN, path)
    assert done.returncode == 2
    assert "Waiting:" not in done.stderr


def agy_planner_tools(epoch: float, calls: list[dict[str, object]]) -> dict[str, object]:
    created = datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": created, "tool_calls": calls}


def agy_generic(created: float, completed: float) -> dict[str, object]:
    start_s = datetime.fromtimestamp(created, UTC).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    end_s = datetime.fromtimestamp(completed, UTC).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    return {
        "source": "MODEL",
        "type": "GENERIC",
        "created_at": datetime.fromtimestamp(created, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "content": f"Created At: {start_s}\nCompleted At: {end_s}\nCommand exited with code 0.\n",
    }


def test_antigravity_long_waits_past_a_third_are_named_with_the_longest(tmp_path: Path) -> None:
    path = write(tmp_path / "transcript.jsonl", [
        agy_step(START, "USER_EXPLICIT", "USER_INPUT"),
        agy_planner_tools(START + 1 * MIN, [
            {"name": "run_command", "args": {"CommandLine": json.dumps("cargo test --workspace")}},
            {"name": "run_command", "args": {"CommandLine": json.dumps("git status")}},
        ]),
        agy_generic(START + 1 * MIN, START + 25 * MIN),
        agy_generic(START + 1 * MIN, START + 1 * MIN + 5),
    ])
    done = run(tmp_path, START + 60 * MIN, path, harness="antigravity")
    assert done.returncode == 2
    assert "Waiting: 24 min of the 1 h 0 min went to 1 tool calls that each took over 2 min." in done.stderr
    assert "The longest: 24 min on `cargo test --workspace`." in done.stderr
    assert "git status" not in done.stderr


def test_antigravity_waits_before_latest_request_do_not_count(tmp_path: Path) -> None:
    path = write(tmp_path / "transcript.jsonl", [
        agy_step(START - 50 * MIN, "USER_EXPLICIT", "USER_INPUT"),
        agy_planner_tools(START - 40 * MIN, [{"name": "run_command", "args": {"CommandLine": json.dumps("cargo test")}}]),
        agy_generic(START - 40 * MIN, START - 5 * MIN),
        agy_step(START, "USER_EXPLICIT", "USER_INPUT"),
    ])
    done = run(tmp_path, START + 60 * MIN, path, harness="antigravity")
    assert done.returncode == 2
    assert "Waiting:" not in done.stderr


def skill_use(name: str, at: float) -> dict[str, object]:
    return {"type": "assistant", "timestamp": stamp(at),
            "message": {"content": [{"type": "tool_use", "id": f"k{at}", "name": "Skill", "input": {"skill": name}}]}}


def touch(path: str, at: float) -> dict[str, object]:
    return {"type": "assistant", "timestamp": stamp(at),
            "message": {"content": [{"type": "tool_use", "id": f"w{at}", "name": "Write", "input": {"file_path": path}}]}}


def test_a_pursued_goal_becomes_the_purpose(tmp_path: Path) -> None:
    goal = tmp_path / "notes" / "GOAL.md"
    goal.parent.mkdir()
    goal.write_text("# Goal\n", encoding="utf-8")
    path = write(tmp_path / "t.jsonl", [user(START), skill_use("pursue-goal", START + MIN), touch(str(goal), START + 2 * MIN)])
    done = run(tmp_path, START + 50 * MIN, path)
    assert done.returncode == 2
    assert f"Its purpose is the goal in {goal}: its use cases, and the means they must be reached by." in done.stderr


def test_a_goal_file_without_pursue_goal_leaves_the_request_as_purpose(tmp_path: Path) -> None:
    goal = tmp_path / "GOAL.md"
    goal.write_text("# Goal\n", encoding="utf-8")
    path = write(tmp_path / "t.jsonl", [user(START), touch(str(goal), START + MIN)])
    done = run(tmp_path, START + 50 * MIN, path)
    assert "Its purpose is the user's request." in done.stderr


def test_a_typed_pursue_goal_command_and_a_goal_in_a_prompt_set_the_purpose(tmp_path: Path) -> None:
    goal = tmp_path / "GOAL.md"
    goal.write_text("# Goal\n", encoding="utf-8")
    path = write(tmp_path / "t.jsonl", [user(START - MIN, "<command-name>/pursue-goal</command-name>"),
                                        user(START, f"Work until {goal} goals is reached")])
    done = run(tmp_path, START + 50 * MIN, path)
    assert f"Its purpose is the goal in {goal}:" in done.stderr


def goal_session(tmp_path: Path, name: str, body: str, at: float = START) -> tuple[Path, Path]:
    goal = tmp_path / "notes" / "GOAL.md"
    goal.parent.mkdir(exist_ok=True)
    goal.write_text(body, encoding="utf-8")
    path = write(tmp_path / f"{name}.jsonl", [user(at), skill_use("pursue-goal", at + 1), touch(str(goal), at + 2)])
    return goal, path


def edit(tmp_path: Path, at: float, transcript: Path, target: Path, session: str = "s1") -> subprocess.CompletedProcess[str]:
    call = {"session_id": session, "tool_name": "Edit", "transcript_path": str(transcript), "tool_input": {"file_path": str(target)}}
    return run(tmp_path, at, transcript, session=session, stdin=json.dumps(call))


WORTH_2H = "# Goal\n\nWorth: 2 h\n"


def test_goal_work_adds_up_across_sessions_and_blocks_at_half_the_worth(tmp_path: Path) -> None:
    _goal, first = goal_session(tmp_path, "a", WORTH_2H)
    assert run(tmp_path, START + MIN, first, session="s1").returncode == 0
    assert run(tmp_path, START + 31 * MIN, first, session="s1").returncode == 0
    day = 24 * 60 * MIN
    goal, second = goal_session(tmp_path, "b", WORTH_2H, at=START + day)
    assert run(tmp_path, START + day + MIN, second, session="s2").returncode == 0
    done = run(tmp_path, START + day + 32 * MIN, second, session="s2")
    assert done.returncode == 2
    assert done.stderr.startswith(f"Goal clock: 1 h 1 min of work on the goal in {goal} since ")
    assert "across 2 sessions. Its worth is 2 h 0 min and half of it is spent." in done.stderr
    assert "the value the figure will read at 2 h 0 min of work" in done.stderr
    assert "Work stops at 4 h 0 min." in done.stderr
    assert done.stderr.rstrip().endswith("Then retry the call.")
    assert run(tmp_path, START + day + 33 * MIN, second, session="s2").returncode == 0


def test_time_between_two_requests_is_not_goal_work(tmp_path: Path) -> None:
    goal, path = goal_session(tmp_path, "a", WORTH_2H)
    assert run(tmp_path, START + MIN, path).returncode == 0
    later = START + 600 * MIN
    write(path, [user(START), skill_use("pursue-goal", START + 1), touch(str(goal), START + 2), user(later)])
    assert run(tmp_path, later + MIN, path).returncode == 0
    assert run(tmp_path, later + 40 * MIN, path).returncode == 0


def test_a_checkpoint_shows_the_figure_and_the_last_forecast(tmp_path: Path) -> None:
    body = (WORTH_2H + "\n## Figure\n\n- 2026-12-07: 0 of 40 wins\n- 2026-12-09: 0 of 60 wins\n- 2026-12-11: 0 of 89 wins\n"
            "\n## Forecasts\n\n- 2026-12-09: 5 wins by 2 h, stop under 2\n- 2026-12-10: 3 wins by 2 h, stop at 0\n")
    _goal, path = goal_session(tmp_path, "a", body)
    assert run(tmp_path, START + MIN, path).returncode == 0
    assert run(tmp_path, START + 40 * MIN, path).returncode == 0
    write(path, [*[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()], user(START + 41 * MIN, [{"type": "tool_result", "content": "ok"}])])
    done = run(tmp_path, START + 62 * MIN, path)
    assert done.returncode == 2
    assert "Figure: first `2026-12-07: 0 of 40 wins`, latest `2026-12-11: 0 of 89 wins`. " in done.stderr
    assert "Last forecast: `2026-12-10: 3 wins by 2 h, stop at 0`. " in done.stderr


def test_a_goal_without_a_figure_is_asked_for_one(tmp_path: Path) -> None:
    _goal, path = goal_session(tmp_path, "a", "Worth: 60 min\n")
    assert run(tmp_path, START + MIN, path).returncode == 0
    done = run(tmp_path, START + 32 * MIN, path)
    assert done.returncode == 2
    assert "GOAL.md has no `## Figure` section" in done.stderr


def test_the_full_worth_is_a_second_checkpoint(tmp_path: Path) -> None:
    _goal, path = goal_session(tmp_path, "a", "Worth: 60 min\n")
    assert run(tmp_path, START + MIN, path).returncode == 0
    assert run(tmp_path, START + 32 * MIN, path).returncode == 2
    assert run(tmp_path, START + 33 * MIN, path).returncode == 0
    write(path, [*[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()], user(START + 34 * MIN, [{"type": "tool_result", "content": "ok"}])])
    done = run(tmp_path, START + 62 * MIN, path)
    assert done.returncode == 2
    assert "Its worth is 1 h 0 min and all of it is spent." in done.stderr
    assert "the value the figure will read at 2 h 0 min of work" in done.stderr


def spend(tmp_path: Path, path: Path, minutes: int) -> None:
    state = tmp_path / "state" / "goals"
    assert run(tmp_path, START + MIN, path).returncode == 0
    for record in state.glob("*.json"):
        kept = json.loads(record.read_text(encoding="utf-8"))
        kept["spent"] = minutes * MIN
        kept["passed"] = 1.0
        record.write_text(json.dumps(kept), encoding="utf-8")


def test_past_twice_the_worth_every_call_is_refused_but_an_edit_of_the_goal_folder(tmp_path: Path) -> None:
    goal, path = goal_session(tmp_path, "a", "Worth: 60 min\n")
    spend(tmp_path, path, 121)
    done = run(tmp_path, START + 2 * MIN, path)
    assert done.returncode == 2
    assert done.stderr.startswith(f"Goal clock: 2 h 2 min of work on the goal in {goal}, twice its worth of 1 h 0 min.")
    assert "Write under `## Open question` in GOAL.md" in done.stderr
    assert "Only the operator raises the `Worth:` line." in done.stderr
    assert run(tmp_path, START + 3 * MIN, path).returncode == 2
    assert edit(tmp_path, START + 4 * MIN, path, goal).returncode == 0
    assert edit(tmp_path, START + 5 * MIN, path, tmp_path / "code.py").returncode == 2


def test_a_raised_worth_lets_work_go_on_and_is_counted(tmp_path: Path) -> None:
    goal, path = goal_session(tmp_path, "a", "Worth: 60 min\n")
    spend(tmp_path, path, 121)
    assert run(tmp_path, START + 2 * MIN, path).returncode == 2
    goal.write_text("Worth: 3 h\n", encoding="utf-8")
    assert run(tmp_path, START + 3 * MIN, path).returncode == 0
    for record in (tmp_path / "state" / "goals").glob("*.json"):
        kept = json.loads(record.read_text(encoding="utf-8"))
        kept["spent"] = 181 * MIN
        record.write_text(json.dumps(kept), encoding="utf-8")
    done = run(tmp_path, START + 4 * MIN, path)
    assert done.returncode == 2
    assert "Its worth is 3 h 0 min and all of it is spent." in done.stderr
    assert "The worth was raised 1 time. " in done.stderr


def test_a_goal_without_a_worth_shows_its_work_in_the_session_nudge(tmp_path: Path) -> None:
    goal, path = goal_session(tmp_path, "a", "# Goal\n")
    assert run(tmp_path, START + MIN, path).returncode == 0
    done = run(tmp_path, START + 50 * MIN, path)
    assert done.returncode == 2
    assert done.stderr.startswith("Clock: 50 min since the request (")
    assert f"The goal in {goal} has taken 49 min of work across 1 session and GOAL.md has no `Worth:` line. " in done.stderr


def shell(tmp_path: Path, at: float, transcript: Path, seconds: int | None) -> subprocess.CompletedProcess[str]:
    given = {"command": "true"} if seconds is None else {"command": "true", "timeout": seconds * 1000}
    call = {"session_id": "s1", "tool_name": "Bash", "transcript_path": str(transcript), "tool_input": given}
    return run(tmp_path, at, transcript, stdin=json.dumps(call))


def test_a_shell_call_held_past_its_timeout_counts_for_its_timeout_and_no_more(tmp_path: Path) -> None:
    goal, path = goal_session(tmp_path, "a", "# Goal\n")
    assert shell(tmp_path, START + MIN, path, seconds=120).returncode == 0
    done = shell(tmp_path, START + 8 * 60 * MIN, path, seconds=120)
    assert f"The goal in {goal} has taken 3 min of work across 1 session" in done.stderr


def test_a_call_with_no_timeout_counts_for_the_whole_wait(tmp_path: Path) -> None:
    goal, path = goal_session(tmp_path, "a", "# Goal\n")
    assert shell(tmp_path, START + MIN, path, seconds=None).returncode == 0
    done = shell(tmp_path, START + 50 * MIN, path, seconds=None)
    assert f"The goal in {goal} has taken 49 min of work across 1 session" in done.stderr


def agy_goal_session(tmp_path: Path, body: str) -> tuple[Path, Path]:
    goal = tmp_path / "notes" / "GOAL.md"
    goal.parent.mkdir(exist_ok=True)
    goal.write_text(body, encoding="utf-8")
    entries = [
        {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": stamp(START), "content": "pursue it"},
        {
            "type": "PLANNER_RESPONSE",
            "created_at": stamp(START + 1),
            "tool_calls": [
                {"name": "read_file", "args": {"Path": json.dumps("/home/u/.gemini/config/skills/pursue-goal/SKILL.md")}},
                {"name": "read_file", "args": {"Path": json.dumps(str(goal))}},
            ],
        },
    ]
    return goal, write(tmp_path / "agy.jsonl", entries)


def test_inject_mode_returns_json_on_stdout_with_goal_closing(tmp_path: Path) -> None:
    goal, path = agy_goal_session(tmp_path, "# Goal\n")
    done = run(tmp_path, START + 50 * MIN, path, harness="antigravity", inject=True)
    assert done.returncode == 0 and done.stderr == ""
    message = json.loads(done.stdout)["systemMessage"]
    assert f"Its purpose is the goal in {goal}:" in message
    assert "Keep working open tracks unless a hard block requires the operator." in message
    assert "Stopping with the outcome delivered" not in message


def test_inject_mode_caps_idle_gaps_and_warns_once_at_twice_worth(tmp_path: Path) -> None:
    goal, path = agy_goal_session(tmp_path, "Worth: 30 min\n")
    assert run(tmp_path, START + MIN, path, harness="antigravity", inject=True).returncode == 0
    capped = run(tmp_path, START + 4 * 60 * MIN, path, harness="antigravity", inject=True)
    assert capped.returncode == 0
    first_msg = json.loads(capped.stdout)["systemMessage"]
    assert "15 min of work" in first_msg and "half of it is spent" in first_msg

    spend(tmp_path, path, 61)
    warn = run(tmp_path, START + 4 * 60 * MIN + MIN, path, harness="antigravity", inject=True)
    assert warn.returncode == 0
    warn_msg = json.loads(warn.stdout)["systemMessage"]
    assert "twice its worth" in warn_msg and "does not block tool calls" in warn_msg

    after = run(tmp_path, START + 4 * 60 * MIN + 2 * MIN, path, harness="antigravity", inject=True)
    assert after.returncode == 0
    assert "twice its worth" not in after.stdout

    quiet = run(tmp_path, START + 4 * 60 * MIN + 3 * MIN, path, harness="antigravity", inject=True)
    assert (quiet.returncode, quiet.stdout, quiet.stderr) == (0, "", "")


def test_compactions_and_task_notifications_do_not_reset_nudge_or_drop_goal_spend(tmp_path: Path) -> None:
    goal, path = goal_session(tmp_path, "a", "Worth: 2 h\n")
    assert run(tmp_path, START + MIN, path).returncode == 0
    write(path, [
        user(START),
        skill_use("pursue-goal", START + 1),
        touch(str(goal), START + 2),
        user(START + 15 * MIN, "<task-notification>\n<task-id>a1</task-id>\n<status>completed</status>\n</task-notification>"),
        user(START + 30 * MIN, "This session is being continued from a previous conversation.", isCompactSummary=True, isVisibleInTranscriptOnly=True),
        user(START + 40 * MIN, [{"type": "text", "text": "[Request interrupted by user for tool use]"}]),
    ])
    # 50 min after original request: nudge MUST fire (not reset by synthetic entries)
    # and goal spend MUST include the full 49 min across compactions/notifications.
    nudge = run(tmp_path, START + 50 * MIN, path)
    assert nudge.returncode == 2
    assert "Clock: 50 min since the request" in nudge.stderr
    assert "has taken 49 min of work" in nudge.stderr
    # 62 min after request (61 min of goal work): half-worth checkpoint MUST fire.
    half = run(tmp_path, START + 62 * MIN, path)
    assert half.returncode == 2
    assert "Goal clock: 1 h 1 min of work" in half.stderr
    assert "half of it is spent" in half.stderr


def test_goal_spend_carries_across_machines_via_goal_folder_ledger(tmp_path: Path) -> None:
    machine_a = tmp_path / "machine_a"
    machine_b = tmp_path / "machine_b"
    machine_a.mkdir()
    machine_b.mkdir()
    goal_dir = tmp_path / "synced_notes" / "my-goal"
    goal_dir.mkdir(parents=True)
    goal = goal_dir / "GOAL.md"
    goal.write_text("Worth: 2 h\n", encoding="utf-8")

    # Machine A logs 40 min of work in session s1.
    t_a = write(machine_a / "a.jsonl", [user(START), skill_use("pursue-goal", START + 1), touch(str(goal), START + 2)])
    assert run(machine_a, START + MIN, t_a, session="s1").returncode == 0
    assert run(machine_a, START + 41 * MIN, t_a, session="s1").returncode == 0
    assert (goal_dir / ".clock.json").is_file()

    # Copy goal folder to a different path to simulate a second machine with fresh state dir and different absolute path.
    moved_dir = machine_b / "other_mount" / "my-goal"
    moved_dir.mkdir(parents=True)
    for item in goal_dir.iterdir():
        (moved_dir / item.name).write_bytes(item.read_bytes())
    moved_goal = moved_dir / "GOAL.md"

    day = 24 * 60 * MIN
    t_b = write(machine_b / "b.jsonl", [user(START + day), skill_use("pursue-goal", START + day + 1), touch(str(moved_goal), START + day + 2)])
    assert run(machine_b, START + day + MIN, t_b, session="s2").returncode == 0
    # 21 more min on Machine B -> total 61 min -> half of 2 h worth MUST fire!
    done = run(machine_b, START + day + 22 * MIN, t_b, session="s2")
    assert done.returncode == 2
    assert "Goal clock: 1 h 1 min of work" in done.stderr
    assert "across 2 sessions" in done.stderr
    assert "half of it is spent" in done.stderr


def test_read_only_goal_folder_still_tracks_spend_locally(tmp_path: Path) -> None:
    goal, path = goal_session(tmp_path, "a", "Worth: 2 h\n")
    goal.parent.chmod(0o555)
    try:
        assert run(tmp_path, START + MIN, path).returncode == 0
        done = run(tmp_path, START + 62 * MIN, path)
        assert done.returncode == 2
        assert "Goal clock: 1 h 1 min of work" in done.stderr
    finally:
        goal.parent.chmod(0o755)
