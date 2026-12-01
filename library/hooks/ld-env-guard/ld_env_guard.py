#!/usr/bin/env python3
import json
import re
import sys

ALLOWED_ENVS = {"dev"}
READ = re.compile(r"^(get|search|list|find|query|load|preview)[-_]")
ENV_KEY = re.compile(r"env", re.I)
ENV_SCOPED = {
    "toggle-flag",
    "update-flag-targeting",
    "update-targeting-rules",
    "update-off-variation",
    "update-rollout",
    "update-expiring-targets",
    "update-segment-rules",
    "update-segment-targets",
}


def env_values(node, under_env=False):
    if isinstance(node, dict):
        for k, v in node.items():
            hit = bool(ENV_KEY.search(k))
            if hit and isinstance(v, str):
                yield v
            yield from env_values(v, under_env or hit)
    elif isinstance(node, list):
        for v in node:
            if under_env and isinstance(v, str):
                yield v
            yield from env_values(v, under_env)


def deny(msg):
    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": msg,
            }
        },
        sys.stdout,
    )
    sys.exit(0)


def main():
    ev = json.load(sys.stdin)
    tool = ev.get("tool_name", "")
    m = re.match(r"^mcp__(?:[a-z0-9_-]*)launchdarkly[a-z0-9_-]*?__(.+)$", tool, re.I)
    if not m:
        return
    action = m.group(1)
    if READ.match(action):
        return
    if action not in ENV_SCOPED:
        deny(
            f"LD guard: {action} is not an environment-scoped edit. It can change every environment. Ask the user."
        )
    envs = list(env_values(ev.get("tool_input", {})))
    if not envs:
        deny(f"LD guard: {action} names no environment. Refusing.")
    bad = sorted({e for e in envs if e.lower() not in ALLOWED_ENVS})
    if bad:
        deny(
            f"LD guard: {action} targets {bad}. Only {sorted(ALLOWED_ENVS)} may change."
        )


main()
