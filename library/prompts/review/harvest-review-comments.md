---
description: "Harvest durable review lessons from recent pull requests into ostler project notes, generic review checks and paddock cases."
---

Harvest review comments from authored pull requests and turn durable lessons into project memory or generic review checks without leaking project assumptions into shared prompts.

The request gives a lookback window in days, or an explicit list of pull requests. With no window it is `30` days. Below they are called the window and the named pull requests.

## 1. Collect review comments and their outcomes

Find authored pull requests in the window with `gh search prs --author @me --created >=<date>` when the request gives a day count, or inspect the named pull requests directly. Fetch inline review comments, top-level reviews and issue comments through `gh api`, keeping `path`, `line`, `original_commit_id`, `commit_id`, author and body.

Pair each comment with what happened after it:

- Check whether a later commit on the pull request changed the targeted code, or whether the author declined the comment with evidence.
- Discard bot boilerplate, pure formatting nits and conversational acknowledgements.
- Separate verified defects from declined or misguided comments. Never turn a wrong or debt-increasing reviewer suggestion into a rule to follow.

## 2. Route each durable lesson to its rightful owner

Classify every verified defect or declined false-positive trap into one of four destinations:

1. **Project invariant or cross-repo contract.** Put rules about a specific product, service, role model, schema or repository boundary into the workspace's `ostler` artifacts directory under `products/<product>/`, `services/<product>/<service>/decisions/` or `teams/<team>/`. Start each page with `date: YYYY-MM-DD` and `status: accepted`, followed by a blank line and a one-line statement, so `ostler book pages --check` passes and `ostler search` surfaces the page during future reviews.
2. **Repo-local stack skill.** Put syntax, framework or library conventions that hold across one repository or stack into that repository's or stack's own skill.
3. **Generic `change-review` method skill.** Propose an edit to `change-review` only when the missed defect represents a language-neutral structural class that holds in any repository. State the rule with zero project, tool or stack names.
4. **Benchmark regression case.** Select high-signal pre-review commit pairs from `merge_base` to `original_commit_id` for the `review-recall` paddock benchmark. Add verified defects to `must_find` and add declined comments or cohesive refactors that reviewers wrongly challenged to `must_not_flag`.

## 3. Apply and verify

Present the proposed routing table first when any classification is ambiguous, or write the `ostler` pages directly when the workspace path is configured. Run `ostler book pages --check` and `ostler search` on each new page's domain terms to confirm indexing. Run `check_private_names.py` and `farrier` checks before committing any shared library change.
