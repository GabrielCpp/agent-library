---
name: private-names
description: "The rule for a public repo that sits beside private client work: no private project name enters a tracked file, a path or a commit message. The names live outside the repo, in `$STABLEMATE_PRIVATE_NAMES` or `$GIT_DIR/private-names`, and `farrier checks all` refuses work whose files or commit messages carry one."
commit_checks:
  - run: scripts/check_private_names.py
---

## Private project names stay out

This repo is public. A private project name never enters a tracked file, a path or
a commit message. Write a neutral placeholder instead: acme, globex, api-service,
web-app, mobile-app, example.com. The list lives in `$STABLEMATE_PRIVATE_NAMES` or
`$GIT_DIR/private-names`. Never print it or copy it into a tracked file.

`farrier checks all` refuses each new line and each new commit message that carries a name.
Run it before you push, because a pushed name is public. A name already in
history needs `git filter-repo --replace-text`, not a removal commit.
