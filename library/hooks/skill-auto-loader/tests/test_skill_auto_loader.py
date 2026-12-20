"""Which edits and stops skill-auto-loader blocks, which it lets through, and how rules merge."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "skill_auto_loader.py"


def run(
    tmp_path: Path,
    payload: dict[str, object],
    *,
    mode: str = "edit",
    transcript: list[dict[str, object]] | None = None,
    home_rules: str | None = None,
    off: bool = False,
) -> subprocess.CompletedProcess[str]:
    tpath = tmp_path / "t.jsonl"
    if transcript is not None:
        tpath.write_text("\n".join(json.dumps(entry) for entry in transcript) + "\n", encoding="utf-8")
        payload = {**payload, "transcript_path": str(tpath)}
    rules_path = tmp_path / "skill-rules.yml"
    if home_rules is not None:
        rules_path.write_text(home_rules, encoding="utf-8")
    environ = dict(
        os.environ,
        SKILL_AUTO_LOADER_STATE_DIR=str(tmp_path / "state"),
        SKILL_AUTO_LOADER_RULES=str(rules_path),
    )
    if off:
        environ["SKILL_AUTO_LOADER_OFF"] = "1"
    else:
        environ.pop("SKILL_AUTO_LOADER_OFF", None)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--mode", mode],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=environ,
        check=False,
    )


def edit_call(path: str, old: str, new: str, *, tool: str = "Edit", session: str = "s1") -> dict[str, object]:
    return {
        "session_id": session,
        "tool_name": tool,
        "tool_input": {"file_path": path, "old_string": old, "new_string": new},
    }


def claude_skill_load(name: str) -> dict[str, object]:
    block = {"type": "tool_use", "name": "Skill", "input": {"skill": name}}
    return {"type": "assistant", "message": {"content": [block]}}


def agy_skill_read(path: str) -> dict[str, object]:
    return {
        "type": "PLANNER_RESPONSE",
        "tool_calls": [{"name": "read_file", "args": {"Path": json.dumps(path)}}],
    }


def agy_slash(skill: str) -> dict[str, object]:
    return {"type": "USER_INPUT", "content": f"<USER_REQUEST>\n/{skill} do the thing\n</USER_REQUEST>"}


@pytest.mark.parametrize(("new", "what"), [
    ("try:\n    go()\nexcept Exception:\n    pass", "a broad except"),
    ("try:\n    go()\nexcept:\n    pass", "a broad except"),
    ("for attempt in range(3):\n    retry(go)", "a retry"),
    ("time.sleep(0.5)\ngo()", "a sleep"),
    ("value = data.get('x') or fallback", "a fallback"),
    ("import thing  # noqa: F401", "a lint or type ignore"),
    ("value: int = load()  # ty: ignore[invalid-assignment]", "a lint or type ignore"),
])
def test_escape_hatch_in_source_names_root_cause(tmp_path: Path, new: str, what: str) -> None:
    done = run(tmp_path, edit_call("/repo/app/core.py", "go()", new))
    assert done.returncode == 2
    assert f"adds {what} to core.py" in done.stderr
    assert "Load root-cause" in done.stderr


def test_skipped_test_names_root_cause_in_test_file(tmp_path: Path) -> None:
    done = run(tmp_path, edit_call("/repo/tests/test_core.py", "def test_x():", "@pytest.mark.skip\ndef test_x():"))
    assert done.returncode == 2
    assert "adds a skipped test" in done.stderr


def test_sleep_in_test_file_passes(tmp_path: Path) -> None:
    done = run(tmp_path, edit_call("/repo/tests/test_core.py", "go()", "time.sleep(1)\ngo()"))
    assert (done.returncode, done.stderr) == (0, "")


@pytest.mark.parametrize(("path", "new", "what"), [
    ("/repo/cli.py", "parser.add_argument('--fast', action='store_true')", "a command-line flag"),
    ("/repo/settings.py", "LEVEL = os.environ.get('LEVEL', 'info')", "a setting read from the environment"),
    ("/repo/model.py", "Kind = Literal['a', 'b']", "a set of kinds"),
    ("/repo/main.go", 'fast := flag.Bool("fast", false, "")', "a command-line flag"),
])
def test_new_carrier_names_vet_proposal(tmp_path: Path, path: str, new: str, what: str) -> None:
    done = run(tmp_path, edit_call(path, "", new))
    assert done.returncode == 2
    assert f"adds {what}" in done.stderr
    assert "Load vet-proposal" in done.stderr


def test_row_added_to_plan_names_vet_proposal(tmp_path: Path) -> None:
    done = run(tmp_path, edit_call("/repo/docs/plans/rewrite.md", "- one\n", "- one\n- two\n"))
    assert done.returncode == 2
    assert "adds a row to a plan to rewrite.md" in done.stderr


def test_new_plan_file_write_passes(tmp_path: Path) -> None:
    call = {
        "session_id": "s1",
        "tool_name": "Write",
        "tool_input": {"file_path": str(tmp_path / "plans" / "new.md"), "content": "- one\n- two\n"},
    }
    done = run(tmp_path, call)
    assert (done.returncode, done.stderr) == (0, "")


def test_count_unchanged_or_removed_passes(tmp_path: Path) -> None:
    same = run(tmp_path, edit_call("/repo/app/core.py", "except Exception:\n    a()", "except Exception:\n    b()"))
    removed = run(tmp_path, edit_call("/repo/app/core.py", "time.sleep(1)\ngo()", "go()"))
    assert (same.returncode, same.stderr) == (0, "")
    assert (removed.returncode, removed.stderr) == (0, "")


@pytest.mark.parametrize(("path", "new", "what", "skill"), [
    ("/repo/store.py", "try:\n    load()\nexcept KeyError:\n    raise", "a catch", "error-handling"),
    ("/repo/store.go", "logger.Error(\"load failed\", err)", "a failure log", "error-handling"),
    ("/repo/client.ts", "for (let retry = 0; retry < 3; retry++) {}", "a retry", "error-handling"),
    ("/repo/jobs.py", "asyncio.create_task(send(order))", "a task", "concurrency-ownership"),
    ("/repo/jobs.go", "go func() { send(order) }()", "a task", "concurrency-ownership"),
    ("/repo/cache.go", "var mu sync.Mutex", "a lock or a queue", "concurrency-ownership"),
    ("/repo/feed.py", "async def feed() -> None: ...", "an await", "concurrency-ownership"),
    ("/repo/api.py", "@router.get('/orders')\ndef orders(): ...", "a route", "http-design"),
    ("/repo/api.go", "r.Get(\"/orders\", listOrders)", "a route", "http-design"),
    ("/repo/api/openapi.yml", "paths:\n  /orders:\n    get: {}", "a route", "http-design"),
    ("/repo/orders.py", "rows = store.list(limit=50)", "a paged or searched list", "http-design"),
])
def test_engineering_shape_names_its_skill(tmp_path: Path, path: str, new: str, what: str, skill: str) -> None:
    done = run(tmp_path, edit_call(path, "", new))
    assert done.returncode == 2
    assert f"adds {what}" in done.stderr
    assert f"Load {skill}" in done.stderr


def test_engineering_shape_in_test_file_passes(tmp_path: Path) -> None:
    done = run(tmp_path, edit_call("/repo/tests/test_api.py", "", "@router.get('/orders')\nasync def orders(): ..."))
    assert (done.returncode, done.stderr) == (0, "")


def test_second_trigger_in_same_session_passes(tmp_path: Path) -> None:
    first = run(tmp_path, edit_call("/repo/a.py", "", "time.sleep(1)"))
    second = run(tmp_path, edit_call("/repo/b.py", "", "time.sleep(2)"))
    assert first.returncode == 2
    assert (second.returncode, second.stderr) == (0, "")


def test_claude_and_antigravity_loaded_skills_skip_block(tmp_path: Path) -> None:
    claude = run(
        tmp_path,
        edit_call("/repo/a.py", "", "time.sleep(1)", session="s-claude"),
        transcript=[claude_skill_load("stablemate-root-cause")],
    )
    agy_read = run(
        tmp_path,
        edit_call("/repo/ui/dashboard.css", "", ".btn { color: red; }", session="s-agy-read"),
        transcript=[agy_skill_read("/home/u/.agents/skills/ui-design-system/SKILL.md")],
    )
    agy_cmd = run(
        tmp_path,
        edit_call("/repo/ui/dashboard.css", "", ".btn { color: red; }", session="s-agy-cmd"),
        transcript=[agy_slash("ui-design-system")],
    )
    assert (claude.returncode, claude.stderr) == (0, "")
    assert (agy_read.returncode, agy_read.stderr) == (0, "")
    assert (agy_cmd.returncode, agy_cmd.stderr) == (0, "")


def test_ui_files_trigger_design_a11y_and_async_context_skills(tmp_path: Path) -> None:
    css = run(tmp_path, edit_call("/repo/groom/assets/dashboard.css", "", ".x { color: #fff; }", session="s-css"))
    assert css.returncode == 2
    assert "Load ui-design-system" in css.stderr
    assert "ui-accessibility" not in css.stderr

    js = run(
        tmp_path,
        edit_call("/repo/groom/assets/dashboard.js", "", "async function load() { await fetch('/api'); }", session="s-js"),
    )
    assert js.returncode == 2
    assert "Load ui-design-system" in js.stderr
    assert "Load ui-accessibility" in js.stderr
    assert "Load ui-context-ownership" in js.stderr

    plain_js = run(
        tmp_path,
        edit_call("/repo/groom/assets/dashboard.js", "", "const label = 'ok';", session="s-plain"),
        transcript=[
            agy_skill_read("/home/u/.agents/skills/ui-design-system/SKILL.md"),
            agy_skill_read("/home/u/.agents/skills/ui-accessibility/SKILL.md"),
        ],
    )
    assert (plain_js.returncode, plain_js.stderr) == (0, "")

    non_web_template = run(
        tmp_path,
        edit_call("/repo/templates/stablemate-config.toml", "", "concurrency = 1", session="s-toml"),
    )
    assert (non_web_template.returncode, non_web_template.stderr) == (0, "")
    assert run(tmp_path, {"session_id": "s-toml"}, mode="done").stdout == ""


def test_apply_patch_triggers_rules_for_codex_copilot_opencode(tmp_path: Path) -> None:
    patch = (
        "*** Begin Patch\n"
        "*** Update File: groom/assets/dashboard.css\n"
        "@@ -1 +1,2 @@\n"
        " body {}\n"
        "+.modal { color: #fff; }\n"
        "*** End Patch\n"
    )
    call = {"session_id": "s-patch", "tool_name": "apply_patch", "tool_input": {"command": patch}}
    done = run(tmp_path, call)
    assert done.returncode == 2
    assert "Load ui-design-system" in done.stderr


def test_read_mode_records_skill_and_image_reads_for_non_transcript_harnesses(tmp_path: Path) -> None:
    read_skill = {
        "session_id": "s-cop",
        "tool_name": "Read",
        "tool_input": {"file_path": "/home/u/.agents/skills/ui-design-system/SKILL.md"},
    }
    assert run(tmp_path, read_skill, mode="read").returncode == 0

    css_edit = run(tmp_path, edit_call("/repo/styles/app.css", "", ".a {}", session="s-cop"))
    assert (css_edit.returncode, css_edit.stderr) == (0, "")

    blocked_stop = run(tmp_path, {"session_id": "s-cop"}, mode="done")
    assert blocked_stop.returncode == 0
    assert json.loads(blocked_stop.stdout)["decision"] == "block"
    assert "proof-of-work" in blocked_stop.stdout

    read_img = {
        "session_id": "s-cop",
        "tool_name": "Read",
        "tool_input": {"file_path": "/tmp/screen-720p.png"},
    }
    assert run(tmp_path, read_img, mode="read").returncode == 0

    second_edit = run(tmp_path, edit_call("/repo/styles/app.css", ".a {}", ".a { color: red; }", session="s-cop"))
    assert second_edit.returncode == 0
    assert run(tmp_path, read_img, mode="read").returncode == 0

    clean_stop = run(tmp_path, {"session_id": "s-cop"}, mode="done")
    assert clean_stop.stdout == ""


def test_done_mode_checks_transcript_screenshot_order(tmp_path: Path) -> None:
    loaded = [agy_skill_read("/home/u/.agents/skills/ui-design-system/SKILL.md")]
    assert run(tmp_path, edit_call("/repo/styles/dashboard.css", "", ".a {}", session="s-done"), transcript=loaded).returncode == 0

    stale_shot = [
        {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": '"/tmp/old.png"'}}]},
        {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": '"/repo/styles/dashboard.css"'}}]},
    ]
    blocked = run(tmp_path, {"session_id": "s-done"}, mode="done", transcript=stale_shot)
    assert json.loads(blocked.stdout)["decision"] == "block"

    assert run(tmp_path, edit_call("/repo/styles/dashboard.css", ".a {}", ".a { gap: 4px; }", session="s-done"), transcript=loaded).returncode == 0
    fresh_shot = [
        *stale_shot,
        {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": '"/tmp/new.png"'}}]},
    ]
    passed = run(tmp_path, {"session_id": "s-done"}, mode="done", transcript=fresh_shot)
    assert passed.stdout == ""


def test_home_rules_merge_disable_and_add_third_party_skill(tmp_path: Path) -> None:
    custom = (
        "max_per_block: 2\n"
        "rules:\n"
        "  - id: ui-design-system-surface\n"
        "    enabled: false\n"
        "  - id: third-party-sql\n"
        "    skill: sql-migrations\n"
        "    when: edit\n"
        "    paths:\n"
        '      - "**/migrations/*.sql"\n'
        '    message: "Load sql-migrations before editing {path}."\n'
    )
    muted = run(tmp_path, edit_call("/repo/app.css", "", "body {}", session="s-merge"), home_rules=custom)
    assert (muted.returncode, muted.stderr) == (0, "")

    added = run(tmp_path, edit_call("/repo/db/migrations/001.sql", "", "ALTER TABLE x;", session="s-merge"), home_rules=custom)
    assert added.returncode == 2
    assert "Load sql-migrations before editing 001.sql." in added.stderr


def test_off_switch_and_unreadable_input_pass(tmp_path: Path) -> None:
    off = run(tmp_path, edit_call("/repo/a.py", "", "time.sleep(1)"), off=True)
    assert (off.returncode, off.stderr) == (0, "")

    bad = subprocess.run(
        [sys.executable, str(SCRIPT), "--mode", "edit"],
        input="not json",
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode == 0


def test_multi_edit_triggers_rule_on_second_chunk_and_replace_file_content_counts_at_done(tmp_path: Path) -> None:
    multi = {
        "session_id": "s-multi",
        "tool_name": "MultiEdit",
        "tool_input": {
            "file_path": "/repo/app/core.py",
            "edits": [
                {"old_string": "a = 1", "new_string": "a = 2"},
                {"old_string": "go()", "new_string": "time.sleep(1)\ngo()"},
            ],
        },
    }
    hit = run(tmp_path, multi)
    assert hit.returncode == 2
    assert "Load root-cause" in hit.stderr

    loaded = [agy_skill_read("/home/u/.agents/skills/ui-design-system/SKILL.md")]
    assert run(tmp_path, edit_call("/repo/styles/dashboard.css", "", ".a {}", session="s-rfc"), transcript=loaded).returncode == 0
    stale = [
        {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": '"/tmp/old.png"'}}]},
        {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "replace_file_content", "args": {"TargetFile": '"/repo/styles/dashboard.css"'}}]},
    ]
    blocked = run(tmp_path, {"session_id": "s-rfc"}, mode="done", transcript=stale)
    assert json.loads(blocked.stdout)["decision"] == "block"


def test_rules_cache_reuses_compiled_rules_and_invalidates_on_override_change(tmp_path: Path) -> None:
    cache_path = tmp_path / "state" / "rules-cache.json"
    first = run(tmp_path, edit_call("/repo/db/a.sql", "", "SELECT 1;", session="s-c1"), home_rules="rules: []\n")
    assert (first.returncode, first.stderr) == (0, "")
    assert cache_path.is_file()

    updated_rules = (
        "rules:\n"
        "  - id: sql-rule\n"
        "    skill: sql-help\n"
        "    when: edit\n"
        "    paths:\n"
        '      - "**/*.sql"\n'
        '    message: "Load sql-help for {path}."\n'
    )
    second = run(tmp_path, edit_call("/repo/db/a.sql", "", "SELECT 2;", session="s-c2"), home_rules=updated_rules)
    assert second.returncode == 2
    assert "Load sql-help for a.sql." in second.stderr


def test_compile_rules_writes_json_bundle(tmp_path: Path) -> None:
    dest = tmp_path / "out" / "rules.json"
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--compile-rules", str(dest)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    compiled = json.loads(dest.read_text(encoding="utf-8"))
    assert isinstance(compiled, dict)
    assert isinstance(compiled.get("rules"), list)
    assert compiled["rules"]
