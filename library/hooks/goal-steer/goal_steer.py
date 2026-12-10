#!/usr/bin/env python3
"""Hold a turn open while a pursued goal has work left that the agent may do alone.

The hook reads one Stop call on stdin. It is active in a session that loaded the pursue-goal
skill or ran it as a command, and it reads the goal folder of the newest ``GOAL.md`` a tool call
or a prompt of the session named. A background task counts as running from its launch result
until its notification or its stop result, wherever the harness stores them. It decides
from the folder's files, never from the reply:

- ``GOAL.md`` has a ``## Met`` section: the operator said the goal is met, so the turn ends.
- ``GOAL.md`` has a non-empty ``## Open question`` section: the run waits on the operator.
- A background shell or agent the session started has not finished: the run waits on it.
- ``TRACKS.md`` lists a track under ``## Open tracks``: the turn holds, naming the top track.
- Otherwise every route is spent or untracked: the turn holds, asking for a new route or a question.

The third stop in a row with the goal folder unchanged ends the turn, so a run that cannot act
is never trapped. State lives in
``$GOAL_STEER_STATE_DIR``, else ``~/.local/state/goal-steer``. ``GOAL_STEER_OFF=1`` disables the
hook. Any failure lets the turn end.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from hookkit.cli import answer_stop
from hookkit.goal import GoalTrail
from hookkit.state import state_dir as kept_state_dir
from hookkit.transcript import entries
from hookkit.values import as_list, as_object, parse_json

LAUNCHED = re.compile(r"(?:running in background with ID: |agentId: |\"resumedAgentId\":\")([A-Za-z0-9]+)")
ENDED = re.compile(
    r"<task-id>([A-Za-z0-9]+)</task-id>(?:(?!</task-notification>).){0,2000}?<status>(?:completed|failed|killed|stopped)</status>"
    r"(?!(?:(?!</summary>).){0,400}waiting on its own background work)"
    r"|Successfully stopped task: ([A-Za-z0-9]+)",
    re.DOTALL,
)
LAUNCH_OPENINGS = ("Command running in background with ID:", "Async agent launched successfully",
                   '{"success":true,"message":"Resuming agent')
STALE_LIMIT = 3
FILES = ("GOAL.md", "TRACKS.md", "TRIED.md", "PROFILE.md")
WORK_TRACK = (
    "The goal in {goal} is not met and its top open track is: \"{track}\". Work it now. "
    "Before you start, check it against the means in GOAL.md: a track that reaches the use cases "
    "by another means is a fork, so write it under `## Open question` in GOAL.md with both shapes "
    "and your recommendation, and take the next open track. When the track ends, move it to "
    "TRIED.md with its result."
)
NO_TRACK = (
    "The goal in {goal} is not met and TRACKS.md has no open track. Load step-back on the goal "
    "folder, then brainstorm a new route that reaches the use cases by the means GOAL.md names, "
    "and list its tracks under `## Open tracks`. If every route left needs the operator's choice, "
    "write it under `## Open question` in GOAL.md with a recommendation, then end the turn."
)


def state_dir() -> Path:
    return kept_state_dir("GOAL_STEER_STATE_DIR", "goal-steer")


def launched(blocks: object) -> list[str]:
    found: list[str] = []
    for item in as_list(blocks):
        block = as_object(item) or {}
        if block.get("type") != "tool_result":
            continue
        content = block.get("content")
        parts = as_list(content) if isinstance(content, list) else [content]
        text = "\n".join(str((as_object(part) or {}).get("text", part)) for part in parts)
        if text.startswith(LAUNCH_OPENINGS) and (match := LAUNCHED.search(text)):
            found.append(match.group(1))
    return found


def read_transcript(transcript: object) -> tuple[Path | None, set[str]]:
    trail = GoalTrail()
    running: set[str] = set()
    for line, entry in entries(transcript):
        kind = entry.get("type")
        if kind != "assistant":
            for task, stopped in ENDED.findall(line):
                running.discard(task or stopped)
        if kind == "user":
            message = as_object(entry.get("message")) or {}
            running.update(launched(message.get("content")))
        if kind == "user" or kind == "assistant":
            trail.see(entry)
    return trail.path, running

def section(text: str, heading: str) -> str | None:
    match = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    return match.group(1).strip() if match else None


def top_track(tracks: Path) -> str | None:
    try:
        body = section(tracks.read_text(encoding="utf-8"), "Open tracks")
    except OSError:
        return None
    for line in (body or "").splitlines():
        item = re.match(r"\s*(?:[-*]|\d+[.)])\s+(.*\S)", line)
        if item:
            return item.group(1)[:200]
    return None


def fingerprint(folder: Path) -> str:
    parts = []
    for name in FILES:
        try:
            info = (folder / name).stat()
            parts.append(f"{name}:{info.st_mtime_ns}:{info.st_size}")
        except OSError:
            parts.append(f"{name}:-")
    return "|".join(parts)


def held(session: str, folder: Path) -> bool:
    path = state_dir() / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', session)}.json"
    try:
        state = as_object(parse_json(path.read_text(encoding="utf-8"))) or {}
    except (OSError, ValueError):
        state = {}
    mark = fingerprint(folder)
    count = state.get("count")
    stale = count + 1 if state.get("mark") == mark and isinstance(count, int) else 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mark": mark, "count": stale}), encoding="utf-8")
    return stale < STALE_LIMIT - 1


def verdict(call: dict[str, object]) -> dict[str, str] | None:
    if os.environ.get("GOAL_STEER_OFF") == "1":
        return None
    session = call.get("session_id")
    goal, running = read_transcript(call.get("transcript_path"))
    if goal is None or running or not isinstance(session, str) or not session:
        return None
    text = goal.read_text(encoding="utf-8")
    if section(text, "Met") is not None or section(text, "Open question"):
        return None
    if not held(session, goal.parent):
        return None
    track = top_track(goal.parent / "TRACKS.md")
    reason = WORK_TRACK.format(goal=goal, track=track) if track else NO_TRACK.format(goal=goal)
    return {"decision": "block", "reason": reason}


def main() -> int:
    return answer_stop(verdict)

if __name__ == "__main__":
    sys.exit(main())
