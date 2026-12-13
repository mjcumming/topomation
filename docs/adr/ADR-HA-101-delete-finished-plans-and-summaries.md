# ADR-HA-101: Delete Finished Plans and Summaries Instead of Archiving Them

**Date**: 2026-12-03  
**Status**: APPROVED

## Context

ADR-HA-016 made `docs/history/` the home for time-boxed implementation notes,
and `project/README.md` and `docs/index.md` told contributors to archive
finished plans in `docs/history/` or `project/history/` rather than delete
them. Agent rules (`.cursorrules`, `.github/copilot-instructions.md`) asked for
a dated `YYYY.MM.DD-*.md` file after each task.

By 2026-12-03 the archive held 43 files. Nothing in the repository linked to
25 of the 30 `docs/history/` files: completion summaries, phase reports, next
steps and plans from December 2025 to February 2026. `project/history/` held
legacy framework docs and closed epics and issues, referenced only by a docs
structure check that required its README. No file in either folder had been
added since 2026-02-25. Every one of these files duplicated information that
`CHANGELOG.md`, the ADRs, `docs/work-tracking.md` or git history already held.

Five `docs/history/` files are still cited from frontend source and tests:
`2026.02.24-ui-design.md`, `2026.02.24-frontend-patterns.md`,
`2026.02.24-mock-component-strategy.md`,
`2026.02.24-lessons-learned-2025-12-28.md` and
`2026.02.24-drag-drop-design-pattern.md`.

## Decision

1. Delete completion summaries, finished plans, retros and status snapshots
   when the work is done. Git history keeps them. Do not archive them in the
   repository.
2. Remove `project/history/` and the 25 unreferenced `docs/history/` files.
3. Keep the five cited `docs/history/` files as historical reference until the
   code that cites them is changed. Add no new files to `docs/history/`.
4. This partially supersedes ADR-HA-016: its item 3 (`docs/history/*` as a
   canonical status source) no longer holds. Its items 1 and 2 stand.

## Rationale

1. Archived summaries describe states the code has since left. Agents and
   people searching the docs find them and treat them as current.
2. The information they hold already has an owner: the changelog for releases,
   ADRs for decisions, `docs/work-tracking.md` for current status.
3. Git history keeps every deleted file, with its date, so nothing is lost.

## Consequences

- `docs/` and `project/` hold only active material and the five cited notes.
- `scripts/check-docs-structure.sh` no longer requires
  `project/history/README.md` and fails if `project/history/` comes back.
- Agent rules no longer ask for dated history files.
- Recovering a deleted note takes `git log --diff-filter=D -- docs/history/`
  and `git show <commit>^:<path>`.

## Alternatives Considered

- Keep the archive as it was. Rejected because it grows with every task and
  only duplicates other sources.
- Delete all of `docs/history/`, including the five cited files. Rejected for
  now because frontend comments and test names point at them; changing those is
  a code change of its own.
- Move the five cited files back into `docs/` under undated names. Rejected
  for now for the same reason: about 20 references, including the built
  `topomation-panel.js` bundle, would change with them.
