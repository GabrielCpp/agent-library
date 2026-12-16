---
name: system-design
description: "The rule for a repo whose code is built from a system design: a folder mapped under `[design-guard]` in `.agent-checks.toml` holds only what its design states, and an agent commit check refuses a commit that leaves it."
commit_checks:
  - run: scripts/check_design.py
    budget: 10
  - run: scripts/check_pages.py
    budget: 2
  - run: scripts/check_one_system.py
    budget: 2
  - run: scripts/check_asked.py
    budget: 20
---

## The system design binds the code

Each folder under `[design-guard]` in `.agent-checks.toml` is built from one system's
design pages. They live in the folder `ostler path systems` prints, beside the repository's service books. Read the system's pages
before you change its code, and use its words for every file and public type.

A commit check holds each commit to the design. It refuses a file or a public type
named with a word the design does not hold. It refuses a new file under a folder or a
module that starts with no name the system owns: a page, a term or a contract item. It
refuses a contract item the commit stops matching. It refuses a state a page lists that
the commit leaves without a public method, and a new public method on a workflow whose
page lists no such state. It refuses a new flag or a new environment variable that no page
states. It refuses new code under no mapped folder once the table lists `unmapped`.
The check gives the same answer on every try.

A second check holds a commit of the pages themselves. It refuses a page that breaks the page format,
a link that reaches nothing, and a word no page defines. It reads the staged pages alone, and a
defect that was there before the commit passes.

Change the code to match the design. When the design itself is wrong, stop and
bring the change to the operator before you edit a page.

A commit changes one system. A commit that touches the folders of two systems is refused.
The refusal names each system and its files, so the commit can be split. A file under no
mapped folder belongs to no system here.

A commit that adds a parameter or a field under a mapped folder names who asked for it. A sentence of the system's pages asks for it, and the check finds that sentence. When no page asks, delete the addition, or add a line `Unasked: NAME, REASON` to the commit message so the operator sees it in the log.
