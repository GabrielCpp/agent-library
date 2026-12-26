#!/usr/bin/env python3
"""Load required skills on matching edits and check required visual proof before stopping.

Rules live independently of skills in bundled ``rules.yml`` merged with
``~/.config/stablemate/skill-rules.yml`` (overridable via ``$SKILL_AUTO_LOADER_RULES``).
State lives in ``$SKILL_AUTO_LOADER_STATE_DIR``, else ``~/.local/state/skill-auto-loader``.
``SKILL_AUTO_LOADER_OFF=1`` disables the hook.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from hookkit.state import state_dir as kept_state_dir
from hookkit.values import as_list, as_object, parse_json

DEFAULT_MAX_PER_BLOCK = 3
RULES_CACHE_VERSION = 1
IMAGE_EXT = re.compile(r"\.(?:png|jpe?g|webp|gif)\b", re.IGNORECASE)
IMAGE_BINARY_LINE = "Showing binary file of type image/"
SKILL_PATH_RE = re.compile(r"(?:^|[/\\])([^/\\]+)[/\\]SKILL\.md$", re.IGNORECASE)
PATCH_HEADER = re.compile(r"^\*\*\* (Update|Add) File:\s*(.+?)\s*$")
SHELL_WRAPPER_RE = re.compile(
    r"^\s*(?:(?:timeout\s+\d+|env(?:\s+\w+=\S+)*|uv\s+run(?:\s+--[^\s]+)*|cd\s+[^&;]+&&)\s*)+"
)
SHELL_FAIL_RE = re.compile(
    r"Traceback \(most recent call last\)|AssertionError|\bFAILED\b|\bpanic:|Command exited with code [1-9]|Exit code [1-9]|\bFAIL\s"
)
READ_LINE_MARKERS = (
    '"read_file"', '"view_file"', '"Read"', '"view"', '"function_call"',
    '"Skill"', "<command-name>", "USER_INPUT",
)


@dataclass(frozen=True)
class Move:
    what: str
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class Rule:
    id: str
    skill: str
    when: str
    paths: tuple[re.Pattern[str], ...]
    exclude_paths: tuple[re.Pattern[str], ...]
    moves: tuple[Move, ...]
    commands: tuple[re.Pattern[str], ...]
    min_failures: int
    ignore_write: bool
    image_read: bool
    message: str


@dataclass(frozen=True)
class EditPart:
    path: str
    pairs: list[tuple[str, str]]
    is_write: bool


def text(value: object) -> str:
    return value if isinstance(value, str) else ""


def state_dir() -> Path:
    return kept_state_dir("SKILL_AUTO_LOADER_STATE_DIR", "skill-auto-loader")


def home_rules_path() -> Path:
    override = os.environ.get("SKILL_AUTO_LOADER_RULES")
    if override:
        return Path(override)
    config_dir = os.environ.get("STABLEMATE_CONFIG_DIR")
    base = Path(config_dir) if config_dir else Path.home() / ".config" / "stablemate"
    return base / "skill-rules.yml"


def bundled_rules_path() -> Path:
    return Path(__file__).resolve().parent / "rules.yml"


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    normalized = pattern.replace("\\", "/")
    out: list[str] = ["^"]
    index = 0
    length = len(normalized)
    while index < length:
        if normalized.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif normalized.startswith("/**", index):
            out.append("(?:/.*)?")
            index += 3
        elif normalized.startswith("**", index):
            out.append(".*")
            index += 2
        elif normalized[index] == "*":
            out.append("[^/]*")
            index += 1
        elif normalized[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(normalized[index]))
            index += 1
    out.append("$")
    return re.compile("".join(out), re.IGNORECASE)


def _load_yaml_via_uv(path: Path) -> dict[str, object]:
    uv = shutil.which("uv")
    script_dir = Path(__file__).resolve().parent
    if uv is None or not (script_dir / "pyproject.toml").is_file():
        return {}
    code = "import json,sys,yaml; print(json.dumps(yaml.safe_load(open(sys.argv[1], encoding='utf-8'))))"
    try:
        done = subprocess.run(
            [uv, "run", "--quiet", "--isolated", "--frozen", "--no-dev", "--project", str(script_dir), "python", "-c", code, str(path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if done.returncode != 0:
            return {}
        raw = parse_json(done.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}
    return cast("dict[str, object]", raw) if isinstance(raw, dict) else {}


def load_yaml_doc(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {}
    try:
        import yaml
    except ModuleNotFoundError:
        return _load_yaml_via_uv(path)
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=loader)
    except (OSError, yaml.YAMLError):
        return {}
    return cast("dict[str, object]", raw) if isinstance(raw, dict) else {}


def _stat_sig(path: Path) -> list[int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return [info.st_mtime_ns, info.st_size]


def load_bundled_doc() -> dict[str, object]:
    yaml_path = bundled_rules_path()
    json_path = yaml_path.with_suffix(".json")
    json_sig = _stat_sig(json_path)
    yaml_sig = _stat_sig(yaml_path)
    if json_sig is not None and (yaml_sig is None or json_sig[0] >= yaml_sig[0]):
        try:
            raw = parse_json(json_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return cast("dict[str, object]", raw)
        except (OSError, ValueError):
            pass
    return load_yaml_doc(yaml_path)


def _rules_cache_path() -> Path:
    return state_dir() / "rules-cache.json"


def _read_rules_cache(sources: dict[str, list[int] | None]) -> tuple[int, list[dict[str, object]]] | None:
    try:
        cached = as_object(parse_json(_rules_cache_path().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None
    if not cached or cached.get("version") != RULES_CACHE_VERSION or cached.get("sources") != sources:
        return None
    raw_cap = cached.get("max_per_block")
    cap = raw_cap if isinstance(raw_cap, int) and raw_cap > 0 else DEFAULT_MAX_PER_BLOCK
    entries = [obj for item in as_list(cached.get("rules")) if (obj := as_object(item)) is not None]
    return cap, entries


def _write_rules_cache(
    sources: dict[str, list[int] | None], max_per_block: int, entries: list[dict[str, object]]
) -> None:
    path = _rules_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".rules-cache-")
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(
                {"version": RULES_CACHE_VERSION, "sources": sources, "max_per_block": max_per_block, "rules": entries},
                out,
            )
        os.replace(temp, path)
    except OSError:
        return


def parse_rule(raw: dict[str, object]) -> Rule | None:
    if raw.get("enabled") is False:
        return None
    rule_id = text(raw.get("id")).strip()
    skill = text(raw.get("skill")).strip()
    when = text(raw.get("when")).strip() or "edit"
    message = text(raw.get("message")).strip()
    if not rule_id or not skill or when not in ("edit", "done", "shell", "after") or not message:
        return None
    paths = tuple(glob_to_regex(text(p)) for p in as_list(raw.get("paths")) if text(p))
    excludes = tuple(glob_to_regex(text(p)) for p in as_list(raw.get("exclude_paths")) if text(p))
    moves: list[Move] = []
    for item in as_list(raw.get("moves")):
        move_obj = as_object(item)
        if move_obj is None:
            continue
        what = text(move_obj.get("what")).strip()
        pat = text(move_obj.get("pattern"))
        if not what or not pat:
            continue
        flags = 0
        if move_obj.get("ignore_case"):
            flags |= re.IGNORECASE
        if move_obj.get("multiline"):
            flags |= re.MULTILINE
        try:
            moves.append(Move(what=what, pattern=re.compile(pat, flags)))
        except re.error:
            continue
    commands: list[re.Pattern[str]] = []
    for item in as_list(raw.get("commands")):
        pat = text(item)
        if not pat:
            continue
        try:
            commands.append(re.compile(pat, re.IGNORECASE))
        except re.error:
            continue
    raw_min = raw.get("min_failures")
    min_failures = raw_min if isinstance(raw_min, int) and raw_min > 0 else 1
    evidence = as_object(raw.get("evidence")) or {}
    return Rule(
        id=rule_id,
        skill=skill,
        when=when,
        paths=paths,
        exclude_paths=excludes,
        moves=tuple(moves),
        commands=tuple(commands),
        min_failures=min_failures,
        ignore_write=bool(raw.get("ignore_write")),
        image_read=bool(evidence.get("image_read")),
        message=message,
    )


def load_config(when: str | None = None) -> tuple[int, list[Rule]]:
    yaml_path = bundled_rules_path()
    json_path = yaml_path.with_suffix(".json")
    home_path = home_rules_path()
    sources = {
        str(yaml_path): _stat_sig(yaml_path),
        str(json_path): _stat_sig(json_path),
        str(home_path): _stat_sig(home_path),
    }
    cached = _read_rules_cache(sources)
    if cached is not None:
        max_per_block, entries = cached
    else:
        base = load_bundled_doc()
        override = load_yaml_doc(home_path)
        raw_cap = override.get("max_per_block", base.get("max_per_block", DEFAULT_MAX_PER_BLOCK))
        max_per_block = raw_cap if isinstance(raw_cap, int) and raw_cap > 0 else DEFAULT_MAX_PER_BLOCK
        merged: dict[str, dict[str, object]] = {}
        order: list[str] = []
        for doc in (base, override):
            for item in as_list(doc.get("rules")):
                entry = as_object(item)
                if entry is None:
                    continue
                rule_id = text(entry.get("id")).strip()
                if not rule_id:
                    continue
                if rule_id in merged:
                    merged[rule_id] = {**merged[rule_id], **entry}
                else:
                    merged[rule_id] = dict(entry)
                    order.append(rule_id)
        entries = [merged[rule_id] for rule_id in order]
        _write_rules_cache(sources, max_per_block, entries)
    if when is not None:
        entries = [entry for entry in entries if (text(entry.get("when")).strip() or "edit") == when]
    rules = [rule for entry in entries if (rule := parse_rule(entry)) is not None]
    return max_per_block, rules


def normalize_path(path: str) -> str:
    return path.replace("\\", "/")


def matches_paths(path: str, rule: Rule) -> bool:
    norm = normalize_path(path)
    if rule.paths and not any(pattern.search(norm) for pattern in rule.paths):
        return False
    return not any(pattern.search(norm) for pattern in rule.exclude_paths)


def parse_apply_patch(patch_text: str) -> list[EditPart]:
    parts: list[EditPart] = []
    current_path: str | None = None
    is_write = False
    old_lines: list[str] = []
    new_lines: list[str] = []

    def flush() -> None:
        if current_path:
            parts.append(EditPart(current_path, [("\n".join(old_lines), "\n".join(new_lines))], is_write))

    for line in patch_text.splitlines():
        header = PATCH_HEADER.match(line)
        if header:
            flush()
            is_write = header.group(1) == "Add"
            current_path = header.group(2)
            old_lines = []
            new_lines = []
            continue
        if line.startswith("*** "):
            flush()
            current_path = None
            old_lines = []
            new_lines = []
            continue
        if current_path is None or line.startswith("@@"):
            continue
        if line.startswith("+"):
            new_lines.append(line[1:])
        elif line.startswith("-"):
            old_lines.append(line[1:])
        elif line.startswith(" "):
            old_lines.append(line[1:])
            new_lines.append(line[1:])
    flush()
    return parts


def extract_edits(tool: str, tool_input: dict[str, object]) -> list[EditPart]:
    if tool == "apply_patch":
        patch = text(tool_input.get("command") or tool_input.get("input") or tool_input.get("patch"))
        return parse_apply_patch(patch) if patch else []
    path = text(tool_input.get("file_path"))
    if not path:
        return []
    if tool == "Write":
        try:
            old = Path(path).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            old = ""
        return [EditPart(path, [(old, text(tool_input.get("content")))], True)]
    if tool == "MultiEdit":
        pairs: list[tuple[str, str]] = []
        for item in as_list(tool_input.get("edits")):
            edit = as_object(item) or {}
            pairs.append((text(edit.get("old_string")), text(edit.get("new_string"))))
        return [EditPart(path, pairs, False)]
    return [EditPart(path, [(text(tool_input.get("old_string")), text(tool_input.get("new_string")))], False)]


def grown(pairs: list[tuple[str, str]], pattern: re.Pattern[str]) -> bool:
    return sum(len(pattern.findall(new)) - len(pattern.findall(old)) for old, new in pairs) > 0


def clean_name(session: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", session)


def read_state(session: str) -> dict[str, object]:
    path = state_dir() / f"{clean_name(session)}.json"
    try:
        loaded = parse_json(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            return cast("dict[str, object]", loaded)
    except (OSError, ValueError, TypeError):
        pass
    return {"warned": [], "loaded": [], "seq": 0, "edited": {}, "last_image_read_seq": 0, "done_warned": {}}


def write_state(session: str, state: dict[str, object]) -> None:
    path = state_dir() / f"{clean_name(session)}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")


def skill_matches_name(recorded: str, skill: str) -> bool:
    return recorded == skill or recorded.endswith(f"-{skill}") or recorded.endswith(f":{skill}")


def loaded_skills(transcript: object, state: dict[str, object], candidates: set[str]) -> set[str]:
    found: set[str] = set()
    recorded = [text(name) for name in as_list(state.get("loaded")) if text(name)]
    for skill in candidates:
        if any(skill_matches_name(name, skill) for name in recorded):
            found.add(skill)
    remaining = candidates - found
    if not remaining or not isinstance(transcript, str) or not transcript:
        return found
    patterns = {
        skill: re.compile(
            rf'"skill"\s*:\s*"(?:[\w-]*[:-])?{re.escape(skill)}"'
            rf'|<command-name>/?(?:[\w-]*[:-])?{re.escape(skill)}</command-name>'
            rf'|<USER_REQUEST>(?:\s|\\n)*/(?:[\w-]*[:-])?{re.escape(skill)}\b'
            rf'|[/\\](?:[\w-]*[:-])?{re.escape(skill)}[/\\]SKILL\.md',
            re.IGNORECASE,
        )
        for skill in remaining
    }
    try:
        with open(transcript, encoding="utf-8", errors="ignore") as lines:
            for line in lines:
                if not any(marker in line for marker in READ_LINE_MARKERS):
                    continue
                for skill in list(remaining):
                    if patterns[skill].search(line):
                        found.add(skill)
                        remaining.discard(skill)
                if not remaining:
                    break
    except OSError:
        return found
    return found


def image_inspected_after_edits(transcript: object, edited_paths: list[str], state: dict[str, object]) -> bool:
    edited_map = as_object(state.get("edited")) or {}
    max_seq = max((int(v) for p in edited_paths if isinstance(v := edited_map.get(p), int)), default=0)
    last_img_seq = state.get("last_image_read_seq")
    if isinstance(last_img_seq, int) and last_img_seq > max_seq:
        return True
    if not isinstance(transcript, str) or not transcript:
        return False
    basenames = {Path(p).name for p in edited_paths}
    last_edit_line = -1
    last_image_line = -1
    try:
        with open(transcript, encoding="utf-8", errors="ignore") as lines:
            for idx, line in enumerate(lines):
                is_edit = any(tok in line for tok in (
                    '"edit_file"', '"write_file"', '"replace_file_content"', '"multi_replace_file_content"',
                    '"write_to_file"', '"Edit"', '"Write"', '"MultiEdit"', '"apply_patch"',
                ))
                if is_edit and any(name in line for name in basenames):
                    last_edit_line = idx
                is_read = any(tok in line for tok in ('"read_file"', '"view_file"', '"Read"'))
                if (is_read and IMAGE_EXT.search(line)) or IMAGE_BINARY_LINE in line:
                    last_image_line = idx
    except OSError:
        return False
    return last_image_line > last_edit_line


def handle_read(call: dict[str, object]) -> int:
    session = text(call.get("session_id"))
    tool_input = as_object(call.get("tool_input"))
    if not session or tool_input is None:
        return 0
    path = text(tool_input.get("file_path"))
    if not path:
        return 0
    state = read_state(session)
    raw_seq = state.get("seq")
    seq = (raw_seq if isinstance(raw_seq, int) else 0) + 1
    state["seq"] = seq
    changed = False
    skill_match = SKILL_PATH_RE.search(path)
    if skill_match:
        loaded = [text(x) for x in as_list(state.get("loaded")) if text(x)]
        skill_dir = skill_match.group(1)
        if skill_dir not in loaded:
            loaded.append(skill_dir)
            state["loaded"] = loaded
            changed = True
    if IMAGE_EXT.search(path):
        state["last_image_read_seq"] = seq
        changed = True
    if changed:
        write_state(session, state)
    return 0


def handle_edit(call: dict[str, object]) -> str | None:
    tool = text(call.get("tool_name"))
    tool_input = as_object(call.get("tool_input"))
    session = text(call.get("session_id"))
    if tool not in ("Edit", "MultiEdit", "Write", "apply_patch") or tool_input is None or not session:
        return None
    parts = extract_edits(tool, tool_input)
    if not parts:
        return None
    max_per_block, edit_rules = load_config("edit")
    state = read_state(session)
    warned = {text(x) for x in as_list(state.get("warned")) if text(x)}
    matched: list[tuple[str, str]] = []
    seen_skills: set[str] = set()
    for part in parts:
        file_name = Path(part.path).name
        for rule in edit_rules:
            if rule.skill in seen_skills or rule.skill in warned:
                continue
            if rule.ignore_write and part.is_write:
                continue
            if not matches_paths(part.path, rule):
                continue
            if rule.moves:
                hit_move = next((m for m in rule.moves if grown(part.pairs, m.pattern)), None)
                if hit_move is None:
                    continue
                msg = rule.message.format(what=hit_move.what, path=file_name)
            else:
                msg = rule.message.format(what=file_name, path=file_name)
            seen_skills.add(rule.skill)
            matched.append((rule.skill, msg))
    if matched:
        loaded = loaded_skills(call.get("transcript_path"), state, {s for s, _ in matched})
        due = [(skill, msg) for skill, msg in matched if skill not in loaded][:max_per_block]
        if due:
            state["warned"] = sorted(warned | {skill for skill, _ in due})
            write_state(session, state)
            return "\n\n".join(msg for _, msg in due)
    raw_seq = state.get("seq")
    seq = (raw_seq if isinstance(raw_seq, int) else 0) + 1
    state["seq"] = seq
    edited = dict(as_object(state.get("edited")) or {})
    for part in parts:
        edited[normalize_path(part.path)] = seq
    state["edited"] = edited
    write_state(session, state)
    return None


def strip_shell_wrappers(command: str) -> str:
    return SHELL_WRAPPER_RE.sub("", command).strip()


def shell_command_of(tool_input: dict[str, object]) -> str:
    return text(tool_input.get("command") or tool_input.get("CommandLine")).strip()


def shell_failed(call: dict[str, object]) -> bool:
    for key in ("tool_response", "tool_output", "output", "result"):
        raw = call.get(key)
        if isinstance(raw, dict):
            code = raw.get("exit_code") if "exit_code" in raw else raw.get("returncode")
            if isinstance(code, int) and code != 0:
                return True
            if raw.get("is_error") is True:
                return True
            blob = json.dumps(raw)
        elif isinstance(raw, str):
            blob = raw
        else:
            continue
        if SHELL_FAIL_RE.search(blob):
            return True
    return False


def handle_shell(call: dict[str, object]) -> str | None:
    tool_input = as_object(call.get("tool_input"))
    session = text(call.get("session_id"))
    if tool_input is None or not session:
        return None
    raw_cmd = shell_command_of(tool_input)
    if not raw_cmd:
        return None
    cleaned = strip_shell_wrappers(raw_cmd)
    max_per_block, shell_rules = load_config("shell")
    if not shell_rules:
        return None
    state = read_state(session)
    warned = {text(x) for x in as_list(state.get("warned")) if text(x)}
    matched: list[tuple[str, str]] = []
    seen_skills: set[str] = set()
    for rule in shell_rules:
        if rule.skill in seen_skills or rule.skill in warned:
            continue
        if not rule.commands or not any(pat.search(cleaned) or pat.search(raw_cmd) for pat in rule.commands):
            continue
        seen_skills.add(rule.skill)
        matched.append((rule.skill, rule.message.format(what=cleaned[:60], path=cleaned[:60])))
    if not matched:
        return None
    loaded = loaded_skills(call.get("transcript_path"), state, {s for s, _ in matched})
    due = [(skill, msg) for skill, msg in matched if skill not in loaded][:max_per_block]
    if not due:
        return None
    state["warned"] = sorted(warned | {skill for skill, _ in due})
    write_state(session, state)
    return "\n\n".join(msg for _, msg in due)


def handle_after(call: dict[str, object]) -> dict[str, str] | None:
    session = text(call.get("session_id"))
    if not session:
        return None
    max_per_block, after_rules = load_config("after")
    if not after_rules:
        return None
    state = read_state(session)
    raw_fails = state.get("shell_failures")
    failures = raw_fails if isinstance(raw_fails, int) else 0
    if not shell_failed(call):
        if failures != 0:
            state["shell_failures"] = 0
            write_state(session, state)
        return None
    failures += 1
    state["shell_failures"] = failures
    warned = {text(x) for x in as_list(state.get("warned")) if text(x)}
    matched = [
        (rule.skill, rule.message.format(failures=failures))
        for rule in after_rules
        if rule.skill not in warned and failures >= rule.min_failures
    ]
    if not matched:
        write_state(session, state)
        return None
    loaded = loaded_skills(call.get("transcript_path"), state, {s for s, _ in matched})
    due = [(skill, msg) for skill, msg in matched if skill not in loaded][:max_per_block]
    if not due:
        write_state(session, state)
        return None
    state["warned"] = sorted(warned | {skill for skill, _ in due})
    write_state(session, state)
    return {"decision": "block", "reason": "\n\n".join(msg for _, msg in due)}


def handle_done(call: dict[str, object]) -> dict[str, str] | None:
    if call.get("stop_hook_active"):
        return None
    session = text(call.get("session_id"))
    if not session:
        return None
    _cap, done_rules = load_config("done")
    if not done_rules:
        return None
    state = read_state(session)
    edited_map = as_object(state.get("edited")) or {}
    if not edited_map:
        return None
    done_warned = dict(as_object(state.get("done_warned")) or {})
    reasons: list[str] = []
    for rule in done_rules:
        matching_paths = [p for p in edited_map if matches_paths(p, rule)]
        if not matching_paths:
            continue
        max_seq = max((int(v) for p in matching_paths if isinstance(v := edited_map.get(p), int)), default=0)
        if done_warned.get(rule.id) == max_seq:
            continue
        if rule.image_read and image_inspected_after_edits(call.get("transcript_path"), matching_paths, state):
            continue
        done_warned[rule.id] = max_seq
        names = ", ".join(sorted({Path(p).name for p in matching_paths}))
        reasons.append(rule.message.format(paths=names))
    if not reasons:
        return None
    state["done_warned"] = done_warned
    write_state(session, state)
    return {"decision": "block", "reason": "\n\n".join(reasons)}


def compile_rules(dest: Path) -> int:
    doc = load_yaml_doc(bundled_rules_path())
    if not doc:
        return 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    return 0


def main(argv: list[str]) -> int:
    if "--compile-rules" in argv:
        idx = argv.index("--compile-rules")
        if idx + 1 >= len(argv):
            return 2
        return compile_rules(Path(argv[idx + 1]))
    if os.environ.get("SKILL_AUTO_LOADER_OFF") == "1":
        return 0
    mode = "edit"
    if "--mode" in argv:
        idx = argv.index("--mode")
        if idx + 1 < len(argv):
            mode = argv[idx + 1]
    try:
        call = as_object(parse_json(sys.stdin.read() or "{}"))
        if not call:
            return 0
        if mode == "read":
            return handle_read(call)
        if mode == "after":
            decision = handle_after(call)
            if decision is not None:
                print(json.dumps(decision))
            return 0
        if mode == "done":
            decision = handle_done(call)
            if decision is not None:
                print(json.dumps(decision))
            return 0
        if mode == "shell":
            message = handle_shell(call)
        else:
            message = handle_edit(call)
    except (OSError, ValueError, TypeError):
        return 0
    if message:
        print(message, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
