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
- ``TRACKS.md`` has no ``## Bet`` section with a body: the turn holds, asking for the bet.
- The bet's ``Tracks: <ended> of <allowed>`` line is used up: the turn holds, asking to end the bet.
- ``TRACKS.md`` lists a track under ``## Open tracks``: the turn holds, naming the top track.
- Otherwise the bet has no track: the turn holds, asking for tracks, a new bet or a question.

A repo with a `rungs.toml` puts one check ahead of the bet and its tracks. When a rung does not hold,
the turn holds on that rung alone, whatever the folder lists, and ``## Ready for review`` does not
end it. The hook runs the check itself, once per version of the code.

The third stop in a row with the goal folder unchanged ends the turn, so a run that cannot act
is never trapped. State lives in
``$GOAL_STEER_STATE_DIR``, else ``~/.local/state/goal-steer``. ``GOAL_STEER_OFF=1`` disables the
hook. Any failure lets the turn end.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from hookkit import rungs
from hookkit.cli import answer_stop
from hookkit.goal import GoalTrail, bullets, section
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
FILES = ("GOAL.md", "TRACKS.md", "TRIED.md", "PROFILE.md", "BETS.md")
WORK_TRACK = (
    "The goal in {goal} is not met and its top open track is: \"{track}\". Work it now. "
    "Before you start, check it against the means in GOAL.md: a track that reaches the use cases "
    "by another means is a fork, so log it under `## Decisions` in GOAL.md (or `## Open question` "
    "only when no non-fork work remains) with both shapes and your recommendation, and take the "
    "next open track. When the track ends, move it to TRIED.md with its result."
)
DELIVERY_MODE = re.compile(r"^\W*Mode:\W*delivery\b", re.IGNORECASE | re.MULTILINE)
DELIVERY_DONE = (
    "The delivery goal in {goal} has no open tracks left. Verify every use case on the built "
    "artifact, then write `## Ready for review` in GOAL.md with the evidence, or add remaining "
    "tracks under `## Open tracks`."
)
NO_TRACK = (
    "The goal in {goal} is not met and TRACKS.md has no open track. Load step-back on the goal "
    "folder. Then either brainstorm tracks that move the next figure of the bet in TRACKS.md and "
    "list them under `## Open tracks`, or end the bet by pursue-goal step 8. If every bet left "
    "needs the operator's choice, write it under `## Open question` in GOAL.md with a "
    "recommendation, then end the turn."
)
NO_BET = (
    "The goal in {goal} is not met and TRACKS.md has no `## Bet`. Work no track yet. Write the bet "
    "by pursue-goal step 5 (`Ground:`, `Changes:` after any ended bet, reach, figures outside "
    "baseline spread, end, and `Tracks: 0 of <allowed>`). Any bet after an ended bet (unless "
    "`Design fault:` in PROFILE.md reads `suspected`, making diagnosis the bet), a benchmark at "
    "its floor, or a folder resumed without a bet comes from pursue-goal's mechanism search "
    "(references/mechanism-search.md) with a "
    "fresh-context checker verifying `Changes:` falsifies prior `Ground:` before Track 1. "
    "Open the next non-fork bet and start its top track in this turn without pausing for operator approval."
)
SPENT_BET = (
    "The goal in {goal} is not met and the bet in TRACKS.md has used its tracks ({ended} of "
    "{allowed}). Work no track under it and do not raise the count. Record its post-mortem in "
    "BETS.md, add a one-line pointer under `## Spent bets`, empty `## Open tracks`, and take the "
    "next bet from pursue-goal's mechanism search (references/mechanism-search.md) by "
    "pursue-goal step 5 with a fresh-context checker "
    "verifying `Changes:` falsifies prior `Ground:` before Track 1. "
    "Open the next non-fork bet and start its top track in this turn without pausing for operator approval."
)
RUNG = (
    "The goal in {goal} is not reachable yet, so its bet and tracks wait. Work no track. {failure}"
)
COUNT = re.compile(r"^\W*Tracks:\W*(\d+)\s+of\s+(\d+)", re.MULTILINE)
PLACEHOLDER_LINE = re.compile(
    r"^(?:[-*]\s+)?[*_`]*(?:(?:none|n/a|tbd|empty|nothing)[*_`]*(?:$|[.:—–(]|\s+[-—–(])|[-—–]+[*_`]*$)",
    re.IGNORECASE,
)
UNCHECKED = re.compile(r"^\s*[-*]\s+\[\s\]", re.MULTILINE)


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
        trail.see(entry)
    return trail.path, running

def has_content(body: str | None) -> bool:
    if not body:
        return False
    return any(line.strip() and not PLACEHOLDER_LINE.match(line.strip()) for line in body.splitlines())


def is_ready_for_review(body: str | None) -> bool:
    return has_content(body) and UNCHECKED.search(body or "") is None


def top_track(text: str) -> str | None:
    found = [item for item in bullets(text, "Open tracks") if not PLACEHOLDER_LINE.match(item.strip())]
    return found[0][:200] if found else None


def fingerprint(folder: Path) -> str:
    parts = []
    for name in FILES:
        try:
            info = (folder / name).stat()
            parts.append(f"{name}:{info.st_mtime_ns}:{info.st_size}")
        except OSError:
            parts.append(f"{name}:-")
    return "|".join(parts)


def held(session: str, folder: Path, failure: rungs.Failure | None = None) -> bool:
    path = state_dir() / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', session)}.json"
    try:
        state = as_object(parse_json(path.read_text(encoding="utf-8"))) or {}
    except (OSError, ValueError):
        state = {}
    mark = fingerprint(folder) + (f"|rung:{failure.rung.holds}:{failure.count}" if failure else "")
    count = state.get("count")
    stale = count + 1 if state.get("mark") == mark and isinstance(count, int) else 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mark": mark, "count": stale}), encoding="utf-8")
    return stale < STALE_LIMIT - 1


def verdict(call: dict[str, object]) -> dict[str, str] | None:
    if os.environ.get("GOAL_STEER_OFF") == "1":
        return None
    if call.get("aborted") or call.get("fully_idle") is False:
        return None
    session = call.get("session_id")
    goal, running = read_transcript(call.get("transcript_path"))
    if goal is None or running or not isinstance(session, str) or not session:
        return None
    text = goal.read_text(encoding="utf-8")
    if section(text, "Met") is not None or has_content(section(text, "Open question")):
        return None
    failure = failing_rung(call.get("cwd"))
    if failure is None and is_ready_for_review(section(text, "Ready for review")):
        return None
    if not held(session, goal.parent, failure):
        return None
    if failure is not None:
        return {"decision": "block", "reason": RUNG.format(goal=goal, failure=failure.message())}
    return {"decision": "block", "reason": steer(goal, text)}


def failing_rung(cwd: object) -> rungs.Failure | None:
    ladder = rungs.find(cwd) if os.environ.get("RUNGS_OFF") != "1" else None
    try:
        return rungs.failing(ladder) if ladder else None
    except (OSError, subprocess.SubprocessError):
        return None


def steer(goal: Path, goal_text: str = "") -> str:
    try:
        tracks = (goal.parent / "TRACKS.md").read_text(encoding="utf-8")
    except OSError:
        tracks = ""
    if DELIVERY_MODE.search(goal_text):
        track = top_track(tracks)
        return WORK_TRACK.format(goal=goal, track=track) if track else DELIVERY_DONE.format(goal=goal)
    bet = section(tracks, "Bet")
    if not has_content(bet):
        return NO_BET.format(goal=goal)
    count = COUNT.search(bet)
    if count and int(count.group(1)) >= int(count.group(2)):
        return SPENT_BET.format(goal=goal, ended=count.group(1), allowed=count.group(2))
    track = top_track(tracks)
    return WORK_TRACK.format(goal=goal, track=track) if track else NO_TRACK.format(goal=goal)


def main() -> int:
    return answer_stop(verdict)

if __name__ == "__main__":
    sys.exit(main())
