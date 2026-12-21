---
description: "Turn a free-form request into a one-off ostler story under a followups epic and dispatch a coder run on it"
---

# Dispatch a one-off story to coder

The request describes one unit of work to hand to `coder`. It may also name an epic, a base branch, a target environment, an operator mode, or ask to fire and forget.

Read {{ skill_link("ostler-cli") }}, {{ skill_link("story-writing") }}, {{ skill_link("commit") }}, and {{ skill_link("workhorse-operate") }} as each step calls for them.

## 1. Ground the request in the book

Search the service books, decisions, and product pages from the code checkout before creating files:

```bash
ostler search '<3-6 words naming the behaviour>'
```

Read source only to confirm where the work starts. Ask now if a product conflict or an underspecified choice would change what `coder` builds. When the gap is minor, state the assumption and continue.

Done when every touched surface maps to a book element or code starting point and no product conflict remains open.

## 2. Pick or create a `followups: true` epic

```bash
ostler list --type epic --json
```

Use the epic the request named, or reuse an existing `followups: true` epic. A `followups: true` epic needs no milestone, no seeds, and no epic narrative, and `ostler doctor` rejects placing one in a milestone.

When none exists, create one and add `followups: true` to its YAML frontmatter:

```bash
ostler create epic ad-hoc --title "Ad-hoc requests" --json
ostler path epic ad-hoc
```

Done when `ostler path epic <epic>` resolves to the named epic or a `followups: true` epic.

## 3. Mint and write the story

Allocate the story ID and scaffold `story.md` through `ostler`:

```bash
ostler create story <epic> <story-slug> --title "<subject and change>" --json
ostler path story <story-id>
```

Keep the returned `<story-id>`. Write `story.md` to the bar of {{ skill_link("story-writing") }} (`Context`, `Acceptance criteria`, and `Technical notes`), linking the book elements or design pages from step 1 and leaving `## Dependencies` as `(none)`.

```bash
ostler doctor --epic <epic>
```

Done when `ostler doctor --epic <epic>` exits 0.

## 4. Commit the story on the artifacts trunk

`coder` cuts its `story/<story-id>` book branch from the artifacts trunk, so an uncommitted story is absent from the run's book worktree.

Following {{ skill_link("commit") }}, stage `epic.md` and `story.md` by explicit path and commit them on the artifacts repository trunk. When the code repository sets `book.home: repo` in `agents.yml`, commit them on the code repository trunk instead.

Done when `git status --porcelain` shows neither file modified or untracked on that trunk.

## 5. Start `groom` and enqueue `coder` in story mode

Start `groom serve` before enqueueing. A run probes the collector once at process start and reports nothing if `groom` was down.

```bash
curl -s -o /dev/null http://127.0.0.1:8787/ || setsid nohup groom serve > groom.log 2>&1 < /dev/null &
```

Enqueue one `coder` run with typed workflow flags. Pass both `--mode story` and `--story <story-id>`, because `mode` defaults to `"all"` and `coder` refuses `mode="all"` when `story` is set. Leave out `--worktree`, because `coder` cuts `story/<story-id>` worktrees itself and leaves your checkout untouched.

```bash
groom dispatch enqueue coder \
  --dir <code-checkout> \
  --mode story \
  --story <story-id> \
  --run-id coder-<story-id> \
  --json
```

Add `--base-branch <branch>`, `--target-env local|dev`, `--operator-mode auto|human|operator`, or `--turn-minutes <N>` only when the request asks for them. Run `groom dispatch enqueue coder --help` to check all declared flags.

Done when `enqueue` exits 0 and returns `run_id`.

## 6. Watch the run or hand back

Attend the run through the `groom` MCP channel as {{ skill_link("workhorse-operate") }} describes: call `watch(run_id, every_minutes=30)` once, then `await_update()` until the run ends. On each wake, inspect `groom status --run <run_id>` and answer gates through `reply(run_id, text, gate_path=...)`.

When the request asks to fire and forget, skip watching and report the story ID, epic, `story.md` path, and `run_id`.
