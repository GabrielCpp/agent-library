"""Guard `ai-artifacts` against raw Markdown writes and non-canonical paths.

Enforces the single-source-of-truth layout for `ai-artifacts`:
- Only HTML mockups (`products/<p>/mockups/<slug>/*.html` + sibling visual assets),
  executable service book files (`services/<repo>/<svc>/**/*.py` + fixtures/decisions),
  `notes/**`, story `spec/**`, and repo config files are free-form editable.
- Managed Markdown (`manuals/<slug>/*.md`, `features/**/*.md`, `milestones/NNNN-*/milestone.md`,
  `milestones/NNNN-*/{grills,decisions}/*.md`, `services/<repo>/systems/**/*.md`,
  `epics/**/epic.md`, `epics/**/stories/*/{story,context}.md`) must be created or edited
  through `ostler` commands so frontmatter, links, and milestone registration stay in sync.
- Forbidden paths (flat `manuals/<slug>.md`, flat `mockups/<slug>.html`, retired
  `milestones/NNNN-*/target/**`, stray milestone files, unknown top-level folders) are
  always blocked.

Set `CLAUDE_ARTIFACTS_GUARD_OFF=1` or `CLAUDE_FORBIDDEN_SHAPES_OFF=1` to disable.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import check_no_comments as comments

PathClass = Literal["freeform", "managed_markdown", "forbidden"]

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_MILESTONE_DIR_RE = re.compile(r"^\d{4}-[a-z0-9][a-z0-9-]*$")
_ROOT_CONFIG_FILES = frozenset({".agent-checks.toml", ".gitignore", "README.md", "AGENTS.md", "CLAUDE.md"})
_ROOT_HIDDEN_DIRS = frozenset({".agents", ".claude", ".git", ".github"})
_SERVICE_BOOK_FILENAMES = frozenset({"STAMPS", "Dockerfile", ".gitignore"})
_SERVICE_BOOK_SUFFIXES = (".py", ".json", ".yaml", ".yml", ".toml", ".j2", ".txt", ".png", ".jpg", ".sh")
_REDIRECT_RE = re.compile(r"(?:^|[\s;|&])(?:\d?>>?)\s*(['\"]?)([^\s;|&'\"<>]+)\1")
_MD_LINK_FULL_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_INLINE_CODE_RE = re.compile(r"`[^`]+`")
_USE_CASE_CODE_RE = re.compile(r"\b((?:[A-Z]+-)?U\d+)\b")
_BARE_UC_LABEL_RE = re.compile(r"^\s*((?:[A-Z]+-)?U\d+)\.?\s*$")

SNAPSHOTS = Path(os.environ.get("TMPDIR", "/tmp"), "forbidden-shapes-artifacts")


@dataclass(frozen=True)
class PathVerdict:
    path: str
    kind: PathClass
    reason: str
    hint: str = ""


def _off() -> bool:
    return bool(os.environ.get("CLAUDE_ARTIFACTS_GUARD_OFF") or os.environ.get("CLAUDE_FORBIDDEN_SHAPES_OFF"))


def _default_config_path() -> Path:
    if raw := os.environ.get("STABLEMATE_CONFIG"):
        return Path(raw).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "stablemate" / "config.toml"
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "stablemate" / "config.toml"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "stablemate" / "config.toml"


def artifacts_root() -> Path | None:
    """Resolve the configured `ai-artifacts` directory, or None if unconfigured."""
    if env_dir := os.environ.get("STABLEMATE_ARTIFACTS_DIR"):
        return Path(env_dir).expanduser().resolve()
    cfg = _default_config_path()
    if not cfg.is_file():
        return None
    try:
        data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    raw = data.get("artifacts_dir")
    if not isinstance(raw, str) or not raw.strip():
        ostler_cfg = data.get("ostler")
        raw = ostler_cfg.get("artifacts_dir") if isinstance(ostler_cfg, dict) else None
    if isinstance(raw, str) and raw.strip():
        return Path(raw).expanduser().resolve()
    return None


def _worktree_rel_if_artifacts(target: Path, root: Path) -> tuple[Path, str] | None:
    """Return `(repo_root, rel_posix)` if *target* is under *root* (or a worktree of *root*), else None."""
    try:
        return root, target.relative_to(root).as_posix()
    except ValueError:
        pass
    main_git = (root / ".git").resolve()
    if not main_git.is_dir():
        return None
    worktrees_dir = main_git / "worktrees"
    if not worktrees_dir.is_dir():
        return None
    probe = target if target.is_dir() else target.parent
    for parent in (probe, *probe.parents):
        dot_git = parent / ".git"
        if dot_git.is_file():
            try:
                first = dot_git.read_text(encoding="utf-8").splitlines()[0].strip()
            except (OSError, IndexError):
                return None
            if first.startswith("gitdir:"):
                gitdir = Path(first.removeprefix("gitdir:").strip())
                if not gitdir.is_absolute():
                    gitdir = (parent / gitdir).resolve()
                else:
                    gitdir = gitdir.resolve()
                if gitdir.is_relative_to(worktrees_dir):
                    return parent.resolve(), target.relative_to(parent).as_posix()
            return None
        if dot_git.is_dir():
            return None
    return None


def classify_artifacts_path(rel_posix: str, *, root: Path | None = None) -> PathVerdict:
    """Classify *rel_posix* inside `ai-artifacts` as `freeform`, `managed_markdown`, or `forbidden`."""
    clean = rel_posix.strip().lstrip("/")
    if not clean:
        return PathVerdict(clean, "forbidden", "empty path inside ai-artifacts")
    parts = clean.split("/")
    top = parts[0]

    if len(parts) == 1 and top in _ROOT_CONFIG_FILES:
        return PathVerdict(clean, "freeform", "repository configuration file")
    if top in _ROOT_HIDDEN_DIRS:
        return PathVerdict(clean, "freeform", "tool metadata directory")
    if top == "notes":
        return PathVerdict(clean, "freeform", "untracked working notes")
    if top in ("company", "team"):
        if parts[-1].endswith(".md"):
            return PathVerdict(clean, "managed_markdown", f"{top}-level policy page")
        return PathVerdict(clean, "forbidden", f"only `.md` pages are allowed under `{top}/`")
    if top == "backlogs":
        if len(parts) >= 4 and parts[-1] == "record.md":
            return PathVerdict(clean, "managed_markdown", "backlog record managed by ostler", "Run `ostler backlog add|adopt|prune`.")
        return PathVerdict(clean, "forbidden", f"unexpected path `{clean}` under `backlogs/` (expected `backlogs/<repo>/<svc>/<slug>/record.md`)")

    if top == "products":
        return _classify_product(clean, parts, root=root)
    if top == "services":
        return _classify_service(clean, parts)
    if top == "epics":
        return _classify_epic(clean, parts)

    return PathVerdict(
        clean,
        "forbidden",
        f"unknown top-level folder `{top}` in ai-artifacts (allowed: products, services, epics, backlogs, notes, company, team)",
        "Use an `ostler` command so artifacts stay inside the canonical schema.",
    )


def _classify_product(clean: str, parts: list[str], *, root: Path | None = None) -> PathVerdict:
    if len(parts) < 3:
        return PathVerdict(clean, "forbidden", "files under `products/` must live inside `products/<product>/`")
    product, area = parts[1], parts[2]
    if not _SLUG_RE.match(product):
        return PathVerdict(clean, "forbidden", f"invalid product slug `{product}`")

    if len(parts) == 3 and area == "product.md":
        return PathVerdict(
            clean,
            "managed_markdown",
            "product root page is managed Markdown",
            "Edit `product.md` through `ostler`.",
        )

    if area == "manuals":
        if len(parts) == 4 and parts[3].endswith(".md"):
            slug = parts[3].removesuffix(".md")
            return PathVerdict(
                clean,
                "forbidden",
                f"flat manual `{clean}` is forbidden; every manual lives in `manuals/<slug>/manual.md`",
                f"Run `ostler manual create {slug} --services <book> ...` (pass full body on stdin).",
            )
        if len(parts) == 5 and _SLUG_RE.match(parts[3]) and parts[4].endswith(".md"):
            return PathVerdict(
                clean,
                "managed_markdown",
                "manual markdown is managed by ostler for frontmatter and link bookkeeping",
                f"Run `ostler manual create|edit {parts[3]} ...` (pass full body on stdin).",
            )
        return PathVerdict(
            clean,
            "forbidden",
            f"unexpected path under manuals: `{clean}` (expected `products/<p>/manuals/<slug>/manual.md` or sibling `.md`)",
            "Run `ostler manual create <slug> ...`.",
        )

    if area == "mockups":
        if len(parts) == 4 and parts[3].endswith(".html"):
            slug = parts[3].removesuffix(".html")
            return PathVerdict(
                clean,
                "forbidden",
                f"flat mockup `{clean}` is forbidden; every mockup lives in `mockups/<slug>/mockup.html`",
                f"Run `ostler mockup init {slug} --milestone <m>` then edit `mockup.html`.",
            )
        if len(parts) == 5 and _SLUG_RE.match(parts[3]) and parts[4].endswith((".html", ".css", ".svg", ".png")):
            return PathVerdict(clean, "freeform", "mockup folder asset is free-form editable")
        return PathVerdict(
            clean,
            "forbidden",
            f"unexpected path under mockups: `{clean}` (expected `products/<p>/mockups/<slug>/mockup.html` or sibling)",
            "Run `ostler mockup init <slug> --milestone <m>`.",
        )

    if area == "features":
        if not parts[-1].endswith(".md"):
            return PathVerdict(clean, "forbidden", f"only `.md` pages are allowed under `products/{product}/features/`")
        if len(parts) == 4:
            slug = parts[3].removesuffix(".md")
            return PathVerdict(
                clean,
                "forbidden",
                f"flat feature page `{clean}` is forbidden; every product page lives in `features/<slug>/page.md` (nested folders allowed)",
                f"Run `ostler feature create {slug} --title ...` (pass full body on stdin).",
            )
        folders = parts[3:-1]
        if any(not _SLUG_RE.match(seg) for seg in folders):
            return PathVerdict(clean, "forbidden", f"invalid feature folder segment in `{clean}`")
        slug_path = "/".join(folders)
        if parts[-1] == "page.md":
            return PathVerdict(
                clean,
                "managed_markdown",
                "product feature and domain design pages are managed by ostler",
                f"Run `ostler feature create|edit {slug_path} --title ...` (pass full body on stdin).",
            )
        has_sibling_page = root is not None and (root / Path(*parts[:-1]) / "page.md").is_file()
        if has_sibling_page:
            ver = parts[-1].removesuffix(".md")
            return PathVerdict(
                clean,
                "managed_markdown",
                "versioned product feature page is managed by ostler",
                f"Run `ostler feature create|edit {slug_path} --version {ver} ...` (pass full body on stdin).",
            )
        stem = parts[-1].removesuffix(".md")
        return PathVerdict(
            clean,
            "forbidden",
            f"flat feature page `{clean}` is forbidden; every product page lives in `features/<slug-path>/page.md` (only sibling versions sit beside an existing `page.md`)",
            f"Run `ostler feature create {slug_path}/{stem} --title ...` (pass full body on stdin).",
        )

    if area == "milestones":
        if len(parts) < 5 or not _MILESTONE_DIR_RE.match(parts[3]):
            return PathVerdict(
                clean,
                "forbidden",
                f"milestone path `{clean}` must live under `milestones/NNNN-<slug>/`",
                "Run `ostler create milestone <slug> --title ...`.",
            )
        sub = parts[4]
        if len(parts) == 5 and sub == "milestone.md":
            return PathVerdict(
                clean,
                "managed_markdown",
                "milestone contract is managed by ostler",
                "Run `ostler create milestone` or `ostler milestone register|epics ...`.",
            )
        if len(parts) == 6 and sub in ("grills", "decisions") and parts[5].endswith(".md"):
            return PathVerdict(
                clean,
                "managed_markdown",
                f"milestone `{sub}/` records are managed by ostler",
                f"Run `ostler milestone {sub[:-1]} <milestone> <topic>` (pass full body on stdin).",
            )
        if sub == "target":
            return PathVerdict(
                clean,
                "forbidden",
                "milestones no longer hold a `target/` copy; manuals, mockups, features, and systems live in their canonical product/service folders",
                "Use `ostler manual|feature|system create --milestone <m>` and `ostler mockup init --milestone <m>`.",
            )
        return PathVerdict(
            clean,
            "forbidden",
            f"milestones hold only `milestone.md`, `grills/`, and `decisions/` (got `{clean}`)",
            "Register manuals, mockups, features, and system pages via `ostler milestone register`.",
        )

    return PathVerdict(
        clean,
        "forbidden",
        f"unknown folder `{area}` under `products/{product}/` (allowed: manuals, mockups, features, milestones)",
    )


def _classify_service(clean: str, parts: list[str]) -> PathVerdict:
    if len(parts) < 3:
        return PathVerdict(clean, "forbidden", "files under `services/` must live inside `services/<repo>/`")
    if len(parts) == 3 and parts[2] == "product.yml":
        return PathVerdict(
            clean,
            "managed_markdown",
            "repo-to-product binding is managed by ostler",
            "Run `ostler milestone bind-product`.",
        )
    if parts[2] == "systems":
        if parts[-1].endswith(".md"):
            return PathVerdict(
                clean,
                "managed_markdown",
                "system design pages are managed by ostler for tree and contract bookkeeping",
                "Run `ostler system create|edit <path> ...` (pass full body on stdin).",
            )
        return PathVerdict(clean, "forbidden", f"only `.md` pages are allowed under `services/{parts[1]}/systems/`")
    if parts[-1] in _SERVICE_BOOK_FILENAMES or parts[-1].endswith(_SERVICE_BOOK_SUFFIXES):
        return PathVerdict(clean, "freeform", "executable service book file")
    if "decisions" in parts and parts[-1].endswith(".md"):
        return PathVerdict(clean, "freeform", "service book decision record")
    return PathVerdict(clean, "forbidden", f"unexpected file `{clean}` under `services/`")


def _classify_epic(clean: str, parts: list[str]) -> PathVerdict:
    if "spec" in parts:
        return PathVerdict(clean, "freeform", "story spec working artifact")
    if len(parts) == 3 and parts[2] == "epic.md":
        return PathVerdict(
            clean,
            "managed_markdown",
            "epic file is managed by ostler",
            "Run `ostler create epic` / `ostler update epic`.",
        )
    if len(parts) == 5 and parts[2] == "stories" and parts[4] == "notes.md":
        return PathVerdict(clean, "freeform", "story working notes")
    if len(parts) == 5 and parts[2] == "stories" and parts[4] in ("story.md", "context.md"):
        return PathVerdict(
            clean,
            "managed_markdown",
            "story file is managed by ostler",
            "Run `ostler create story` / `ostler story edit` / `ostler set-status`.",
        )
    return PathVerdict(clean, "forbidden", f"unexpected path `{clean}` under `epics/`")


def _resolve_path(raw: str, cwd: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw))
    candidate = Path(expanded)
    if not candidate.is_absolute():
        candidate = Path(cwd) / candidate
    return candidate.resolve()


def _format_denial(verdict: PathVerdict, *, direct: bool) -> str:
    prefix = (
        f"Refusing direct write to managed artifact `{verdict.path}`: {verdict.reason}."
        if direct and verdict.kind == "managed_markdown"
        else f"Refusing non-canonical ai-artifacts path `{verdict.path}`: {verdict.reason}."
    )
    if verdict.hint:
        return f"{prefix} {verdict.hint}"
    return prefix


def _payload_target_paths(payload: dict[str, object]) -> list[str]:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    tool = payload.get("tool_name")
    targets: list[str] = []
    if tool in ("Write", "Edit", "MultiEdit"):
        raw = tool_input.get("file_path")
        if isinstance(raw, str):
            targets.append(raw)
    elif tool == "Bash":
        command = tool_input.get("command")
        if isinstance(command, str):
            if comments.PATCH_OPENING in command:
                for raw, _, _ in comments.patch_sections(command):
                    targets.append(raw)
            for raw, _ in comments.heredoc_writes(command):
                targets.append(raw)
            for match in _REDIRECT_RE.finditer(command):
                candidate = match.group(2)
                if candidate not in ("/dev/null", "&1", "&2"):
                    targets.append(candidate)
    return targets


def hook_decision(payload: dict[str, object]) -> str | None:
    """PreToolUse guard blocking direct writes to managed/forbidden `ai-artifacts` paths."""
    if _off():
        return None
    root = artifacts_root()
    if root is None:
        return None
    cwd = payload.get("cwd")
    cwd_str = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    for raw in _payload_target_paths(payload):
        target = _resolve_path(raw, cwd_str)
        hit = _worktree_rel_if_artifacts(target, root)
        if hit is None:
            continue
        repo_root, rel = hit
        verdict = classify_artifacts_path(rel, root=repo_root)
        if verdict.kind in ("forbidden", "managed_markdown"):
            return _format_denial(verdict, direct=True)
    return None


def _git_dirty_state(repo: Path) -> dict[str, float]:
    """Return `{rel_posix: mtime}` for every modified or untracked existing file in *repo*."""
    if not repo.is_dir():
        return {}
    done = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain=v1", "-z", "-uall"],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0 or not done.stdout:
        return {}
    state: dict[str, float] = {}
    tokens = done.stdout.split("\0")
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if len(entry) < 4:
            continue
        code, rel = entry[:2], entry[3:]
        if "R" in code or "C" in code:
            idx += 1
        full = repo / rel
        if full.is_file():
            try:
                state[rel] = full.stat().st_mtime
            except OSError:
                pass
    return state


def _snapshot_file(payload: dict[str, object]) -> Path | None:
    call = payload.get("tool_use_id")
    if isinstance(call, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", call):
        return SNAPSHOTS / f"{call}.json"
    return None


def _candidate_repos(payload: dict[str, object], root: Path) -> list[Path]:
    repos = [root]
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd:
        cwd_path = Path(cwd).resolve()
        if _worktree_rel_if_artifacts(cwd_path, root) is not None:
            top = subprocess.run(
                ["git", "-C", str(cwd_path), "rev-parse", "--show-toplevel"],
                capture_output=True,
                text=True,
                check=False,
            )
            if top.returncode == 0 and top.stdout.strip():
                wt = Path(top.stdout.strip()).resolve()
                if wt not in repos:
                    repos.append(wt)
    return repos


def snapshot(payload: dict[str, object]) -> None:
    """Record existing dirty files in `ai-artifacts` before a Bash call so untouched files pass."""
    if _off() or payload.get("tool_name") != "Bash":
        return
    root = artifacts_root()
    target = _snapshot_file(payload)
    if root is None or target is None:
        return
    held = {str(repo): _git_dirty_state(repo) for repo in _candidate_repos(payload, root)}
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(held), encoding="utf-8")


def _manual_bare_uc_issue(repo: Path, rel: str) -> str | None:
    full = repo / rel
    try:
        lines = full.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    in_fm = bool(lines and lines[0].strip() == "---")
    fenced = False
    for lineno, line in enumerate(lines, 1):
        if lineno == 1 and in_fm:
            continue
        if in_fm:
            if line.strip() == "---":
                in_fm = False
            continue
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith("#"):
            continue
        for match in _MD_LINK_FULL_RE.finditer(line):
            if bare := _BARE_UC_LABEL_RE.match(match.group(1)):
                code = bare.group(1)
                return (
                    f"{rel}:{lineno}: link `[{match.group(1)}]({match.group(2)})` must include a "
                    f"descriptive caption explaining what `{code}` is."
                )
        plain = _INLINE_CODE_RE.sub(" ", _MD_LINK_FULL_RE.sub(" ", line))
        for code in dict.fromkeys(_USE_CASE_CODE_RE.findall(plain)):
            return (
                f"{rel}:{lineno}: bare use-case reference `{code}` in manual must be a captioned "
                f"Markdown link (e.g. `[{code}. <caption text>](<manual>.md#<anchor>)`)."
            )
    return None


def _check_changed_paths(repo: Path, rels: list[str]) -> str | None:
    for rel in sorted(rels):
        verdict = classify_artifacts_path(rel, root=repo)
        if verdict.kind == "forbidden":
            return _format_denial(verdict, direct=False)
        parts = rel.split("/")
        if len(parts) == 5 and parts[0] == "products" and parts[2] == "manuals" and parts[4].endswith(".md"):
            if issue := _manual_bare_uc_issue(repo, rel):
                return f"Refusing invalid manual update in `{rel}`: {issue}"
    return None


def tool_after_decision(payload: dict[str, object]) -> str | None:
    """PostToolUse guard verifying a Bash command did not leave forbidden files in `ai-artifacts`."""
    if _off():
        return None
    root = artifacts_root()
    if root is None:
        return None
    held: dict[str, dict[str, float]] = {}
    snap = _snapshot_file(payload)
    if snap is not None and snap.is_file():
        try:
            held = json.loads(snap.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            held = {}
        snap.unlink(missing_ok=True)
    for repo in _candidate_repos(payload, root):
        before = held.get(str(repo), {})
        after = _git_dirty_state(repo)
        touched = [rel for rel, mtime in after.items() if rel not in before or before[rel] != mtime]
        if reason := _check_changed_paths(repo, touched):
            return reason
    return None


def after_decision(payload: dict[str, object]) -> str | None:
    """Stop guard checking the active `ai-artifacts` worktree when `cwd` is inside it."""
    if _off() or payload.get("stop_hook_active"):
        return None
    root = artifacts_root()
    cwd = payload.get("cwd")
    if root is None or not isinstance(cwd, str) or not cwd:
        return None
    cwd_path = Path(cwd).resolve()
    if _worktree_rel_if_artifacts(cwd_path, root) is None:
        return None
    top = subprocess.run(
        ["git", "-C", str(cwd_path), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if top.returncode != 0 or not top.stdout.strip():
        return None
    repo = Path(top.stdout.strip()).resolve()
    return _check_changed_paths(repo, list(_git_dirty_state(repo)))
