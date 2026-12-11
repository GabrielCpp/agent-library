---
description: "Review a pull request, keep only verified correctness findings and rule breaks, and post each with its proof."
---

Review a pull request, keep only the correctness findings a test proves and the written rule breaks, and post each on the pull request.

The request names the pull request by URL or number. With no name, it is the current branch's pull request. Below it is called the pull request.

## 1. Gather context and run the review

Load the skills the repository's instruction files name for the touched paths.{% if has_skill("change-review") %} Load {{ skill_link("change-review") }} before inspecting the diff.{% endif %}

Query project memory when `ostler` is available. Run `ostler search` for each changed capability, endpoint, event, component or domain term, and read matching product pages or service decisions. Run `ostler book search` and `ostler book explain` when the workspace keeps service books. Treat documented invariants and recorded architectural decisions as written rules.

Invoke the `code-review` skill on the pull request with the Skill tool and args `high <pr>`. Always pass the level because omitting it reuses the previous level. Do not pass `--comment` or `--fix`. Keep the findings it returns on the work list.

List unresolved review threads on the pull request with `gh api graphql` on `reviewThreads` where `isResolved` is `false`. Add each human reviewer's comment to the work list with its author so you verify claims before duplicating or contradicting them.

Run the ten structural checks from `change-review` across the diff and its direct blast radius:

1. **Blast radius.** Read direct callers of changed signatures, sibling handlers in the same module, every switch or lookup table on a touched enum or union, and shared helpers or test doubles whose contract moved.
2. **Trust boundary.** Verify every read or write keyed by caller input binds that key to the authenticated caller before the operation runs and returns indistinguishable errors for missing and unauthorized items.
3. **Authorization completeness.** Verify every branch of a dispatch checks the narrowest permission for its target type, defaults deny, and edge guards match downstream service checks.
4. **Idempotency and delivery.** Verify every queue, stream or webhook handler guards datastore writes against duplicate delivery and reads persisted decisions instead of live flags or mutable state on redelivery.
5. **Lifecycle and state scoping.** Verify subscriptions, timers, controllers and session caches clean up on unmount, logout and tenant or account switch. Flag boolean latches gated solely on animation completion events, toggle handlers that misread closing state, and startup or restore checks that reject empty permissions before validating credentials and expiry.
6. **Completeness and lossy round-trips.** Search the whole tree when the diff adds or changes a variant, status, capability or mapping entry so no registry, serializer, switch or exhaustiveness test misses it, and verify untouched read or projection mappers do not turn newly persisted variants into destructive default sentinels on save.
7. **Reuse and single source of truth.** Search the whole tree by name, domain terms and signature shape before accepting newly added helpers, constants, components or mappers.
8. **Cross-repo contracts.** Check sibling repositories in the workspace when behavior depends on shared schemas, infrastructure configuration, role definitions or client consumers. Mark claims you cannot verify locally as `needs human check` with the repository named.
9. **Test strength.** Verify tests exercise real production wiring and exact expected sets rather than permissive subsets, tautological mock assertions or weakened expectations.
10. **Tech-debt restraint.** Never penalize a cohesive refactor, a root-cause cleanup in a touched file or a vertical slice across layers merely because a narrower symptom patch would touch fewer lines. Never demand splitting a coherent change into micro pull requests when splitting leaves half-migrated state or obscures how the pieces fit together.

## 2. Filter

Split the findings into three groups:

- **Correctness.** The finding demonstrates wrong behavior for a concrete input, sequence or state. User-visible flashes, stale state across navigation or account switches, authorization leaks, wrong error codes and duplicate-delivery corruption all belong here.
- **Rule breaks.** The finding violates a written rule in the repository's instruction files, an installed skill, a service book or an `ostler` decision record. Dead code, unreachable branches, deprecated calls and comments or docs that contradict the code belong here. Quote the rule or contradicting line.
- **Noise and debt traps.** Style preferences, micro-slicing complaints against cohesive cleanups, speculative abstractions, and suggestions that replace a root-cause fix with a symptom branch or workaround belong here.

Drop the third group. Count dropped items for your report and never post them. Rule breaks skip step 4 and go straight to step 5.

## 3. Isolate the work

Create a worktree of the pull request branch under `$HOME/Documents/worktrees`. Never edit the user's working tree. Run every check and test inside the worktree. Load the repository's test skill for the touched paths.

## 4. Prove each correctness finding with a test

Run these steps for each correctness finding:

1. Write the smallest test that fails because of the defect while following the repository's test conventions.
2. Run the test and record the command and failure output.
3. Discard the finding as `not reproduced` when the test reaches the code path and passes. Fix your test setup first when a reset or mock prevented the test from reaching the defect.
4. Record the finding as `unproven` when the test requires external infrastructure unavailable on this machine. Keep `unproven` findings for step 5 with the exact test and reasoning, without claiming a failure output.
5. Keep the finding when the test fails. Leave production code unedited.

Place each test in the test file beside the code under test and leave the worktree uncommitted.

## 5. Post the comments

Post one review on the pull request with one inline comment per reproduced finding, `unproven` infrastructure finding and verified rule break. Anchor each comment on `file:line`.

Use this shape for each reproduced finding:

````
<one sentence stating who hits the defect and what breaks>

<one sentence naming the input or sequence that triggers it and the wrong result>

<details><summary>Failing test</summary>

```<lang>
<the full test function>
```

Run: `<command>`
Fails with: `<first failing line of the output>`

</details>
````

Replace the details block with the quoted rule and its source path for rule breaks, or with the proposed test and why local execution is unavailable for `unproven` findings. Show that no caller supplies the input when reporting a dead branch.

Follow these posting rules:

- Embed the complete test function so the author can paste it directly.
- Call `gh api repos/{owner}/{repo}/pulls/{pr}/reviews` with `event=COMMENT`, the head SHA as `commit_id`, and a `comments` array.
- Post findings anchored outside the diff hunks with `gh pr comment` and name `file:line` in the first sentence.
- Obey the user's prose rules: one claim per sentence, active voice, no em or en dashes, no semicolons, no parenthetical asides and no closing restatement.
- Verify any settled-finding table in the pull request description against the code and tests before trusting it. Post the finding when the table cites no evidence or your test fails.

Post nothing when zero findings survive filtering and verification.

## 6. Report

Print one table with one row per kept or tested candidate: finding, outcome, and test name or quoted rule. List `needs human check` items from the cross-repo check next, each with its repository. State the count of dropped findings in one sentence. Print the worktree path and lock it with `git worktree lock --reason` unless the user asks to remove it.
