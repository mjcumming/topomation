# Documentation Index

**Last Reviewed**: 2026-06-22

This file is the source of truth for active documentation and lifecycle rules.
If a file is not listed as active below, treat it as reference-only.

## Active Docs

| File | Purpose | Status |
| --- | --- | --- |
| `docs/architecture.md` | Integration architecture and adapter boundaries | Active |
| `docs/contracts.md` | Canonical behavior contracts and invariants | Active |
| `docs/automation-ui-guide.md` | Automation workspace and inspector UX baseline (tabs, save model, sync scope, messaging) | Active |
| `docs/working-agreement.md` | Active repo operating contract (dev mode, ambiguity stop rule, validation honesty) | Active (Operational) |
| `docs/touched-workflow-release-gate.md` | Required release/live-validation gate tied to exact touched workflows | Active (Operational) |
| `docs/bidirectional-sync-design.md` | Sync contract + mandatory pre-change checks | Active |
| `docs/adr-log.md` | ADR index plus legacy inline decision history; open only relevant ADR entries/files | Active (Reference) |
| `docs/adr/` | Split-out full ADR bodies referenced from `docs/adr-log.md` | Active (Reference) |
| `docs/agent-quickstart.md` | Fast startup guide for contributors and AI agents | Active (Operational) |
| `docs/coding-standards.md` | Coding conventions for backend/frontend | Active |
| `docs/frontend-dev-workflow.md` | Current frontend/mock workflow | Active |
| `docs/release-validation-runbook.md` | Pre-release local/live validation workflow | Active (Operational) |
| `docs/live-release-testing-paradigm.md` | Mandatory no-mock release gate policy and live HA contract expectations | Active (Operational) |
| `docs/dependency-release-runbook.md` | Dependency pin + release validation workflow | Active (Operational) |
| `docs/setup-test-topology.md` | Test topology setup in HA + overlay testing | Active |
| `docs/live-ha-validation-checklist.md` | Manual validation procedure for live HA release candidates | Active |
| `docs/installation.md` | Installation guide (HACS and manual) | Active |
| `docs/examples.md` | User-facing household examples and starter scenarios | Active |
| `docs/occupancy-lock-workflows.md` | Automation-first lock policy workflows (`away`, `party`) | Active |
| `docs/wasp-in-box-whitepaper.md` | Occupancy design white paper (wasp-in-box inference, related occupancy patterns, UX guidance) | Active (Reference) |
| `docs/integration-guide.md` | Broad integration reference (not policy source) | Active (Reference) |
| `docs/work-tracking.md` | Current sprint execution status | Active (Operational) |
| `docs/current-work.md` | Live parallel-work and handoff context | Active (Operational) |
| `docs/ideas.md` | Lightweight parking lot for uncommitted ideas before ADR/contract/issue promotion | Active (Reference) |
| `docs/cursor-guide.md` | Agent reference and repository operating notes | Active (Reference) |
| `docs/tree-dnd-stabilization-plan.md` | Tree DnD explicit drop targets — implementation plan (C-011, ADR-HA-039) | Active (Operational) |
| `docs/ambient-light-v1-design.md` | Ambient light v1 design scope, UX, and phased implementation plan | Active (Operational) |
| `docs/lighting-ui-contract.md` | Compatibility pointer to canonical Lighting contract in `docs/automation-ui-guide.md` | Active (Reference) |

## Historical References

| File | Purpose | Status |
| --- | --- | --- |
| `docs/dusk-dawn-lighting-ui-spec.md` | Historical lighting-model exploration from the pre-HA-canonical Lighting phase | Historical (Reference) |
| `docs/history/` | Five early-2026 frontend design notes still cited from frontend code and tests. No new files go here (ADR-HA-101) | Historical (Reference) |

## Project Docs Scope (`/project`)

Use `/project` for execution artifacts only:

- `project/epics/`: feature-level planning and sequencing
- `project/issues/`: issue-level work items and acceptance criteria
- `project/roadmap.md`: strategic milestones and release direction

Do not use `/project` files as architecture or contract policy sources.

## Active Authority Chain

For behavior-changing work, use this order and stop at the first explicit rule:

1. `docs/working-agreement.md`
2. `docs/contracts.md`
3. `docs/automation-ui-guide.md`
4. `docs/architecture.md`
5. `docs/adr-log.md`

Supplemental notes:

- `docs/adr-log.md` is an index and historical rationale record. Do not read
  the whole file by default; find the relevant ADR entry, then open only the
  linked ADR file or inline section needed for the touched behavior.
- `docs/bidirectional-sync-design.md` is sync-specific only and does not
  override the chain above outside sync behavior.
- Operational docs, issue checklists, and release notes do not override the
  active authority chain.
- tests + implementation verify the chain; they do not replace it.

## Delivery Status Vocabulary

Use these terms consistently in active status docs:

- `Target`: agreed contract/design baseline; not yet fully implemented.
- `Implemented`: landed in repo with code/docs/tests updated.
- `Released`: shipped in an installable artifact/runtime bundle.
- `Live-validated`: rerun against a live Home Assistant instance and recorded in
  the required checklist/release gate.

Execution tracking is separate:

- `Pending`
- `In progress`
- `Blocked`
- `Done`

Do not use `Complete` / `Completed` as a standalone behavior claim in active
docs when live HA validation is still pending.

## Governance Rules

| Doc Type | Canonical Location | Owner | Update Trigger | Archive Rule |
| --- | --- | --- | --- | --- |
| Architecture / contracts | `docs/*.md` | Maintainers | Behavior, API, contract, or design changes | Never auto-archive; record decision changes in an ADR |
| Sprint execution status | `docs/work-tracking.md` | Current sprint owner | At sprint start/end and meaningful status changes | Keep current + previous sprint summary; delete older sections |
| Strategic roadmap | `project/roadmap.md` | Project owner | Milestone or release-direction changes | Keep strategic only; no detailed task logs |
| Task planning and results | `project/issues/*.md` | Assignee | As issue progress changes | Close in-place; delete obsolete legacy items |
| Time-boxed plans / retros | Not kept in the repo | Author | At completion of transient effort | Delete when done; git history keeps them (ADR-HA-101) |

## Maintenance Rules

1. Any policy or contract change must update active docs in the same PR.
2. Delete transient plans, checklists and completion summaries when the work is done. Git history keeps them; do not archive them in the repo (ADR-HA-101).
3. Keep one source per concern: architecture in `docs`, strategy in `project/roadmap.md`, execution in `docs/work-tracking.md`, tasks in `project/issues/`.
4. Run `scripts/check-docs-consistency.sh` before merge for sync/contract changes.
5. If a recurring environment/workflow prerequisite is discovered during a fix, automate it where possible and document it in active docs in the same change.
6. Active behavior-status docs must distinguish execution state from delivery state when work is not yet live-validated.
7. Do not implement ambiguous UX or workflow behavior without first updating the
   active authority chain or getting explicit user direction.
8. Do not claim `Released` or `Live-validated` without the exact touched-workflow
   evidence required by `docs/touched-workflow-release-gate.md`.
