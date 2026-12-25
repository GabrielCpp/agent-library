---
description: "Review a pull request, verify every finding and human comment against code and long-run design health, and fix only what holds."
---

Review a pull request, evaluate every automated finding and human comment against evidence and long-run code health, and fix what holds.

The request names the pull request by URL or number. With no name, it is the current branch's pull request. Below it is called the pull request.

## 1. Review and gather context

Load the skills the repository's instruction files name for the touched paths.{% if has_skill("change-review") %} Load {{ skill_link("change-review") }} before inspecting the diff.{% endif %}

Query project memory when `ostler` is available. Run `ostler search` for each changed capability, endpoint, event, component or domain term, and read matching product pages or service decisions. Run `ostler book search` and `ostler book explain` when the workspace keeps service books.

Invoke the `code-review` skill on the pull request with the Skill tool and args `high <pr>`. Always pass the level because omitting it reuses the previous level. Keep the findings it returns on the work list and do not post comments.

List unresolved review threads on the pull request with `gh api graphql` on `reviewThreads` where `isResolved` is `false`. Add each human reviewer's comment to the work list with its author and thread id. Treat every comment as an unverified claim to test against the code, never as an order to obey blindly.

Run the ten structural checks from `change-review` across the diff and its direct blast radius:

1. **Blast radius.** Inspect direct callers of changed signatures, sibling handlers in the same module, every switch or lookup table on a touched enum or union, and shared helpers or test doubles whose contract moved.
2. **Trust boundary.** Verify every read or write keyed by caller input binds that key to the authenticated caller before the operation runs and returns indistinguishable errors for missing and unauthorized items.
3. **Authorization completeness.** Verify every branch of a dispatch checks the narrowest permission for its target type, defaults deny, and edge guards match downstream service checks.
4. **Idempotency and delivery.** Verify every queue, stream or webhook handler guards datastore writes against duplicate delivery and reads persisted decisions instead of live flags or mutable state on redelivery.
5. **Lifecycle and state scoping.** Verify subscriptions, timers, controllers and session caches clean up on unmount, logout and tenant or account switch, and verify view state binds to item identity rather than list index.
6. **Completeness across variants.** Search the whole tree when the diff adds or changes a variant, status, capability or mapping entry so no registry, serializer, switch or exhaustiveness test misses it.
7. **Reuse and single source of truth.** Search the whole tree by name, domain terms and signature shape before keeping newly added helpers, constants, components or mappers.
8. **Cross-repo contracts.** Check sibling repositories in the workspace when behavior depends on shared schemas, infrastructure configuration, role definitions or client consumers. Put claims you cannot settle locally under user decisions in step 7 with the repository named.
9. **Test strength.** Verify tests exercise real production wiring and exact expected sets rather than permissive subsets, tautological mock assertions or weakened expectations.
10. **Tech-debt balance.** Protect cohesive design. Keep root-cause cleanups in touched files together with the change rather than splitting coherent work into micro pull requests. Reject symptom patches that pile branches, flags or duplicate paths onto a broken boundary.

## 2. Gather the goal

Read what the pull request is meant to achieve before judging any finding:

- Read the pull request title, description and linked story or epic from the branch or `ostler` workspace, including both `## Acceptance Criteria` and `## Non-Functional Acceptance Criteria`.
- Read the repository's instruction files and load the skills they name for the touched paths.

Write the goal in two sentences. Compare every later judgement against that goal, against any refactoring, consolidation, compatibility or performance obligations in `## Non-Functional Acceptance Criteria`, and against long-run maintainability.

The goal is the behavior the product needs, not the plan's line-by-line guess. A finding that exposes a defect the plan prescribed is still a real defect. A finding the story explicitly defers to a named follow-up story with a clean boundary is out of scope, so record it as skipped and name that story.

## 3. Isolate the work

Work on the pull request's head branch and never create a new branch. Read the branch name with `gh pr view <pr> --json headRefName -q .headRefName`, then run `git fetch origin <branch>`.

Create a worktree under `$HOME/Documents/worktrees` with `git worktree add <path> <branch>`, or use `git worktree add --detach <path> origin/<branch>` when another checkout holds the branch. Never edit the user's working tree. Run every later step inside the worktree.

## 4. Correctness findings that a test can reproduce

Route every finding that claims wrong user-visible or caller-visible behavior through a test first:

1. Write the smallest test that fails because of the defect while following the repository's test skill.
2. Run the test. Discard an automated finding as `not reproduced` when the test reaches the path and passes. Keep a human comment that fails to reproduce for step 5 so you present the passing test to the user before declining it.
3. Mark the finding `unproven` when the test requires infrastructure unavailable on this machine, and carry it into step 5 instead of dropping it.
4. Fix the defect at its root cause when the test fails, run the test to green, and keep the test.

Never edit production code for a reproducible correctness finding before watching its test fail.

## 5. Structure, tech debt and human comments

Fix written rule breaks in the repository's instruction files, installed skills, service books or `ostler` decisions unless a named story owns the migration. Fix comments or docs that state behavior the code lacks. Quote the violated rule or contradicting line.

Judge every structural finding, `unproven` claim and human reviewer comment with `vet-proposal`, `isolating-causes` and `root-cause`:

- **Verify the premise first.** Read the code, tests, docs and sibling repositories the comment or finding cites. Check whether the claim holds in this framework, runtime and architecture.
- **Weigh long-run tech debt.** Fix root-cause structural debt in files this pull request already reshapes when the fix is bounded and makes the module simpler, rather than leaving half-migrated patterns or filing micro follow-ups nobody will schedule. Refuse changes that add a symptom workaround, duplicate an abstraction, weaken a boundary or split a cohesive refactor into artificial micro pull requests.
- **Handle human comments explicitly.** Never silently skip a human reviewer's comment, and never blindly implement a comment that fails verification or increases tech debt. Implement the comment at its root cause when its premise holds and improves the design. Leave the code untouched when the comment is wrong, impossible in the stack or harmful to maintainability, and place it under decisions for the user in step 7 with file-and-line evidence and a concise draft reply.

Cite concrete evidence for every skip reason: a file and line, a passing test, an `ostler` decision or a named follow-up story. Never cite "existing code does the same thing", unverified runtime guesses, or strawman designs the finding never proposed.

## 6. Verify and commit

- Run the tests of the code you changed, and fix anything red.
- Create one commit per cohesive fix following the repository's commit conventions.
- Run `farrier checks all` once after the last commit, repair everything it reports and commit the repair.
- Stop before pushing. Present the report and wait for user approval before running `git push origin HEAD:<branch>`. Never force-push. Rebase on `origin/<branch>` and rerun verification when the remote moved.

## 7. Report

Print one table with one row per finding or thread: item, source, outcome, and a one-sentence evidence summary. List every human comment you recommend declining next, each with the verified evidence and drafted reply so the user can approve or override in one glance. Print the worktree path and lock it with `git worktree lock --reason` until pushed or removed.

## 8. Record skipped automated findings in the pull request description

Record skipped or `not reproduced` automated findings in the pull request body once the user approves updating the pull request, so later review passes do not re-raise settled noise:

1. Read the current body with `gh pr view <pr> --json body -q .body`.
2. Build a section delimited by `<!-- review-fix-pr:start -->` and `<!-- review-fix-pr:end -->`:

```
## Review findings not fixed

| Finding | Reason |
|---|---|
| <finding in one line, with file:line> | <evidence-backed reason in one sentence> |
```

3. Replace the existing delimited block when present, or append it to the body otherwise. Remove the block when zero skipped findings remain.
4. Re-verify any pre-existing rows against the current code before keeping them, and delete rows whose evidence no longer holds.
5. Apply the updated body with `gh pr edit <pr> --body-file <file>`.
