#!/usr/bin/env python3
"""Show the agent the time since the user's request, at a fixed interval, and make it check its outcome.

The hook reads one PreToolUse call on stdin. It finds the newest request of the session, or
else the first time it saw the session. ``--harness`` says where the session keeps its
requests. In a Claude transcript a request is a human prompt. In a Codex transcript it is a
turn that no other turn started. In an Antigravity transcript it is a step the user wrote. In Copilot's session log under ``$COPILOT_HOME``, else
``~/.copilot``, it is a user message with no other source. In OpenCode's database under
``$XDG_DATA_HOME/opencode``, it is a user message of the root session with a text part
OpenCode did not write itself. Once the interval has
passed since that prompt, and since the last nudge, it blocks one call with a message.
The next call passes. Any failure lets the call through.

State lives in ``$CLOCK_HOOK_STATE_DIR``, else ``~/.local/state/clock-hook``. The interval
is ``$CLOCK_HOOK_MINUTES``, default 45. In a Claude session that loaded pursue-goal, the
message names the newest ``GOAL.md`` the session touched as the purpose self-reflect tests. ``$CLOCK_HOOK_NOW`` overrides the clock in epoch seconds.

That session also runs the goal clock. The hook adds the time between two calls of one request
to the goal's work, in ``goals/`` of the state folder and mirrored in ``.clock.json`` beside
``GOAL.md`` when writable, so the total outlives the session and carries across machines. A line
``Worth: <n> h`` or ``Worth: <n> min`` in ``GOAL.md`` is the work the operator accepts for the
goal. At half the worth and at the whole of it the hook blocks one call with the work so far,
the first and the latest bullet of ``## Figure``, the last bullet of ``## Forecasts`` and the
times the worth was raised, and asks for a new forecast. At twice the worth it refuses every
call but an edit inside the goal folder, until the worth is raised. A goal with no worth shows
its work in the interval message.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import cast

from hookkit.cli import harness as named_harness
from hookkit.goal import GoalTrail, bullets
from hookkit.state import state_dir as kept_state_dir
from hookkit.transcript import entries, is_human_prompt
from hookkit.values import as_list, as_object, parse_json

DEFAULT_MINUTES = 45
MESSAGE = (
    "Clock: {elapsed} since the request ({start}). {goal}Before this call, load root-cause with the "
    "Skill tool. Its purpose is {purpose}. Write the 3-step causal chain for the work in hand: "
    "(1) what you observed, (2) the decision that caused it, and (3) how to prevent it. "
    "Load step-back when the same kind of attempt has repeated, when the next {interval} buy "
    "nothing new toward that purpose, or when a sub-task has outgrown the task it serves. "
    "Load vet-proposal when the work in hand is something the request did not name. "
    "{closing}{churn}{waited}Then retry the call."
)
MESSAGE_INJECT = (
    "Clock: {elapsed} since the request ({start}). {goal}Before your next step, load root-cause. "
    "Its purpose is {purpose}. Write the 3-step causal chain for the work in hand: "
    "(1) what you observed, (2) the decision that caused it, and (3) how to prevent it. "
    "Load step-back when the same kind of attempt has repeated, when the next {interval} buy "
    "nothing new toward that purpose, or when a sub-task has outgrown the task it serves. "
    "Load vet-proposal when the work in hand is something the request did not name. "
    "{closing}{churn}{waited}"
)
CHURN_FAIL_MIN = 2
CHURN_EDIT_MIN = 3
CHURN_LINE = "Churn: {detail}. "
FAIL_MARKER = re.compile(
    r'"is_error"\s*:\s*true|Command exited with code [1-9]|Exit code [1-9]|Traceback \(most recent call last\)|AssertionError|\bFAILED\b|\bpanic:'
)
EDIT_TOOLS = frozenset({
    "Edit", "MultiEdit", "Write", "apply_patch",
    "edit_file", "write_file", "replace_file_content", "multi_replace_file_content", "write_to_file",
})
CLOSING_REQUEST = (
    "Then write one line: continue, cut scope, or stop and report. Stopping with the outcome "
    "delivered and the rest named is a finished turn. "
)
CLOSING_GOAL = (
    "Then write one line: continue, cut scope, or stop on a hard block. Keep working open tracks "
    "unless a hard block requires the operator. "
)
REQUEST_PURPOSE = "the user's request"
GOAL_PURPOSE = "the goal in {path}: its use cases, and the means they must be reached by"
WAIT_FLOOR_S = 120
WAIT_SHARE = 1 / 3
WAITS_SHOWN = 3
INJECT_GAP_CAP = 15 * 60
WAITED = (
    "Waiting: {waited} of the {elapsed} went to {count} tool calls that each took over 2 min. "
    "The longest: {longest}. Before you run one of them again, name the question it answers "
    "and run the narrowest command that answers it. A suite that makes you wait this long is "
    "a defect of its own: record it as a follow-up with its duration. "
)
HALF = 0.5
FULL = 1.0
STOP = 2.0
SHOWN = 160
SLACK = 60.0
WORTH = re.compile(r"^\W*Worth:\W*(\d+(?:\.\d+)?)\s*(h|min)\b", re.MULTILINE)
CHECKPOINT = (
    "Goal clock: {spent} of work on the goal in {path} since {first}, across {sessions}. "
    "Its worth is {worth} and {mark} of it is spent. {figure}{forecast}{raises}"
    "Before this call, add one line under `## Forecasts` in GOAL.md: today's date, the value the "
    "figure will read at {next} of work, and the result that would end this approach. "
    "Work stops at {stop}. Then retry the call."
)
STOPPED = (
    "Goal clock: {spent} of work on the goal in {path}, twice its worth of {worth}. Work on it "
    "stops here. {figure}{forecast}{raises}"
    "Write under `## Open question` in GOAL.md what the work delivered, what remains and the "
    "worth you recommend, then end the turn. Only the operator raises the `Worth:` line. "
    "This call is refused, and so is every call but an edit inside {folder}."
)
STOPPED_INJECT = (
    "Goal clock: {spent} of work on the goal in {path}, twice its worth of {worth}. "
    "{figure}{forecast}{raises}"
    "This message does not block tool calls. Wrap up the current atomic step cleanly, update "
    "status in GOAL.md (and write `## Open question` if only the operator can decide whether to "
    "continue or raise the `Worth:` line)."
)
GOAL_LINE = "The goal in {path} has taken {spent} of work across {sessions}{worth}. {figure}"
NO_FIGURE = (
    "GOAL.md has no `## Figure` section: add one, with a dated bullet per reading of the one "
    "figure the goal is judged by. "
)
AGY_CREATED = re.compile(r"^Created At:\s*(\S+)", re.MULTILINE)
AGY_COMPLETED = re.compile(r"^Completed At:\s*(\S+)", re.MULTILINE)


def call_label(block: dict[str, object]) -> str:
    tool = block.get("name")
    entry = as_object(block.get("input")) or {}
    text = entry.get("command") if tool == "Bash" else entry.get("description")
    label = " ".join(str(text).split())[:80] if text else ""
    return f"`{label}`" if label else str(tool)


def waits(transcript: object, since: float) -> list[tuple[float, str]]:
    started: dict[str, tuple[float, str]] = {}
    found: list[tuple[float, str]] = []
    for _line, entry in entries(transcript):
        stamp = entry.get("timestamp")
        if not isinstance(stamp, str):
            continue
        try:
            at = parse_time(stamp)
        except ValueError:
            continue
        message = as_object(entry.get("message")) or {}
        blocks = message.get("content")
        if at < since or not isinstance(blocks, list):
            continue
        for item in as_list(blocks):
            block = as_object(item) or {}
            if block.get("type") == "tool_use" and isinstance(block.get("id"), str):
                started[cast("str", block["id"])] = (at, call_label(block))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in started:
                begun, label = started.pop(cast("str", block["tool_use_id"]))
                if at - begun >= WAIT_FLOOR_S:
                    found.append((at - begun, label))
    return found

def read_claude(transcript: object) -> tuple[float | None, Path | None]:
    trail = GoalTrail()
    found: float | None = None
    for _line, entry in entries(transcript):
        trail.see(entry)
        stamp = entry.get("timestamp") or entry.get("created_at")
        if is_request(entry) and isinstance(stamp, str):
            try:
                found = parse_time(stamp)
            except ValueError:
                continue
    return found, trail.path


def counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def worth_of(text: str) -> float | None:
    match = WORTH.search(text)
    if not match:
        return None
    return float(match.group(1)) * (3600 if match.group(2) == "h" else 60)


def account(
    goal: Path,
    session: str,
    start: float,
    current: float,
    limit: float | None = None,
    *,
    inject: bool = False,
) -> dict[str, object]:
    text = goal.read_text(encoding="utf-8")
    folder = state_dir() / "goals"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{hashlib.sha256(str(goal).encode()).hexdigest()[:16]}.json"
    portable_path = goal.parent / ".clock.json"
    with open(path.with_suffix(".lock"), "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        local = load(path)
        portable = load(portable_path)
        ticks = {**(as_object(portable.get("ticks")) or {}), **(as_object(local.get("ticks")) or {})}
        last = as_object(ticks.get(session)) or {}
        at = number(last.get("at"))
        spent = max(number(local.get("spent")) or 0.0, number(portable.get("spent")) or 0.0)
        if at is not None and number(last.get("request")) == start and current > at:
            held = number(last.get("limit"))
            delta = current - at
            if held is not None:
                delta = min(delta, held + SLACK)
            elif inject:
                delta = min(delta, INJECT_GAP_CAP)
            spent += delta
        ticks[session] = {"at": current, "request": start, "limit": limit}
        worth = worth_of(text)
        raises = max(int(number(local.get("raises")) or 0), int(number(portable.get("raises")) or 0))
        local_worth = number(local.get("worth"))
        portable_worth = number(portable.get("worth"))
        local_passed = number(local.get("passed")) or 0.0
        portable_passed = number(portable.get("passed")) or 0.0
        if local_worth == worth and portable_worth != worth:
            before, passed = local_worth, local_passed
        elif portable_worth == worth and local_worth != worth:
            before, passed = portable_worth, portable_passed
        else:
            before = local_worth if local_worth is not None else portable_worth
            passed = max(local_passed, portable_passed)
        if worth != before:
            if worth is not None and before is not None and worth > before:
                raises += 1
            share = spent / worth if worth else 0.0
            passed = FULL if share >= FULL else HALF if share >= HALF else 0.0
        due = None
        if worth:
            share = spent / worth
            if share >= STOP:
                if inject:
                    if passed < STOP:
                        due, passed = "stop", STOP
                else:
                    due = "stop"
            elif share >= FULL and passed < FULL:
                due, passed = "all", FULL
            elif share >= HALF and passed < HALF:
                due, passed = "half", HALF
        first_seen = [t for t in (number(local.get("first")), number(portable.get("first"))) if t is not None]
        first = min(first_seen) if first_seen else current
        payload = json.dumps({"goal": str(goal), "first": first, "spent": spent, "ticks": ticks,
                              "worth": worth, "raises": raises, "passed": passed})
        path.write_text(payload, encoding="utf-8")
        try:
            portable_path.write_text(payload, encoding="utf-8")
        except OSError:
            pass
    figures = bullets(text, "Figure")
    forecasts = bullets(text, "Forecasts")
    return {
        "due": due, "spent": spent, "worth": worth, "first": first, "sessions": len(ticks), "raises": raises,
        "figure": f"Figure: first `{figures[0][:SHOWN]}`, latest `{figures[-1][:SHOWN]}`. " if figures else NO_FIGURE,
        "forecast": f"Last forecast: `{forecasts[-1][:SHOWN]}`. " if forecasts else "",
    }


def limit_of(call: dict[str, object]) -> float | None:
    given = as_object(call.get("tool_input")) or {}
    held = number(given.get("timeout"))
    if call.get("tool_name") != "Bash" or held is None or given.get("run_in_background"):
        return None
    return held / 1000


def inside(call: dict[str, object], folder: Path) -> bool:
    target = (as_object(call.get("tool_input")) or {}).get("file_path")
    return isinstance(target, str) and Path(target).resolve().is_relative_to(folder.resolve())


def goal_message(
    goal: Path, call: dict[str, object], work: dict[str, object], *, inject: bool = False
) -> str | None:
    due, worth = work["due"], cast("float", work["worth"])
    if due is None or (due == "stop" and not inject and inside(call, goal.parent)):
        return None
    raises = cast("int", work["raises"])
    shared = {
        "spent": human(cast("float", work["spent"])), "path": goal, "worth": human(worth),
        "figure": work["figure"], "forecast": work["forecast"],
        "raises": f"The worth was raised {counted(raises, 'time')}. " if raises else "",
    }
    if due == "stop":
        return (STOPPED_INJECT if inject else STOPPED).format(folder=goal.parent, **shared)
    return CHECKPOINT.format(
        first=datetime.fromtimestamp(cast("float", work["first"])).strftime("%Y-%m-%d"),
        sessions=counted(cast("int", work["sessions"]), "session"), mark=due,
        next=human(worth if due == "half" else worth * STOP), stop=human(worth * STOP), **shared,
    )


def goal_line(goal: Path, work: dict[str, object]) -> str:
    worth = work["worth"]
    return GOAL_LINE.format(
        path=goal, spent=human(cast("float", work["spent"])),
        sessions=counted(cast("int", work["sessions"]), "session"),
        worth=f", of a worth of {human(cast('float', worth))}" if worth else " and GOAL.md has no `Worth:` line",
        figure=work["figure"] if worth else "",
    )


def agy_call_label(block: dict[str, object]) -> str:
    tool = str(block.get("name") or "")
    args = as_object(block.get("args")) or {}
    raw = args.get("CommandLine") if tool == "run_command" else args.get("toolSummary")
    if isinstance(raw, str):
        try:
            unquoted = parse_json(raw)
            if isinstance(unquoted, str):
                raw = unquoted
        except ValueError:
            pass
        label = " ".join(raw.split())[:80]
        if label:
            return f"`{label}`"
    return tool


def agy_waits(transcript: object, since: float) -> list[tuple[float, str]]:
    pending: list[str] = []
    found: list[tuple[float, str]] = []
    for _line, entry in entries(transcript):
        kind = entry.get("type")
        if kind == "PLANNER_RESPONSE":
            pending = [agy_call_label(item) for item in as_list(entry.get("tool_calls")) if isinstance(item, dict)]
            continue
        if kind != "GENERIC":
            continue
        label = pending.pop(0) if pending else "tool"
        content = entry.get("content")
        if not isinstance(content, str):
            continue
        m_start = AGY_CREATED.search(content[:200])
        m_end = AGY_COMPLETED.search(content[:200])
        if not m_start or not m_end:
            continue
        try:
            begun, ended = parse_time(m_start.group(1)), parse_time(m_end.group(1))
        except ValueError:
            continue
        if begun >= since and ended - begun >= WAIT_FLOOR_S:
            found.append((ended - begun, label))
    return found

def waited_line(transcript: object, since: float, elapsed: float, harness: str = "claude") -> str:
    found = agy_waits(transcript, since) if harness == "antigravity" else waits(transcript, since)
    waited = sum(seconds for seconds, _ in found)
    if not found or waited < elapsed * WAIT_SHARE:
        return ""
    longest = sorted(found, reverse=True)[:WAITS_SHOWN]
    return WAITED.format(
        waited=human(waited),
        elapsed=human(elapsed),
        count=len(found),
        longest=", ".join(f"{human(seconds)} on {label}" for seconds, label in longest),
    )


def state_dir() -> Path:
    return kept_state_dir("CLOCK_HOOK_STATE_DIR", "clock-hook")


def now() -> float:
    override = os.environ.get("CLOCK_HOOK_NOW")
    return float(override) if override else time.time()

def minutes() -> float:
    override = os.environ.get("CLOCK_HOOK_MINUTES")
    return float(override) if override else float(DEFAULT_MINUTES)


def is_codex_request(entry: dict[str, object]) -> bool:
    payload = as_object(entry.get("payload"))
    if entry.get("type") != "event_msg" or payload is None or payload.get("type") != "task_started":
        return False
    attribution = as_object(payload.get("turn_attribution")) or {}
    return attribution.get("parent_turn_id") is None


def is_antigravity_request(entry: dict[str, object]) -> bool:
    return entry.get("source") == "USER_EXPLICIT" and entry.get("type") == "USER_INPUT"


def is_request(entry: dict[str, object]) -> bool:
    return is_human_prompt(entry) or is_codex_request(entry) or is_antigravity_request(entry)


def parse_time(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def request_time(transcript: object) -> float | None:
    if not isinstance(transcript, str) or not transcript:
        return None
    return newest_request(Path(transcript), is_request)


def is_copilot_request(entry: dict[str, object]) -> bool:
    data = as_object(entry.get("data"))
    return entry.get("type") == "user.message" and data is not None and data.get("source") in (None, "user")


def newest_request(path: Path, accepts: Callable[[dict[str, object]], bool]) -> float | None:
    found: float | None = None
    for _line, entry in entries(str(path)):
        stamp = entry.get("timestamp") or entry.get("created_at")
        if accepts(entry) and isinstance(stamp, str):
            try:
                found = parse_time(stamp)
            except ValueError:
                continue
    return found

def copilot_request_time(session: str) -> float | None:
    if clean_name(session) != session:
        return None
    home = os.environ.get("COPILOT_HOME") or str(Path.home() / ".copilot")
    return newest_request(Path(home) / "session-state" / session / "events.jsonl", is_copilot_request)


OPENCODE_ROOT = "select parent_id from session where id = ?"
OPENCODE_REQUEST = """
    select m.time_created from message m
    where m.session_id = ? and json_extract(m.data, '$.role') = 'user' and exists (
        select 1 from part p where p.message_id = m.id
        and json_extract(p.data, '$.type') = 'text'
        and coalesce(json_extract(p.data, '$.synthetic'), 0) = 0
    )
    order by m.time_created desc limit 1
"""


def opencode_request_time(session: str) -> float | None:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    path = Path(base) / "opencode" / "opencode.db"
    if not path.is_file():
        return None
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1) as db:
            seen = {session}
            while True:
                row = db.execute(OPENCODE_ROOT, (session,)).fetchone()
                if not row or not isinstance(row[0], str) or row[0] in seen:
                    break
                session = row[0]
                seen.add(session)
            row = db.execute(OPENCODE_REQUEST, (session,)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] / 1000 if row and isinstance(row[0], (int, float)) else None


def request_time_for(harness: str, call: dict[str, object], session: str) -> float | None:
    if harness == "copilot":
        return copilot_request_time(session)
    if harness == "opencode":
        return opencode_request_time(session)
    return request_time(call.get("transcript_path"))


def clean_name(session: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", session)


def load(path: Path) -> dict[str, object]:
    try:
        return as_object(parse_json(path.read_text(encoding="utf-8"))) or {}
    except (OSError, ValueError):
        return {}


def number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def human(seconds: float) -> str:
    total = int(seconds // 60)
    hours, rest = divmod(total, 60)
    return f"{hours} h {rest} min" if hours else f"{rest} min"


def churn_detail(transcript: object, since: float) -> tuple[bool, str]:
    failures = 0
    edits: dict[str, int] = {}
    for line, entry in entries(transcript):
        stamp = entry.get("timestamp") or entry.get("created_at")
        if isinstance(stamp, str):
            try:
                if parse_time(stamp) < since:
                    continue
            except ValueError:
                pass
        if entry.get("type") != "PLANNER_RESPONSE" and FAIL_MARKER.search(line):
            failures += 1
        blocks: list[dict[str, object]] = []
        if entry.get("type") == "PLANNER_RESPONSE":
            blocks = [item for item in as_list(entry.get("tool_calls")) if isinstance(item, dict)]
        else:
            message = as_object(entry.get("message")) or {}
            blocks = [
                item for item in as_list(message.get("content"))
                if isinstance(item, dict) and item.get("type") == "tool_use"
            ]
        for block in blocks:
            tool = str(block.get("name") or "")
            if tool not in EDIT_TOOLS:
                continue
            args = as_object(block.get("args") or block.get("input")) or {}
            raw = args.get("file_path") or args.get("Path") or args.get("TargetFile")
            if isinstance(raw, str) and raw:
                path = raw.strip('"')
                edits[path] = edits.get(path, 0) + 1
    top_path, top_count = max(edits.items(), key=lambda pair: pair[1], default=("", 0))
    parts: list[str] = []
    if failures >= CHURN_FAIL_MIN:
        parts.append(f"{failures} failing tool outputs")
    if top_count >= CHURN_EDIT_MIN:
        parts.append(f"{top_count} edits to {Path(top_path).name}")
    if not parts:
        return False, ""
    return True, CHURN_LINE.format(detail=", ".join(parts))


def decide(call: dict[str, object], harness: str = "claude", *, inject: bool = False) -> str | None:
    session = call.get("session_id")
    if not isinstance(session, str) or not session:
        return None
    current = now()
    interval = minutes() * 60
    path = state_dir() / f"{clean_name(session)}.json"
    state = load(path)
    goal: Path | None = None
    if harness in ("claude", "antigravity"):
        start, goal = read_claude(call.get("transcript_path"))
    else:
        start = request_time_for(harness, call, session)
    if start is None:
        start = number(state.get("request_ts"))
        if start is None:
            start = current
    work = account(goal, session, start, current, limit_of(call), inject=inject) if goal else None
    if goal and work and (stopped := goal_message(goal, call, work, inject=inject)):
        return stopped
    last = number(state.get("last_nudge"))
    if number(state.get("request_ts")) != start:
        last = None
    elapsed = current - start
    due = elapsed >= interval and (last is None or current - last >= interval)
    churning = False
    churn = ""
    if due and harness in ("claude", "antigravity"):
        churning, churn = churn_detail(call.get("transcript_path"), last if last is not None else start)
    nudge = due and (last is None or harness not in ("claude", "antigravity") or churning)
    if nudge:
        last = current
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"request_ts": start, "last_nudge": last}), encoding="utf-8")
    if not nudge:
        return None
    waited = waited_line(call.get("transcript_path"), start, elapsed, harness) if harness in ("claude", "antigravity") else ""
    template = MESSAGE_INJECT if inject else MESSAGE
    return template.format(
        purpose=GOAL_PURPOSE.format(path=goal) if goal else REQUEST_PURPOSE,
        goal=goal_line(goal, work) if goal and work else "",
        closing=CLOSING_GOAL if goal else CLOSING_REQUEST,
        churn=churn,
        waited=waited,
        elapsed=human(elapsed),
        start=datetime.fromtimestamp(start).strftime("%H:%M"),
        interval=human(interval),
    )


def main(argv: list[str]) -> int:
    inject = "--inject" in argv
    harness = named_harness(argv)
    try:
        call = as_object(parse_json(sys.stdin.read()))
        message = decide(call, harness, inject=inject) if call else None
    except (OSError, ValueError, TypeError, ArithmeticError):
        return 0
    if message:
        if inject:
            print(json.dumps({"systemMessage": message}))
            return 0
        print(message, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
