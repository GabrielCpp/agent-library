---
description: "Author a milestone end-to-end: grill requirements, lock Gate 1, author canonical manuals/mockups/features/systems through ostler with self-grill, approve Gate 2, and hand off to Author/Coder"
---

# Author a milestone

The request describes a product goal, feature release, or amendment to turn into an approved milestone in `ai-artifacts`.

Read {{ skill_link("milestone-writing") }}, {{ skill_link("contract-writing") }}, {{ skill_link("grill") }}, {{ skill_link("self-grill") }}, {{ skill_link("ostler") }}, and {{ skill_link("commit") }} as each stage calls for them. Keep human oversight at **L0 (Decision Board)**: push only short Gate Cards and let the owner pull L1–L3 detail on demand.

**Bookkeeping rule (`forbidden-shapes` enforced):** Never hand-write managed Markdown files in `ai-artifacts`. Create and edit manuals, feature pages, system pages, milestone grills/decisions, and stories through `ostler` commands (passing the full Markdown body on `stdin` and small metadata via flags). **Only HTML mockups under `products/<product>/mockups/<slug>/` are free-form editable** after `ostler mockup init`. Every material created or modified for the milestone MUST be registered in `milestone.md` (`materials:`) so Author's stories claim 100% of it.

## 0. Ground in shipped reality (`S_0`) and check baseline

From the code checkout, ground yourself in what ships today before asking the owner a single question:

```bash
ostler book pages
ostler list --type milestone --json
ostler search '<3-6 words naming the domain>'
```

- Check repo-to-product binding; if `services/<repo>/product.yml` is missing, run `ostler milestone bind-product`.
- Note which service books cover this repo (`services.<repo>.*`). If the baseline book is known broken or unverified, flag running `OSTLER_BOOK_FAIL_ON_SKIP=1 ostler book run <module>` before implementation starts so broken sign-in or navigation never poisons the milestone.
- If the request is amending an already-authored or running milestone, jump straight to **Mid-flight amendment** at the end.

Done when you know current `S_0` pages, books, and active milestones without reciting them back to the owner.

## 1. Stage 1 — Grill requirements and lock Gate 1 (interactive)

Run {{ skill_link("grill") }} interactively with the owner in frontier rounds:

- Look up every fact from books, pages, and code yourself; ask the owner **only** unblocked product decisions, numbered with a concrete recommendation per question.
- Probe all dimensions up front: user journeys from cold start, non-goals, any reversal of shipped `S_0` behaviour, UI surfaces, non-UI backend/AI/ML/algorithmic systems (models, ranking, budgets, privacy/erasure), and **which features require experimentation** (what is empirically uncertain, whether knobs stay operator-configured vs user-selectable, and concrete promotion criteria).
- Do **not** scaffold milestone or product files yet.

Once the frontier is empty, run a fresh **Value & Lever Critic** (`vet-proposal` / `find-levers`), draft the outcomes, and present the **ephemeral Gate 1 Card (≤15 lines)** from {{ skill_link("milestone-writing") }} (`Problem`, `Outcomes R1..Rn`, `Release Boundary` including the Walking-Skeleton Story 1 journey, `Non-Goals`, `Escalated Tradeoffs`).

**Stop and wait for explicit owner approval of Gate 1.** Iterate at L0 until the owner locks `R1..Rn` and Non-Goals.

## 2. Scaffold the milestone and product folders

After Gate 1 approval, mint the milestone folder and write `milestone.md` (`status: proposed`, leaving `## Epics` empty):

```bash
ostler create milestone <slug> --title "<what changes, for whom>" --json
ostler path milestone <slug>
```

Keep **only** `milestone.md`, `grills/`, and `decisions/` inside the milestone folder. Record all manuals (`products/<product>/manuals/<slug>/manual.md`), mockups (`products/<product>/mockups/<slug>/mockup.html`), product feature pages (`products/<product>/features/<slug-path>/page.md`, supporting nested product sub-pages), and system designs directly in their canonical product and system folders via `ostler`. When a story or epic evolves an existing manual, product page, or mockup, place the new version next to `manual.md` / `page.md` / `mockup.html` inside its folder and declare `expires_when_done: <story-or-epic-id>` and `replaced_by: <sibling-file>` in frontmatter (or `<!-- ostler: expires_when_done=... replaced_by=... -->` in HTML) so `ostler gc` switches the current file and removes the old version automatically once done.

## 3. Stages 2–4 — Author canonical pillars through `ostler` and run `self-grill` (autonomous)

Work autonomously across the four canonical pillars, passing full Markdown bodies on `stdin` to `ostler` and following {{ skill_link("contract-writing") }} limits on every page:

1. **Stage 2 — Manual-first journeys and rules:**
   - Author QA-playable manuals with `ostler manual create <slug> --services <book> --milestone <m>` (body on `stdin`), writing `products/<product>/manuals/<slug>/manual.md` (or `--version <next>` beside it with `--expires-when-done` / `--replaced-by` on the active manual). Every cross-reference to another journey (`U0`, `U4`, etc.) MUST be a clickable Markdown link with a descriptive caption (for example `[U0. Sign in from a cold app](../entry-and-session/manual.md#u0-sign-in-from-a-cold-app)`), never a bare code or uncaptioned `[U0](...)`.
   - Author product rules with `ostler feature create <slug-path> --title "<title>" --milestone <m>` (body on `stdin`), writing `products/<product>/features/<slug-path>/page.md` (supports nested sub-pages and `--version <next>` siblings), strictly cited by manual routes (prune uncited rules).
   - Declare any deleted use case, rule, or contract item explicitly with `[REMOVE]` (or omit `replaced_by` on an expiring file so `ostler gc` removes it when done).
2. **Stage 3 — Visual surface (skip for non-UI):**
   - Run `ostler mockup init <slug> --milestone <m>` for each screen, then edit `products/<product>/mockups/<slug>/mockup.html` free-form, tagging every deliverable control/region with `data-delivers="<unit>"` (or `data-delivers-layout` for whole-screen redesigns).
3. **Stage 4 — System design, multi-page domain specs, and public contracts:**
   - For complex domain/algorithmic/ML features, author domain-named multi-page product design trees with `ostler feature create` (e.g. `matching/ml-matching-system-design` → `.../page.md` with nested `matching/ml-matching-system-design/<sub-topic>` → `.../page.md`, never `how-*.md`) that let any fresh reviewer state all four: **Business Goal**, **Concrete Tangible Outcome**, **Dimensions of the Problem**, and **Mechanism**.
   - For any feature requiring experimentation, enforce the **4-piece Experimentation Pattern**: declarative `Recipe`/`Manifest` behind a `*Provider` port (zero hardcoded weights/thresholds/models), pluggable Strategy/Engine port, offline benchmark `eval` harness, and `off | shadow | active` audit telemetry with explicit promotion criteria.
   - Author `services/<repo>/systems/<system>.md` and concept pages via `ostler system create <rel-path> --milestone <m>` (body on `stdin`) with {{ skill_link("decompose") }}: every concept page declares **`## Shape`** and **`## Contract`** (public interfaces) and links its mockup (`mockups/<slug>/mockup.html`) for UI features, and the root `<system>.md` links every manual journey (`## Use Cases`), mockup, and product design page so a reader navigates the entire system from the root in Markdown preview.
   - Record settled grills and decisions via `ostler milestone grill <m> <topic>` and `ostler milestone decision <m> <topic>` (body on `stdin`).

Run {{ skill_link("self-grill") }} with fresh-context read-only challengers:
- **Cold-Start Walkthrough Critic** (`U0` Auth → Nav → Empty → API/DB → Reload → Handoff)
- **Feature-Only Griller** (zero-code `product-grill`) + **3× Small-Model Manual Travelers**
- **6-Lens + Production Readiness Critic** (`Carried / Designed / Inherited / Accepted`)
- **PM Mockup Critic + Fresh Screen-Trace Reader** (`untraced: 0`, UI milestones)
- **Technical & Algorithmic Architecture Critic** (when system/algorithmic pages are present)

**Interrupt the owner only on `Owner` verdicts:** an `S_0` reversal, an unranked product conflict, or a challenger hitting the 3-round `step-back` circuit breaker. Never patch around a missing rule in Stage 3 or 4 — escalate a 3-line upward amendment to Stage 1 or 2.

## 4. Stage 5 — Join check and Gate 2 Approval Card

Validate the finished milestone before returning to the owner:

- Run `ostler doctor`, `ostler milestone check-docs <slug>` (crawls Markdown and HTML links from `milestone.md` and verifies every registered material is reachable and every feature has >=1 manual, >=1 product page, `## Shape`, and a public interface `## Contract`), `design_tree.py check`, and `check_page.py` from {{ skill_link("contract-writing") }} on `milestone.md` and every registered Markdown page.
- Run a fresh **Cold Reader** (reads `milestone.md` alone) and **Join Griller** (cross-flow handoffs, shared records, system-to-feature seams).
- Present the **ephemeral Gate 2 Approval Card (≤20 lines + rendered mockup screenshots)** from {{ skill_link("milestone-writing") }}. Never commit the Gate Card as a file.

**Stop and wait for explicit owner approval.** Let the owner pull L1 (`## Registered Material`) or L2 (a specific page) on demand and revise until they approve.

On explicit approval:
1. Set `status: approved` in `milestone.md` (silence is never approval).
2. Following {{ skill_link("commit") }}, stage the milestone and registered material files by explicit path and commit them on the artifacts trunk (or code trunk when `book.home: repo`).

Done when `ostler doctor` and `ostler milestone check-docs <slug>` exit 0 on the approved milestone and `git status --porcelain` is clean on that trunk.

## 5. Hand off to Author and Coder (when asked)

Remember the **Individual Story Shippability Principle**: every vertically sliced story is presumed to be shipped individually to production (including staged **Expand -> Migrate -> Contract** stories and evolving manuals, each keeping its own valid public interface, manual state, and green service book).

Before launching `workhorse-coder`, verify `[design-guard]` and `file-length` policies are enabled in the code repository's `.agent-checks.toml` so stories cannot bypass domain abstractions or grow god-classes. Then give the owner (or run if asked) the exact next commands:

```bash
ostler milestone check-docs <NNNN-slug>
workhorse-author run --milestone <NNNN-slug> --cli <cli>
ostler milestone check-split <NNNN-slug>
workhorse-coder run --mode milestone --milestone <NNNN-slug> --cli <cli>
```

## Mid-flight amendment (modifying an already-authored or running milestone)

Never hand-edit scattered stories. Instead:
1. Grill the requested change at L0, update only the affected canonical manuals, mockups, feature pages, or system pages through `ostler` (registering any new material in `milestone.md`), and re-run the relevant `self-grill` critics + `ostler doctor` + `ostler milestone check-docs <NNNN-slug>`.
2. Classify impacted `DONE` and `PENDING` stories:
   ```bash
   ostler milestone impact <NNNN-slug>
   ```
3. Commit the updates and re-slice affected stories so `ostler milestone check-split <NNNN-slug>` claims 100% of registered material:
   ```bash
   workhorse-author run --milestone <NNNN-slug> --amend --cli <cli>
   ```
