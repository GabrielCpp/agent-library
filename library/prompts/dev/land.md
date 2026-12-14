---
description: Land the work on the main branch, then remove every worktree and branch this session created, on the remote too
---

Land the work on the main branch and dispose of all your worktrees and branches. Land each branch with a `git merge --ff-only` to avoid creating merge commits. rebase the branch on the main branch if it is not up to date.

Once the main branch holds the work, delete each branch you pushed from the remote too, with `git push origin --delete BRANCH`. Delete only the branches this session created.
