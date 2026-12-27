---
description: "Take a plan as the goal and implement it right here on the checked-out branch with no worktree and no branch switch."
---

# Implement a plan, here, on the branch you are on

The plan below is the goal for this session, and this checkout is where it gets built.
No worktree, no new branch, no `git switch` — the work lands on whatever branch is
currently checked out, which is a decision the operator already made by checking it out.

The request gives the plan as a path or as prose. Below it is called the plan.

## 1. Make the plan the goal

Read the plan named above. If the request gives a path, read the file; if it gives prose,
that prose is the plan. Then, before touching anything, write down for yourself:

- **the goal** — one sentence saying what is true when this is done;
- **the definition of done** — the checks that decide it: the tests that must pass, the
  gate this repo runs ({{ template.repo_gate | default("the command its README or Makefile names") }}),
  and any behaviour you must actually observe rather than infer;
- **the order** — the plan's steps as you will do them, with anything the plan left
  ambiguous called out now rather than discovered at step six.

If the plan is underspecified in a way that changes what you would build, ask **now**,
before the first edit. If it is merely thin, state the assumption you are proceeding
under and keep going — do not stall on a question you can answer yourself.

The plan is the scope. Do not widen it because you noticed something adjacent, and do
not narrow it because a step looks hard.

## 2. Find out who else is in this tree

Working in place means you are not alone in it. A concurrent agent, a background run, or
the human may own some of these paths, and there is no fresh checkout insulating you
from them.

```bash
git branch --show-current            # where the work is about to land
git status --porcelain               # what is already uncommitted, and whose
git log --oneline -5                 # what this branch is
```

Read that output before editing:

- **Anything already uncommitted is not yours.** Do not commit it, do not revert it, do
  not stash it — a stash makes someone else's work vanish from *their* `git status`.
  Work around it, and say so if it genuinely blocks you.
- **Check the branch is the one the plan belongs on.** If the plan should land somewhere
  else, say so and stop — switching branches under a dirty tree is exactly the move this
  variant exists to avoid. Cutting a worktree is the other variant's job.
- **If a long-running process is reading these files** — a workflow run, a dev server, a
  watcher — know that your edits reach it mid-flight, and say what you are about to
  touch.

## 3. Take the baseline before you change anything

```bash
{{ template.repo_gate_command | default("# the gate this repo names in its README") }}
```

On the unmodified tree, now. A green baseline is what makes the first red result mean
something. If the baseline is already red, say so and decide deliberately whether to
proceed — you cannot otherwise tell your breakage from the one that was already there.

## 4. Drive the plan

Load {{ skill_link("drive-plan") }} and follow all six steps on this branch: interrogate the
plan against the live tree, lock slices and cases, build red to green, run fresh-context
adversarial verification, run the bounded repair loop with fresh re-review, and cut the diff
with boundary proof before handoff.

When committing green slices on this branch, stage by explicit path under {{ skill_link("commit") }}.
Staging by explicit path keeps `git add -A` from sweeping up the uncommitted work from step 2.
Push over HTTPS with `gh` holding the credential, never the remote's `git@` URL.

## 5. Hand back

Include the traceable handoff from {{ skill_link("drive-plan") }} step 6, plus the branch,
the commits landed, whether they are pushed, and any uncommitted files remaining in the tree
with which ones are yours.
