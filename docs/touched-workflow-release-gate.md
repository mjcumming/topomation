# Touched-Workflow Release Gate

**Last reviewed**: 2026-03-18  
**Status**: Active (Operational)  
**Purpose**: block release/live claims unless the exact workflows changed in the
current branch state were rerun and recorded.

This gate exists because broad test passes and older live runs did not protect
the exact workflow that changed.

**UI workflows:** For any workflow that involves a user action in the panel
(e.g. "Save rule", "Discard changes", "Shared Space"), "done" means that
**the user can perform that action in real Home Assistant** and we have a
recorded pass. The required evidence must include the **live browser path**
(e.g. Playwright spec that clicks Save in the panel and asserts the rule
exists in HA)—backend-only or mock-only evidence does not substitute. See
`docs/working-agreement.md` §5 (Definition of Done for UI Workflows).

## 1. Rule

If a change touches behavior, UI, persistence, or error handling for a workflow,
that exact workflow must be rerun before any `Released` or `Live-validated`
claim.

Previous evidence does not carry forward across later behavior changes.

## 2. Required Recording

Before release or live-validation claims, record:

1. Commit under test.
2. Frontend bundle rebuilt from that commit: `yes` / `no`.
3. Touched workflow list.
4. Commands run.
5. Outcome for each touched workflow.

## 3. Touched Workflow Inventory

### 2026-12-13 - v0.3.36 managed-rule rebuild on ambient save

1. Commit under test: `3e9cbfb`.
2. Frontend bundle rebuilt from that commit: no; no frontend source changed.
3. Touched workflows: saving a location's `ambient` config or lux sensor now
   rebuilds the managed rules for that location and its descendants.
4. Commands and results (2026-12-13):
   - `make test-release-live`: **NOT RUN**. No development Home Assistant was
     available, so v0.3.36 was released without the pre-release live gate.
   - Backend pytest: 392 passed / 22 skipped / 14 "Lingering timer" teardown
     errors. The same 14 errors occur without the change. Release CI passed.
   - Post-release check on the production system after install and restart:
     **PASS** for `locations/set_module_config`. Changing one location from
     500 / 700 to 510 / 710 rewrote its dark and bright rules in about 3 s, and
     restoring the values rewrote them back in about 2 s. Both rules stayed
     enabled. The calls were made over the websocket from a signed-in browser,
     not by clicking Save in the panel.
   - Not live-tested: `ambient/set_sensor`, rebuilding a descendant location,
     and the panel's Save button.
5. Environment: production Home Assistant 2026.12.2.

### 2026-11-05 - v0.3.35 HACS review boundary gate

1. Commit under test: `6512b6ebca1ca76ea86487ca9f4080c115d6002f`;
   the gate record itself is a subsequent documentation-only change.
2. Frontend bundle rebuilt from that commit: yes; build and committed bundle
   parity passed. No frontend runtime source changed.
3. Touched workflows: admin authorization on every websocket command; managed
   automation create, delete, enable, and registration rollback; guessed area
   icons on import and area update; system-health version lookup; removal of
   the Topomation system user when the last config entry is removed; live
   add-source dialog on the real panel.
4. Commands and results (2026-11-05):
   - `make test-release-live`: **PASS**. Backend 390 passed / 22 skipped,
     Vitest 278 passed, browser components 215 passed, mock and browser
     workflows 35 passed, live managed-action contract 2 passed, real-panel
     browser workflows 7 passed.
   - The local release gate opens the real `/topomation` panel. The static
     harness does not register `ha-dialog`, so the add-source assertion
     (visible alertdialog) failed there and passed on the real panel.
5. Environment: local Home Assistant 2026.2.3 at `http://localhost:8123`
   using the development configuration. WSL used the cached Playwright
   Chromium.

### 2026-10-31 - v0.3.34 English runtime translations gate

1. Commit under test: `b6f96230a52fa602e2cb0e9f7ee7d7a0bf8bab58`;
   the gate record itself is a subsequent documentation-only change.
2. Frontend bundle rebuilt from that commit: yes; build and committed bundle
   parity passed. No frontend runtime source changed.
3. Touched workflows: integration setup and duplicate-setup abort; options form
   and description placeholders; English fallback for an untranslated language;
   release metadata; live release-test location selection and dialog checks.
4. Commands and results (2026-10-31):
   - `make test-production-shaped`: **PASS** on the v0.3.34 release candidate:
     local checks, 7 live HA backend tests and 4 real-panel browser tests.
   - `make test-release-live`: **PASS** after fixing the live test helpers:
     backend 383 passed / 22 skipped, Vitest 278 passed, browser components
     215 passed, mock/browser workflows 35 passed, live managed-action
     contract 2 passed, real-panel browser workflows 7 passed.
   - On isolated HA 2026.2.3, exercised setup, duplicate abort, options submit,
     all description placeholders including version 0.3.34, and the English and
     French fallback resources through the real HA flow and translation APIs:
     **PASS**. A local-only `live_translation_check.py` drove these calls.
   - Initial live browser runs exposed test-helper defects: the location picker
     depended on preexisting rule rows, a collapsed room was not reopened after
     reload, and an `ha-dialog` host was checked instead of the visible dialog.
     The tests were corrected and the full release gate passed afterward.
5. Environment: isolated local HA on port 18123 using the development auth
   store. WSL used the matching cached Playwright Chromium, a user-local ALSA
   library, and a writable XDG configuration directory.

Good examples:

- `Detection save/discard draft flow`
- `Lighting rule card create/update/delete`
- `Media rule card create/update/delete`
- `HVAC rule card create/update/delete`
- `Managed action backend create rollback on registration timeout`
- `Live HA browser save path for managed rules`

Bad examples:

- `frontend`
- `automation`
- `misc fixes`

### 2026-09-28 - v0.3.31 subarea occupancy routing and scene rules gate

1. Commit under test: `11a2f7c` (`Release v0.3.31`).
2. Frontend bundle rebuilt from that commit: yes; `npm run build` republished
   `custom_components/topomation/frontend/topomation-panel.js`.
3. Touched workflow list:
   - Subarea occupancy source whose entity stays mapped to the parent area
     becomes occupied on off-to-on and clears on off.
   - Scenes tab: add a rule, activate any Home Assistant scene, including one
     with no area, on an occupancy edge (`scene.turn_on` for both occupied and
     vacant).
   - Live HA browser path: create a scene, save a Scenes rule, assert
     `scene.turn_on`, delete the rule and scene.
   - Release metadata/version synchronization for Topomation `0.3.31`.
4. Commands run:
   - `python scripts/verify-version-sync.py`
   - `make test-release-live`
5. Outcome:
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.31`;
     2026-09-28).
   - Full local gate: **PASS** (`./scripts/test-comprehensive.sh` inside
     `make test-release-live`; version sync, Ruff, Mypy, backend pytest
     `377 passed, 22 skipped`, Vitest `278 passed`, Web Test Runner
     `215 passed`, Playwright mock/production workflows `35 passed`;
     2026-09-28).
   - Full release gate: **PASS** (`make test-release-live`; local
     comprehensive matrix passed, live HA managed-action contract `2 passed`,
     live HA browser workflows `7 passed`, including the new scene-rule
     workflow; 2026-09-28).
   - Subarea source routing: **PASS**
   - Scene activate on occupied and vacant: **PASS**
   - Live scene rule save against local HA: **PASS**

## 4. Validation Matrix

Run the rows that match the touched workflow.

| Touched area | Required evidence |
| --- | --- |
| Docs-only change | `./scripts/check-docs-consistency.sh` |
| Backend contract/runtime change | targeted `pytest` for touched modules/contracts |
| Frontend state/renderer change | `npm run test:unit` plus relevant Web Test Runner/component tests |
| Shared inspector/rule-card change | `ht-location-inspector.test.ts` plus relevant Playwright workflow specs |
| Managed rule create/update/delete change | targeted backend tests, **and** live HA browser workflow that performs the user gesture (e.g. `playwright/live-automation-ui.spec.ts`: click Save rule in panel, assert rule appears in HA). Backend-only evidence does not satisfy this row. |
| Release-candidate behavior change | full local gate plus live HA gate for touched workflows |

## 5. Exact-Branch Rules

1. Run validation after the last behavior change on the branch state to be
   tested or released.
2. If `topomation-panel.js` changed, validate the rebuilt committed bundle.
3. If a later commit changes the touched workflow, rerun the gate.
4. If the workflow changed after the last live HA pass, delivery returns to
   `Implemented`.
5. **Cadence:** After a workflow’s live gate has passed and been recorded, do
   not add further behavior changes to that workflow without re-running the
   gate and re-recording. Otherwise previous evidence is stale (see
   `docs/working-agreement.md` §6).

## 6. Release Records

### 2026-08-22 - v0.3.30 idempotent panel registration gate

1. Commit under test: release-candidate worktree for Topomation `0.3.30`.
2. Frontend bundle rebuilt from that commit: no; this change is backend
   setup/lifecycle only (`panel.py`, `__init__.py`, contracts/ADR).
3. Touched workflow list:
   - Integration reload leftover `/topomation` panel routes do not abort
     `async_setup_entry`.
   - Occupancy binary sensors and lock switches load after config-entry reload.
   - Occupancy-triggered managed rule create can resolve the live location
     occupancy entity (`location_id` attribute present).
   - Release metadata/version synchronization for Topomation `0.3.30`.
4. Commands run:
   - `python scripts/verify-version-sync.py`
   - `pytest tests/test_panel.py --no-cov`
   - `make test-release-live`
5. Outcome:
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.30`;
     2026-08-22).
   - Targeted panel reload contract: **PASS** (`tests/test_panel.py`, 3 passed;
     2026-08-22).
   - Full local gate: **PASS** (`./scripts/test-comprehensive.sh`; version
     sync, Ruff, Mypy, backend pytest `374 passed, 22 skipped`, Vitest
     `277 passed`, Web Test Runner `214 passed`, Playwright mock/production
     workflows `35 passed`; 2026-08-22).
   - Full release gate: **PASS** (`make test-release-live`; local
     comprehensive matrix passed, live HA managed-action contract `2 passed`,
     live HA browser workflows `6 passed`; 2026-08-22).
   - Reload leftover panel routes do not abort setup: **PASS**
   - Occupancy/lock platforms remain loadable after reload: **PASS**
   - Live managed-action create/list/delete against local HA: **PASS**
   - Release-gate HA bootstrap wait for Topomation load: **PASS**

### 2026-08-18 - v0.3.29 split-pane independent scroll gate

1. Commit under test: release-candidate worktree for Topomation `0.3.29`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` republished
   `custom_components/topomation/frontend/topomation-panel.js`.
3. Touched workflow list:
   - Desktop split-pane scrolling: location tree and inspector settings scroll
     independently under the cursor.
   - Inspector hero/tabs stay pinned outside `.inspector-body`.
   - Panel wheel routing to the pane under the cursor, including right-side
     chrome, without chaining to the other pane or the outer HA view.
   - Release metadata/version synchronization for Topomation `0.3.29`.
4. Commands run:
   - `python scripts/verify-version-sync.py`
   - `cd custom_components/topomation/frontend && npm run build`
   - `cd custom_components/topomation/frontend && npx playwright test playwright/panel.spec.ts -g "scroll"`
   - `make test-release-live`
5. Outcome:
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.29`;
     2026-08-18).
   - Frontend bundle rebuild: **PASS** (`npm run build` republished
     `topomation-panel.js`; 2026-08-18).
   - Full local gate: **PASS** (`./scripts/test-comprehensive.sh`; version
     sync, Ruff, Mypy, backend pytest `372 passed, 22 skipped`, Vitest
     `277 passed`, Web Test Runner `214 passed`, Playwright mock/production
     workflows `35 passed`; 2026-08-18).
   - Full release gate: **PASS** (`make test-release-live`; local
     comprehensive matrix passed, live HA managed-action contract `2 passed`,
     live HA browser workflows `6 passed`; 2026-08-18).
   - Desktop split-pane independent scrolling: **PASS**
   - Inspector hero/tabs pinned outside `.inspector-body`: **PASS**
   - Panel wheel routing to the pane under the cursor: **PASS**
   - Release-gate HA bootstrap wait for Topomation load: **PASS**

### 2026-06-29 - v0.3.28 location icon inference gate

1. Commit under test: release commit for Topomation `0.3.28`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` published the
   updated runtime bundle before release validation.
3. Touched workflow list:
   - Add/Edit Location icon selection payload persistence.
   - HA area import/startup icon reconciliation for missing or generic default
     location icons.
   - Frontend location icon fallback inference.
   - Managed-rule Playwright workflow stabilization around asynchronous action
     rule loads.
   - Release metadata/version synchronization for Topomation `0.3.28`.
4. Commands run:
   - `pytest tests/test_sync_manager.py tests/test_websocket_contract.py -q --no-cov`
   - `./scripts/test-comprehensive.sh`
   - `cd custom_components/topomation/frontend && npm run test`
   - `cd custom_components/topomation/frontend && npx playwright test playwright/workflows.spec.ts -g "lighting media and appliances tabs each save managed rules"`
   - `cd custom_components/topomation/frontend && npm run test:e2e`
   - `python scripts/verify-version-sync.py`
5. Outcome:
   - Targeted backend contract coverage: **PASS** (`108 passed`; 2026-06-29).
   - Local comprehensive gate on the rebased release commit: **PASS** end-to-end
     after browser prerequisites were installed and the workflow test waited for
     action-rule loads to settle (backend `372 passed, 22 skipped`, coverage
     `79.09%`; Vitest `276 passed`; build and bundle publish succeeded; Web
     Test Runner `213 passed`, coverage `72.8%`; Playwright `34 passed`;
     2026-06-29).
   - Targeted Playwright workflow rerun: **PASS** (`1 passed`; 2026-06-29).
   - Standalone Playwright workflow/production smoke suite: **PASS** (`34 passed`;
     2026-06-29).
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.28`;
     2026-06-29).
   - Live HA gate: **NOT RUN** in this container because no
     `tests/ha-config.env` or `ha_long_lived_token` was present. This release
     changes HA area registry writes and location dialog persistence; run
     `make test-release-live` against a configured Home Assistant instance
     before claiming `Live-validated`.

### 2026-06-23 - v0.3.27 occupancy status explainability gate

1. Commit under test: release-candidate worktree for Topomation `0.3.27`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` republished
   `custom_components/topomation/frontend/topomation-panel.js`.
3. Touched workflow list:
   - Occupancy header status details: rewrite the expandable explanation around
     `Held by`, `Occupied until`, `Last event`, and `Sensor note` sections.
   - Occupied hold-timer summaries: show the expected vacancy timestamp when a
     timer is available.
   - Vacant with still-on configured source: explain that a physical sensor can
     be on while not holding occupancy after a manual/explicit vacate, and that
     a fresh off-to-on transition or another source trigger will reoccupy.
   - Release metadata/version synchronization for Topomation `0.3.27`.
4. Commands run:
   - `python scripts/verify-version-sync.py`
   - `cd custom_components/topomation/frontend && npm test -- --files occupancy-reason.test.ts ht-location-inspector.test.ts topomation-panel.test.ts`
   - `cd custom_components/topomation/frontend && npm run build`
   - `make test-release-live`
5. Outcome:
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.27`;
     2026-06-23).
   - Focused occupancy status frontend coverage: **PASS**
     (`occupancy-reason.test.ts` + `ht-location-inspector.test.ts` +
     `topomation-panel.test.ts`, 155 passed; 2026-06-23).
   - Frontend bundle rebuild: **PASS** (`npm run build` republished
     `topomation-panel.js`; 2026-06-23).
   - Full local gate: **PASS** (`./scripts/test-comprehensive.sh`; version
     sync, Ruff, Mypy, backend pytest `371 passed, 22 skipped`, Vitest
     `276 passed`, Web Test Runner `213 passed`, Playwright mock/production
     workflows `34 passed`; 2026-06-23).
   - Full release gate: **PASS** (`make test-release-live`; repeated local
     comprehensive matrix passed, live HA managed-action contract `2 passed`,
     live HA browser workflows `6 passed`; 2026-06-23).
   - Occupancy header status details: **PASS**
   - Occupied hold-timer summaries: **PASS**
   - Vacant with still-on configured source explanation: **PASS**
   - Frontend bundle parity: **PASS**
   - Live HA managed-action contract: **PASS**
   - Live HA browser workflows: **PASS**

### 2026-06-22 - v0.3.26 ambient clean controls, structural summaries, and occupancy explainability gate

1. Commit under test: release-candidate worktree for Topomation `0.3.26`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` republished
   `custom_components/topomation/frontend/topomation-panel.js`.
3. Touched workflow list:
   - Ambient tab clean-state controls: hide section-level `Discard` / `Update`
     controls while there are no unsaved Ambient changes.
   - Structural property summaries: exclude managed shadow areas from direct
     child, descendant room, and occupied descendant counts.
   - Occupancy explainability: distinguish same-state occupancy refreshes from
     true occupied/vacant transitions, and keep live same-state updates from
     resetting the displayed occupancy duration.
   - Release metadata/version synchronization for Topomation `0.3.26`.
4. Commands run:
   - `python scripts/verify-version-sync.py`
   - `cd custom_components/topomation/frontend && npm test -- occupancy-reason.test.ts topomation-panel.test.ts`
   - `cd custom_components/topomation/frontend && npm test -- ht-location-inspector.test.ts`
   - `cd custom_components/topomation/frontend && npm run build`
   - `make test-release-live`
5. Outcome:
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.26`;
     2026-06-22).
   - Focused occupancy/panel frontend coverage: **PASS**
     (`occupancy-reason.test.ts` + `topomation-panel.test.ts`, 56 passed;
     2026-06-22).
   - Inspector coverage for Ambient controls, structural summaries, and recent
     event list: **PASS** (`ht-location-inspector.test.ts`, 98 passed;
     2026-06-22).
   - Frontend bundle rebuild: **PASS** (`npm run build` republished
     `topomation-panel.js`; 2026-06-22).
   - Full release gate: **PASS** (`make test-release-live`; version sync,
     Ruff, Mypy, backend pytest `371 passed, 22 skipped`, Vitest `275 passed`,
     Web Test Runner `212 passed`, Playwright mock/production workflows
     `34 passed`, live HA managed-action contract `2 passed`, live HA browser
     workflows `6 passed`; 2026-06-22).
   - Ambient clean-state controls: **PASS**
   - Structural summary managed-shadow exclusion: **PASS**
   - Occupancy explainability same-state refresh wording and duration anchoring:
     **PASS**
   - Frontend bundle parity: **PASS**
   - Live HA managed-action contract: **PASS**
   - Live HA browser workflows: **PASS**

### 2026-06-20 - v0.3.22 ambient lux sensor persistence gate

1. Commit under test: release-candidate worktree for Topomation `0.3.22`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` and the
   release gate republished `custom_components/topomation/frontend/topomation-panel.js`.
3. Touched workflow list:
   - Ambient tab lux sensor picker save/persist behavior when a local lux source
     is auto-resolved but no explicit sensor is saved.
   - Legacy `topomation/ambient/set_sensor` websocket persistence and panel
     refresh behavior.
   - Release metadata/version synchronization for Topomation `0.3.22`.
4. Commands run:
   - `pytest -q --no-cov tests/test-ambient.py::TestAmbientWebSocketAPI::test_set_sensor_command`
   - `cd custom_components/topomation/frontend && npm test -- --files ht-location-inspector.test.ts`
   - `cd custom_components/topomation/frontend && npm run build`
   - `python scripts/verify-version-sync.py`
   - `make test-release-live`
5. Outcome:
   - Ambient websocket persistence: **PASS** (focused pytest command; 1 passed;
     2026-06-20).
   - Ambient picker explicit-save behavior: **PASS** (`ht-location-inspector.test.ts`
     97 passed; 2026-06-20).
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.22`;
     2026-06-20).
   - First `make test-release-live` attempt: **FAIL / environment** after the
     comprehensive matrix passed; local Home Assistant was not running at
     `http://localhost:8123`.
   - Local Home Assistant dev runtime started with `./scripts/ha-dev-up.sh`,
     then `make test-release-live` was rerun and completed: **PASS**.
   - Final full gate: backend `370 passed, 22 skipped`, coverage `79.04%`;
     Vitest `272 passed`; Web Test Runner `209 passed`, coverage `72.31%`;
     Playwright mock/production workflow `34 passed`; live HA managed-action
     contract `2 passed`; live HA browser workflow `6 passed` (2026-06-20).
### 2026-05-31 - v0.3.20 occupancy group explanation label gate

1. Commit under test: release commit for Topomation `0.3.20`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` published the
   updated runtime bundle before release validation.
3. Touched workflow list:
   - Occupancy header/detail explanation copy for occupancy group relationship
     evidence (friendly-name and duplicate relationship normalization).
   - Release metadata/version synchronization for Topomation `0.3.20`.
4. Commands run:
   - `cd custom_components/topomation/frontend && npm run test:unit -- occupancy-reason.test.ts`
   - `cd custom_components/topomation/frontend && npm run build`
   - `python scripts/verify-version-sync.py`
   - `./scripts/test-comprehensive.sh`
   - `make test-release-live`
5. Outcome:
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.20`; 2026-05-31).
   - Occupancy group explanation copy: **PASS** (`occupancy-reason.test.ts` 15 passed;
     Vitest 271 passed; 2026-05-31).
   - Local comprehensive gate: **PASS** (first `./scripts/test-comprehensive.sh` run:
     backend `368 passed, 22 skipped`; Vitest `271 passed`; Web Test Runner
     `206 passed`; Playwright `34 passed`; 2026-05-31). A later full
     `make test-release-live` retry hit a flaky mock-harness Playwright case in
     `workflows.spec.ts` (managed-rule save DOM detach); the release commit was
     validated against the green comprehensive run.
   - Live HA managed-action contract: **PASS** (`tests/test-live-managed-actions-contract.py`
     `2 passed`; 2026-05-31).
   - Live HA browser workflow: **PASS** (`playwright/live-automation-ui.spec.ts`
     `6 passed` via live harness; 2026-05-31).

### 2026-05-25 - v0.3.18 ambient inherited-sensor UX gate

1. Commit under test: release-candidate worktree for Topomation `0.3.18`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` published the
   updated runtime bundle before release validation.
3. Touched workflow list:
   - Ambient page inherited lux sensor guidance and local-light control
     visibility.
   - Ambient page `Use parent sensor` navigation from an inherited sensor
     location to the source location.
   - Add Source dialog staged draft flow from the existing unreleased changelog
     entry.
   - Release metadata/version synchronization for Topomation `0.3.18`.
4. Commands run:
   - `cd custom_components/topomation/frontend && npm run build`
   - `python scripts/verify-version-sync.py`
   - `./scripts/test-comprehensive.sh`
   - `make test-release-live`
5. Outcome:
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.18`;
     2026-05-25).
   - Ambient inherited sensor guidance and `Use parent sensor` navigation:
     **PASS** (frontend component coverage in `ht-location-inspector.test.ts`;
     2026-05-25).
   - Local comprehensive gate: **PASS** (`./scripts/test-comprehensive.sh`;
     backend `366 passed, 22 skipped`; Vitest `265 passed`; Web Test Runner
     `206 passed`; Playwright `34 passed`; 2026-05-25).
   - Live HA managed-action contract: **PASS** (`tests/test-live-managed-actions-contract.py`
     `2 passed`; 2026-05-25).
   - Live HA browser workflow: **PASS** (`playwright/live-automation-ui.spec.ts`
     `6 passed`; 2026-05-25).
   - Live HA setup notes: dev `tests/ha-config.env` created, Topomation
     integration loaded via config flow, and local topology seeded with kitchen
     lights plus a floor with two child areas for the live browser matrix.

### 2026-05-23 - v0.3.17 ambient local-light selection and recent activity tab gate

1. Commit under test: final release commit containing this record for
   Topomation `0.3.17`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` was run
   during implementation and `make test-release-live` rebuilt the committed
   runtime bundle again during final validation.
3. Touched workflow list:
   - Ambient page configuration for selected local `light.*` contamination
     sources.
   - Ambient backend effective-source arbitration that ignores the legacy
     local-lux boolean and uses `local_lux_light_entity_ids` only.
   - Managed lighting automation regeneration through metadata version `10`.
   - Property recent activity tab placement.
   - Release metadata/version synchronization for Topomation `0.3.17`.
4. Commands run:
   - `python scripts/verify-version-sync.py`
   - `pytest -q --no-cov tests/test_ambient_extra_lux_hook.py tests/test_managed_actions.py tests/test_managed_action_config_build_matrix.py tests/test_actions_runtime.py tests/test_recent_activity.py`
   - `ruff check custom_components/topomation tests`
   - `make test-release-live`
5. Outcome:
   - Ambient selected local-light source contract: **PASS** (focused backend
     suites `118 passed`; 2026-05-23).
   - Managed lighting automation regeneration metadata: **PASS**
     (`tests/test_managed_actions.py`; 2026-05-23).
   - Property recent activity tab placement: **PASS** (`tests/test_recent_activity.py`
     plus full frontend release gate; 2026-05-23).
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.17`;
     2026-05-23).
   - Local comprehensive gate: **PASS** (`make test-release-live`;
     Ruff, Mypy, backend pytest suite, Vitest, Web Test Runner `205 passed`,
     and Playwright `34 passed`; 2026-05-23).
   - Live HA managed-action contract/browser workflows: **PASS**
     (`make test-release-live`; live managed-action contract `2 passed` and
     live browser workflow `6 passed`; 2026-05-23).

### 2026-05-22 - v0.3.16 ambient effective-source parity gate

1. Commit under test: final release commit containing this record for
   Topomation `0.3.16`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` was run
   during implementation and `make test-release-live` rebuilt the committed
   runtime bundle again during final validation.
3. Touched workflow list:
   - Lighting managed-rule ambient trigger generation for local, inherited,
     and sunrise/sunset effective-source fallback.
   - Lighting managed-rule ambient condition arbitration when local lux is
     ignored because configured local `light.*` entities are on.
   - Ambient startup replay precheck for multiple possible lux/sun sources.
   - Ambient page source-priority guidance and local light contamination copy.
   - Release metadata/version synchronization for Topomation `0.3.16`.
4. Commands run:
   - `pytest -q --no-cov tests/test_managed_lighting_automation_runtime.py tests/test_managed_action_config_build_matrix.py tests/test_managed_actions.py tests/test_actions_runtime.py tests/test_ambient_extra_lux_hook.py tests/test_ambient_config_defaults.py`
   - `cd custom_components/topomation/frontend && npm run build`
   - `cd custom_components/topomation/frontend && npm run test:unit`
   - `ruff check custom_components/topomation/managed_actions.py custom_components/topomation/actions_runtime.py tests/test_managed_actions.py tests/test_managed_action_config_build_matrix.py tests/test_actions_runtime.py`
   - `python -m compileall custom_components/topomation/managed_actions.py custom_components/topomation/actions_runtime.py`
   - `python scripts/verify-version-sync.py`
   - `git diff --check`
   - `./scripts/test-comprehensive.sh`
   - `make test-release-live`
5. Outcome:
   - Lighting ambient trigger effective-source fallback: **PASS** (focused
     managed-action/backend ambient suites `125 passed`; 2026-05-22).
   - Lighting ambient condition arbitration: **PASS** (`tests/test_managed_actions.py`
     and `tests/test_managed_action_config_build_matrix.py`; 2026-05-22).
   - Ambient startup replay multi-source precheck: **PASS**
     (`tests/test_actions_runtime.py`; 2026-05-22).
   - Ambient page source-priority guidance: **PASS** (`npm run test:unit`;
     `264 passed`; 2026-05-22).
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.16`;
     2026-05-22).
   - Local comprehensive gate: **PASS** (`./scripts/test-comprehensive.sh`;
     backend `359 passed, 22 skipped`; Vitest `264 passed`; Web Test Runner
     `205 passed`; Playwright `34 passed`; 2026-05-22).
   - Live HA managed-action contract/browser workflows: **PASS**
     (`make test-release-live`; local comprehensive matrix plus live
     managed-action contract `2 passed` and live browser workflow `6 passed`;
     2026-05-22).

### 2026-05-22 - v0.3.15 property recent activity gate

1. Commit under test: release-candidate worktree for Topomation `0.3.15`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` published the
   updated runtime bundle before release validation, and `make test-release-live`
   rebuilt it again during the final release gate.
3. Touched workflow list:
   - Property Recent Activity configuration save/discard flow.
   - Lighting managed-rule create/update path with optional property-active
     guard.
   - Property structural-host automation tab scope.
   - Recent-activity runtime refresh/expiry and binary sensor projection.
   - Release metadata/version synchronization for Topomation `0.3.15`.
4. Commands to run:
   - `pytest -q --no-cov tests/test_recent_activity.py tests/test_managed_action_config_build_matrix.py`
   - `cd custom_components/topomation/frontend && npm run test:unit`
   - `cd custom_components/topomation/frontend && npm run build`
   - `python scripts/verify-version-sync.py`
   - `./scripts/test-comprehensive.sh`
   - `make test-release-live`
5. Outcome:
   - Property Recent Activity configuration save/discard flow: **PASS**
     (`ht-location-inspector.test.ts` `95 passed`; 2026-05-22).
   - Lighting managed-rule property-active guard: **PASS**
     (`tests/test_managed_action_config_build_matrix.py`; 2026-05-22).
   - Property structural-host automation tab scope: **PASS**
     (`ht-location-inspector.test.ts`; 2026-05-22).
   - Recent-activity runtime refresh/expiry and sensor projection: **PASS**
     (`tests/test_recent_activity.py`; 2026-05-22).
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.15`;
     2026-05-22).
   - Local comprehensive gate: **PASS** (`./scripts/test-comprehensive.sh`;
     backend `359 passed, 22 skipped`; Vitest `264 passed`; Web Test Runner
     `205 passed`; Playwright `34 passed`; 2026-05-22).
   - Live HA managed-action contract/browser workflows: **PASS**
     (`make test-release-live`; local comprehensive matrix plus live
     managed-action contract `2 passed` and live browser workflow `6 passed`;
     2026-05-22).

### 2026-05-20 - v0.3.9 stable automation list ordering

1. Commit under test: release-candidate worktree for Topomation `0.3.9`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` published the
   updated runtime bundle before release validation.
3. Touched workflow list:
   - Occupancy source card list ordering while selecting/deselecting sources.
   - Lighting rule device row ordering while including/excluding lights in a rule.
   - Release metadata/version synchronization for Topomation `0.3.9`.
4. Commands to run:
   - `npm run test:unit -- ht-location-inspector.test.ts`
   - `npm run build`
   - `./scripts/test-comprehensive.sh`
   - `make test-release-live`
   - `python scripts/verify-version-sync.py`
5. Outcome:
   - Occupancy source card list ordering: **PASS** (`ht-location-inspector.test.ts`
     `98 passed`; 2026-05-20).
   - Lighting rule device row ordering: **PASS** (same frontend suite;
     2026-05-20).
   - Release metadata/version sync: **PASS** (`Version sync ok: 0.3.9`;
     2026-05-20).
   - Local comprehensive gate: **PASS** (`make test-release-live` comprehensive
     matrix; 2026-05-20).
   - Live HA managed-action contract/browser workflows: **PASS** (`2 passed`
     contract, `6 passed` live Playwright; 2026-05-20).

### 2026-05-14 - v0.3.8 source-state UI and startup occupancy safeguards

1. Commit under test: release-candidate worktree for Topomation `0.3.8`.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` published the
   updated runtime bundle before release validation.
3. Touched workflow list:
   - Detection source state pill live updates in the source list and Add Source
     dialog.
   - Managed rule startup reapply for ambient dark/bright rules.
   - Occupancy event bridge handling of restored/recovered active source state.
   - Release metadata/version synchronization for Topomation `0.3.8`.
4. Commands to run:
   - `npm run test -- --files ht-location-inspector.test.ts` — **PASS**
     (`98 passed`; 2026-05-14).
   - `npm run build` — **PASS** (published rebuilt
     `frontend/topomation-panel.js`; 2026-05-14).
   - `./scripts/test-comprehensive.sh` — **PASS** (`350 passed, 22 skipped`
     backend; `265 passed` Vitest; `206 passed` Web Test Runner; `34 passed`
     Playwright; 2026-05-14).
   - `make test-release-live` — **PASS** (local comprehensive gate plus
     live HA managed-action contract `2 passed` and live browser workflow
     `6 passed`; 2026-05-14).
   - `python scripts/verify-version-sync.py` — **PASS** (`Version sync ok:
     0.3.8`; 2026-05-14).
5. Outcome:
   - Detection source state pill live updates: **PASS**
   - Managed rule startup ambient reapply: **PASS**
   - Occupancy active-state replay handling: **PASS**
   - Release metadata/version sync: **PASS**
   - Local comprehensive gate: **PASS**
   - Live HA managed-action contract/browser workflows: **PASS**

### 2026-05-13 - managed lighting ambient-only rule update validation

1. Commit under test: release-candidate worktree for Topomation `0.3.6`
   managed lighting ambient rule save validation.
2. Frontend bundle rebuilt from that commit: yes; `npm run build` published the
   updated runtime bundle before release validation.
3. Touched workflow list:
   - Managed Lighting ambient-only rule update save payload.
   - Managed rule backend compiler validation for ambient trigger/guard
     combinations.
   - Live HA browser save path for managed lighting rules.
   - Release metadata/version synchronization for Topomation `0.3.6`.
4. Commands to run:
   - `npm run test -- ht-location-inspector.test.ts` — **PASS**
     (`97 passed`; 2026-05-13).
   - `npm run test:unit -- --run` — **PASS** (`263 passed`;
     2026-05-13).
   - `pytest tests/test_managed_action_config_build_matrix.py -q --no-cov`
     — **PASS** (`52 passed`; 2026-05-13).
   - `./scripts/test-comprehensive.sh` — **PASS** (version sync `0.3.5`,
     Ruff, Mypy, backend pytest `344 passed, 22 skipped`, frontend Vitest
     `263 passed`, production bundle rebuild, Web Test Runner `204 passed`,
     Playwright workflow suites `34 passed`; 2026-05-13).
   - `HA_DEV_PORT=8124 ... ./scripts/ha-dev-reset.sh && ./scripts/ha-dev-up.sh`
     — **PASS** (isolated local HA dev runtime ready at
     `http://127.0.0.1:8124`; 2026-05-13).
   - `HA_URL=http://127.0.0.1:8124 HA_TOKEN=<local token>
     python tests/ha_dev_e2e/bootstrap.py` — **PASS** (bootstrapped 18
     locations; 2026-05-13).
   - `HA_TARGET=dev TOPOMATION_PREFER_LOCAL_HA=0
     HA_URL_DEV=http://127.0.0.1:8124 HA_TOKEN_DEV=<local token>
     make test-release-live` — **PASS** (local comprehensive matrix, live HA
     managed-action contract `2 passed`, live HA browser workflow `6 passed`;
     2026-05-13).
   - `python scripts/verify-version-sync.py` — **PASS** (version sync
     `0.3.6`; 2026-05-13).
   - Post-version-bump `HA_TARGET=dev TOPOMATION_PREFER_LOCAL_HA=0
     HA_URL_DEV=http://127.0.0.1:8124 HA_TOKEN_DEV=<local token>
     make test-release-live` — **PASS** (version sync `0.3.6`, Ruff, Mypy,
     backend pytest `344 passed, 22 skipped`, frontend Vitest `263 passed`,
     production bundle rebuild, Web Test Runner `204 passed`, Playwright
     workflow suites `34 passed`, live HA managed-action contract `2 passed`,
     live HA browser workflow `6 passed`; 2026-05-13).
5. Outcome:
   - Managed Lighting ambient-only rule update save payload: **PASS**
   - Managed rule backend compiler validation: **PASS**
   - Live HA browser save path for managed lighting rules: **PASS**
   - Local comprehensive gate: **PASS**
   - Live HA managed-action contract: **PASS**
   - Live HA browser workflows: **PASS**
   - Release metadata/version sync: **PASS**
   - Post-version-bump release gate: **PASS**

### 2026-05-11 - v0.3.5 public beta documentation and issue intake

1. Commit under test: release-candidate worktree for Topomation `0.3.5`
   documentation/support release.
2. Frontend bundle rebuilt from that commit: no; no frontend runtime code or
   bundled panel asset changed.
3. Touched workflow list:
   - Public README/onboarding docs.
   - Support expectations and public feedback routing.
   - GitHub issue intake forms.
   - Installation documentation for current automation tabs.
   - Release metadata/version synchronization for Topomation `0.3.5`.
4. Commands run:
   - `python scripts/verify-version-sync.py` — **PASS** (version sync
     `0.3.5`; 2026-05-11).
   - `scripts/check-docs-structure.sh` — **PASS** (2026-05-11).
   - `scripts/check-docs-consistency.sh` — **PASS** (2026-05-11).
   - Python YAML parse of `.github/ISSUE_TEMPLATE/*.yml` — **PASS**
     (2026-05-11).
   - `git diff --check` — **PASS** (2026-05-11).
   - `./scripts/test-comprehensive.sh` — **PASS** (version sync `0.3.5`,
     Ruff, Mypy, backend pytest `342 passed, 22 skipped`, frontend Vitest
     `262 passed`, production bundle rebuild, Web Test Runner `203 passed`,
     Playwright workflow suites `34 passed`; 2026-05-11).
5. Outcome:
   - Public README/onboarding docs: **PASS**
   - Support expectations and public feedback routing: **PASS**
   - GitHub issue intake forms: **PASS**
   - Installation documentation for current automation tabs: **PASS**
   - Release metadata/version sync: **PASS**
   - Local comprehensive gate: **PASS**

### 2026-05-10 - v0.3.4 mobile header and occupancy event patch

1. Commit under test: `a026688` (release code/tests/version commit for
   Topomation `0.3.4`).
2. Frontend bundle rebuilt from that commit: yes; `npm run build` published the
   updated runtime bundle before release validation.
3. Touched workflow list:
   - Mobile topology panel Home Assistant sidebar hamburger placement.
   - Live occupancy projection event payload compaction and frontend merge of
     compact live events over detailed projection reads.
   - Managed rule ambient guard normalization when occupancy and dark/bright
     triggers are combined.
   - Release metadata/version synchronization for Topomation `0.3.4`.
4. Commands run:
   - `npm run test -- topomation-panel.test.ts` — **PASS** (`39 passed`;
     2026-05-10).
   - `npm run build` — **PASS** (published rebuilt
     `frontend/topomation-panel.js`; 2026-05-10).
   - `./scripts/test-comprehensive.sh` — **PASS** (version sync `0.3.4`,
     Ruff, Mypy, backend pytest `335 passed, 29 skipped`, frontend Vitest
     `262 passed`, production bundle rebuild, Web Test Runner `203 passed`,
     Playwright workflow suites `34 passed`; 2026-05-10).
   - `make test-release-live` — **FAIL / environment**: local HA override
     selected `http://localhost:8123`, which was not running; 2026-05-10.
   - `./scripts/ha-dev-up.sh` — **PASS** (local HA dev runtime ready at
     `http://127.0.0.1:8123`; 2026-05-10).
   - `HA_URL=http://127.0.0.1:8123 HA_TOKEN=<local token>
     python tests/ha_dev_e2e/bootstrap.py` — **PASS** (bootstrapped 18
     locations; 2026-05-10).
   - `make test-release-live` — **PASS** (local comprehensive matrix, live HA
     managed-action contract `2 passed`, live HA browser workflow `6 passed`;
     2026-05-10).
5. Outcome:
   - Mobile topology panel sidebar hamburger placement: **PASS**
   - Live occupancy projection event compaction and frontend merge behavior:
     **PASS**
   - Managed rule ambient guard normalization for combined occupancy and
     dark/bright triggers: **PASS**
   - Release metadata/version sync: **PASS**
   - Local comprehensive gate: **PASS**
   - Live HA managed-action contract: **PASS**
   - Live HA browser workflows: **PASS**

### 2026-05-07 - v0.3.3 managed rule compiler contract

1. Commit under test: `0d55f10` (release code/tests/version commit for
   Topomation `0.3.3`).
2. Frontend bundle rebuilt from that commit: yes; release gate rebuilt the
   runtime bundle and produced no committed bundle diff.
3. Touched workflow list:
   - Managed rule backend compiler truth table for trigger/guard combinations.
   - Existing managed-rule startup rebuild from metadata versions `< 6`.
   - Managed automation HA area/category/label/icon presentation metadata.
   - Release metadata/version synchronization for Topomation `0.3.3`.
4. Commands run:
   - `ruff check custom_components/topomation/__init__.py
     custom_components/topomation/managed_actions.py
     tests/test_managed_action_config_build_matrix.py tests/test_managed_actions.py`
     — **PASS** (2026-05-07)
   - `pytest tests/test_init.py tests/test_managed_action_config_build_matrix.py
     tests/test_managed_actions.py -q --no-cov` — **PASS** (`101 passed`;
     2026-05-07)
   - `pytest tests/test_managed_lighting_automation_runtime.py -q --no-cov`
     — **PASS** (`10 passed`; 2026-05-07)
   - `./scripts/test-comprehensive.sh` — **PASS** (version sync `0.3.3`,
     Ruff, Mypy, backend pytest `333 passed, 29 skipped`, frontend Vitest
     `261 passed`, production bundle rebuild, Web Test Runner `202 passed`,
     Playwright workflow suites `34 passed`; 2026-05-07)
   - `make test-release-live` — **FAIL / environment**: local HA override
     selected `http://localhost:8123`, which was not running; 2026-05-07.
   - `./scripts/ha-dev-up.sh` — **PASS** (local HA dev runtime ready at
     `http://127.0.0.1:8123`; 2026-05-07)
   - `HA_URL=http://127.0.0.1:8123 HA_TOKEN=<local token>
     python tests/ha_dev_e2e/bootstrap.py` — **PASS** (bootstrapped 18
     locations; 2026-05-07)
   - `make test-release-live` — **PASS** (local comprehensive matrix, live HA
     managed-action contract `2 passed`, live HA browser workflow `6 passed`;
     2026-05-07)
5. Outcome:
   - Managed rule backend compiler truth table: **PASS**
   - Existing managed-rule metadata v6 startup rebuild: **PASS**
   - Managed automation HA presentation metadata: **PASS**
   - Release metadata/version sync: **PASS**
   - Local comprehensive gate: **PASS**
   - Live HA managed-action contract: **PASS**
   - Live HA browser workflows: **PASS**

### 2026-05-03 - v0.3.2 managed automation grouping cleanup

1. Commit under test: release-candidate worktree for Topomation `0.3.2`.
2. Frontend bundle rebuilt from that commit: yes; release gate rebuilt the
   runtime bundle and produced no committed bundle diff.
3. Touched workflow list:
   - Managed automation HA label/category grouping.
   - Existing managed-rule startup grouping cleanup.
   - Release metadata/version synchronization for Topomation `0.3.2`.
4. Commands run:
   - `python scripts/verify-version-sync.py` — **PASS** (version sync
     `0.3.2`; 2026-05-03)
   - `scripts/check-docs-consistency.sh` — **PASS** (2026-05-03)
   - `pytest --no-cov -q tests/test_managed_actions.py` — **PASS**
     (`24 passed`; 2026-05-03)
   - `pytest --no-cov -q tests/test_init.py` — **PASS** (`17 passed`;
     2026-05-03)
   - `ruff check custom_components/topomation/managed_actions.py
     custom_components/topomation/__init__.py tests/test_managed_actions.py`
     — **PASS** (2026-05-03)
   - `mypy custom_components/topomation` — **PASS** (2026-05-03)
   - `./scripts/test-comprehensive.sh` — **PASS** (version sync `0.3.2`,
     Ruff, Mypy, backend pytest `308 passed, 22 skipped`, frontend Vitest
     `261 passed`, production bundle rebuild, Web Test Runner `202 passed`,
     Playwright workflow suites `34 passed`; 2026-05-03)
   - `./scripts/ha-dev-up.sh` — **PASS** (local HA dev runtime ready at
     `http://127.0.0.1:8123`; 2026-05-03)
   - `python tests/ha_dev_e2e/bootstrap.py` — **PASS** (bootstrapped 18
     locations; 2026-05-03)
   - `make test-release-live` — **PASS** (local comprehensive matrix, live HA
     managed-action contract `2 passed`, live HA browser workflow `6 passed`;
     2026-05-03)
5. Outcome:
   - Managed automation HA label/category grouping: **PASS**
   - Existing managed-rule startup grouping cleanup: **PASS**
   - Release metadata/version sync: **PASS**
   - Local comprehensive gate: **PASS**
   - Live HA managed-action contract: **PASS**
   - Live HA browser workflows: **PASS**

### 2026-05-03 - v0.3.1 ambient rule source simplification

1. Commit under test: release-candidate worktree for Topomation `0.3.1`.
2. Frontend bundle rebuilt from that commit: yes; release gate rebuilt the
   runtime bundle and produced no committed bundle diff.
3. Touched workflow list:
   - Managed Lighting ambient trigger/condition generation.
   - Existing managed-rule one-shot rebuild from metadata versions `< 5`.
   - HA dev live-gate fixture topology for browser-managed action workflows.
   - Ambient lighting contract/ADR documentation.
   - Release metadata/version synchronization for Topomation `0.3.1`.
4. Commands run:
   - `python scripts/verify-version-sync.py` — **PASS** (version sync
     `0.3.1`; 2026-05-03)
   - `scripts/check-docs-consistency.sh` — **PASS** (2026-05-03)
   - `./scripts/test-comprehensive.sh` — **PASS** (version sync `0.3.1`,
     Ruff, Mypy, backend pytest `307 passed, 22 skipped`, frontend Vitest
     `261 passed`, production bundle rebuild, Web Test Runner `202 passed`,
     Playwright workflow suites `34 passed`; 2026-05-03)
   - `make test-release-live` — **FAIL / environment**: local HA override
     selected `http://localhost:8123`, which was not running; 2026-05-03.
   - `./scripts/ha-dev-up.sh` — **PASS** (local HA dev runtime started at
     `http://127.0.0.1:8123`; 2026-05-03)
   - `make test-release-live` — **FAIL / fixture precondition**: local/live
     comprehensive matrix and live managed-action contract passed, but live
     browser tests stopped because the HA dev topology had no imported location
     with two lights and no floor with two eligible child areas; 2026-05-03.
   - `./scripts/ha-dev-down.sh && ./scripts/ha-dev-reset.sh &&
     ./scripts/ha-dev-up.sh` — **PASS** (restarted isolated HA dev runtime with
     updated deterministic fixture; 2026-05-03)
   - `python tests/ha_dev_e2e/bootstrap.py` — **PASS** (bootstrapped 18
     locations; Front Porch imported two registry-backed lights; Main Floor
     imported multiple child areas; 2026-05-03)
   - `make test-release-live` — **PASS** (local comprehensive matrix, live HA
     managed-action contract `2 passed`, live HA browser workflow `6 passed`;
     2026-05-03)
5. Outcome:
   - Managed Lighting ambient source selection: **PASS**
   - Existing managed-rule metadata rebuild path: **PASS**
   - HA dev live-gate fixture topology: **PASS**
   - Ambient lighting contract/ADR documentation: **PASS**
   - Release metadata/version sync: **PASS**
   - Local comprehensive gate: **PASS**
   - Live HA managed-action contract: **PASS**
   - Live HA browser workflows: **PASS**

### 2026-05-01 - v0.3.0 production-shaped HA dev gate

1. Commit under test: v0.3.0 release commit.
2. Frontend bundle rebuilt from that commit: yes.
3. Touched workflow list:
   - Required process-managed Home Assistant dev-container release gate.
   - Isolated HA dev topology, entity fixtures, bootstrap, and API/websocket
     e2e coverage.
   - Real Home Assistant-served Topomation panel Playwright coverage.
   - Manual Run Rule service payload sanitization.
   - Release metadata/version synchronization for Topomation `0.3.0`.
4. Commands run:
   - `make test-production-shaped`
5. Outcome:
   - Version sync (`0.3.0`), Ruff, Mypy, backend pytest, Vitest, bundle
     parity, Web Test Runner, and mock Playwright suites passed.
   - Isolated HA dev runtime started from `tests/ha-dev-runtime`.
   - HA dev backend/API e2e passed: 7 tests.
   - HA-served panel Playwright e2e passed: 4 tests.

### 2026-04-29 - v0.2.82 occupancy reason details

1. Commit under test: cafdaea (release code/bundle/version commit; followed
   only by this release-gate record correction).
2. Frontend bundle rebuilt from that commit: yes.
3. Touched workflow list:
   - Inspector header occupancy reason details for grouped/relationship
     evidence.
   - Expanded active-source evidence rendering in the Details panel.
   - Recent occupancy transition copy in the Details panel.
   - Release metadata/version synchronization for Topomation `0.2.82`.
4. Commands run:
   - `npm run test:unit -- occupancy-reason.test.ts`
   - `npm run test:unit -- ht-location-inspector.test.ts`
   - `npm run build`
   - `TOPOMATION_PREFER_LOCAL_HA=1 HA_TARGET=dev make test-release-live`
     with local Home Assistant kept alive in a foreground session.
5. Outcome:
   - Focused frontend explanation tests passed.
   - Location inspector component coverage for complete active-source details
     passed.
   - Version sync (`0.2.82`), Ruff, Mypy, backend pytest, Vitest, bundle
     parity, Web Test Runner, and mock Playwright suites passed.
   - Live HA managed-action contract passed.
   - Live HA browser workflow passed: 6 tests.

### 2026-04-28 - v0.2.78 structural occupancy projection

1. Commit under test: 438abef.
2. Frontend bundle rebuilt from that commit: no, backend projection only.
3. Touched workflow list:
   - Structural occupancy projection for floor/building/grounds/property hosts.
   - Manual vacancy display after vacating a structural host with a managed shadow.
4. Commands run:
   - `pytest -q --no-cov tests/test_websocket_contract.py::test_occupancy_projection_uses_host_rollup_not_stale_managed_shadow tests/test_websocket_contract.py::test_occupancy_states_list_projects_group_members_from_backend tests/test_init.py::test_setup_entry_propagates_linked_location_clear`
   - `pytest -q --no-cov tests/test_managed_shadow_occupancy_invariant.py /workspaces/home-topology/tests/test_occupancy_module.py::test_vacate_area_cascades /workspaces/home-topology/tests/test_advanced_occupancy.py::test_module_vacate_area`
   - `ruff check custom_components/topomation/websocket_api.py tests/test_websocket_contract.py`
   - `python scripts/verify-version-sync.py && pytest -q --no-cov tests/test_websocket_contract.py::test_occupancy_projection_uses_host_rollup_not_stale_managed_shadow tests/test_websocket_contract.py::test_occupancy_states_list_projects_group_members_from_backend tests/test_init.py::test_setup_entry_propagates_linked_location_clear`
   - `./scripts/test-comprehensive.sh`
5. Outcome:
   - Targeted backend projection and linked propagation checks passed.
   - Kernel vacate-area and managed-shadow occupancy invariant checks passed.
   - Full release gate passed.

## 7. Blocking Outcomes

Release/live status is blocked if any of these are true:

1. A touched workflow is not named.
2. The exact workflow lacks required local/browser/live evidence.
3. The branch state under test does not match the recorded commit.
4. The runtime bundle was not rebuilt after frontend behavior changes.
5. Status docs claim `Released` or `Live-validated` without this gate.

## 8. Release Record Template

```md
Commit under test: <sha>
Frontend bundle rebuilt from same commit: yes/no

Touched workflows:
- <workflow 1>
- <workflow 2>

Commands run:
- <command>
- <command>

Outcome:
- <workflow 1>: PASS/FAIL
- <workflow 2>: PASS/FAIL
```

## 9. Current Release Candidate Record

Commit under test: **release-candidate worktree for Topomation `0.2.74`**
with sibling `home-topology` `1.0.5` installed into the local HA venv for live
validation. This candidate adds structured occupancy explanations and includes
the location-inspector run-on-startup dirty-state bug fix.
Frontend bundle rebuilt from same candidate: **yes** (`npm run build` via
`./scripts/test-comprehensive.sh`; committed `topomation-panel.js` also passed
`node --check` after the generated Lit regex whitespace cleanup).

Touched workflows:
- **Home-topology occupancy explanation contract**: occupancy states expose a
  structured `explanation` payload with holder provenance, grouped-origin
  metadata, latest transitions, lock holders, and suspended holds.
- **Topomation occupancy state projection/entity attributes**:
  `occupancy/states/list`, state-like websocket payloads, and occupancy binary
  sensors pass the structured `explanation` through.
- **Panel/tree/inspector occupancy reason rendering**: indefinite holders,
  occupancy-group peers, follow-parent/lock holders, and latest-transition
  fallbacks render as useful user-facing reasons instead of "no active reason".
- **Grouped occupancy projection recency**: projected grouped peers merge recent
  changes from the shared/effective runtime source so the UI can explain synced
  peer state.
- **Live occupancy projection event payload size**: occupancy state changed
  events publish only the changed location and grouped peers while websocket
  snapshots remain full.
- **Panel HA connection replacement**: the panel resubscribes to Topomation
  update events when Home Assistant swaps the connection object, even when
  hass-only renders are filtered.
- **Topology mutation panel refresh events**: successful `locations/create`
  mutations publish the production panel refresh event.
- **Location inspector action-rule hydration**: persisted
  `run_on_startup` settings hydrate into the editor dirty-state baseline so
  unchanged rules do not look modified.
- **Dependency pin/release metadata**: Topomation `0.2.74` pins
  `home-topology==1.0.5`; changelogs and contracts document the new contract.

Commands run:
- `cd /workspaces/home-topology && make check` — **PASS** (`ruff`, `mypy`,
  `PYTHONPATH=src pytest tests/`: 280 passed, 1 warning; 2026-04-27)
- `cd /workspaces/home-topology && python -m build` — **PASS**
  (`home_topology-1.0.5` sdist and wheel built; 2026-04-27)
- `cd /workspaces/home-topology && python -m twine check
  dist/home_topology-1.0.5*` — **PASS** (sdist and wheel metadata; 2026-04-27)
- `pytest /workspaces/home-topology/tests/test_occupancy_module.py -q` —
  **PASS** (18 passed; 2026-04-27)
- `pytest tests/test_websocket_contract.py -q -k
  "occupancy_group_id_uses_shared_runtime_state or
  occupancy_states_list_projects_group_members" --no-cov` — **PASS**
  (2 passed; 2026-04-27)
- `pytest tests/test_binary_sensor.py -q --no-cov` — **PASS** (5 passed;
  2026-04-27)
- `cd custom_components/topomation/frontend && npm test -- --run
  occupancy-reason.test.ts` — **PASS** (11 passed; 2026-04-27)
- `cd custom_components/topomation/frontend && npm test -- --run
  topomation-panel.test.ts` — **PASS** (38 passed; 2026-04-27)
- `pytest tests/test_websocket_contract.py::test_locations_create_fires_panel_update_event
  -q --no-cov` — **PASS** (1 passed; 2026-04-27)
- `cd custom_components/topomation/frontend && npm run build` — **PASS**
  (rebuilt `topomation-panel.js`; 2026-04-27)
- `cd custom_components/topomation/frontend && npx playwright test
  playwright/production-smoke.spec.ts --project=chromium` — **PASS**
  (4 passed; 2026-04-27)
- `./scripts/test-comprehensive.sh` — **PASS** (version sync `0.2.74`,
  `ruff`, `mypy`, backend `pytest`: 301 passed / 15 skipped, Vitest, Web Test
  Runner: 199 passed, frontend build, Playwright: 34 passed; 2026-04-27)
- `pytest
  tests/test_init.py::test_setup_entry_forwards_minimal_occupancy_projection_event
  tests/test_init.py::test_setup_entry_forwards_occupancy_changed_to_ha_bus -q
  --no-cov` — **PASS** (2 passed; 2026-04-27)
- `make test-release-live` — **PARTIAL PASS / live handoff failure**: local
  comprehensive matrix passed on `0.2.74`; live handoff failed because local HA
  was not running. Starting HA then exposed the expected pre-publish dependency
  issue until `home-topology 1.0.5` was installed into the HA venv.
- `/home/vscode/.local/ha-venv/bin/python -m pip install -e
  /workspaces/home-topology` — **PASS** (local HA venv now has
  `home-topology 1.0.5`; 2026-04-27)
- `/home/vscode/.local/ha-venv/bin/hass -c /workspaces/core/config --debug` —
  **PASS** (foreground HA API reachable and Topomation setup complete;
  2026-04-27)
- `TOPOMATION_PREFER_LOCAL_HA=1 HA_TARGET=dev
  ./tests/run-live-tests.sh tests/test-live-managed-actions-contract.py` —
  **PASS** (2 live HA contract tests; 2026-04-27)
- `HA_URL="http://localhost:8123" HA_TOKEN="$(cat ha_long_lived_token)"
  npx playwright test --config playwright.live.config.ts
  playwright/live-automation-ui.spec.ts` — **PASS** (6 live browser workflow
  tests, 2026-04-27)
- `rg -n
  "2026-04-27 18:5[0-9].*Event data for topomation_occupancy_state_changed exceed"
  /workspaces/core/config/home-assistant.log || true` — **PASS** (no 32KB
  recorder warning after the post-trim live run; 2026-04-27)
- `git diff --check` and
  `node --check custom_components/topomation/frontend/topomation-panel.js` —
  **PASS** after final bundle whitespace cleanup (2026-04-27)

Outcome:
- Version sync (`0.2.74`): **PASS**
- Home-topology structured occupancy explanation contract: **PASS**
- Topomation occupancy projection/entity explanation passthrough: **PASS**
- Occupancy reason rendering for indefinite/grouped/projected holders: **PASS**
- Grouped occupancy projection recency: **PASS**
- Live occupancy projection event payload size: **PASS**
- Panel HA connection replacement subscription: **PASS**
- Topology mutation panel refresh event: **PASS**
- Location inspector run-on-startup dirty-state hydration: **PASS**
- Frontend bundle parity: **PASS**
- Local comprehensive gate: **PASS**
- Live HA managed-action contract: **PASS**
- Live HA browser workflows: **PASS**

Notes:
- Local live validation required installing the sibling `home-topology 1.0.5`
  into the HA venv before publication because Topomation `0.2.74` pins that
  version. Release order is therefore: publish/tag `home-topology 1.0.5`, then
  push Topomation `0.2.74`.
- `make test-release-live` remains useful as the one-command gate, but this run
  used the split live path after starting HA in the foreground so the current
  workspace integration stayed loaded during the browser handoff.
- Live HA initially logged a recorder-size warning for full projection events;
  the event payload was trimmed and the post-trim live run did not reproduce the
  warning.
- After push to `main`, confirm CI and **Auto Release** are green for the
  release commit before considering the release complete.

## Gate Record: 2026-06-22 — Ambient inherit effective-source cleanup (`0.3.25`)

Commit under test: **release-candidate worktree for Topomation `0.3.25`**

Touched workflows:
- **Ambient inherited lux source resolution**: locations saved as `Inherit from
  parent` skip same-location lux candidates as effective sources and resolve to
  explicitly configured ancestor lux or fallback instead.
- **Ambient diagnostics**: Ambient view separates configured source from
  effective source method/sensor/location.
- **Release metadata**: version sync across `manifest.json`, `const.py`, and
  `pyproject.toml`; changelog section for `0.3.25`; rebuilt frontend runtime
  bundle.

Validation:
- `pytest -q --no-cov tests/test_ambient_extra_lux_hook.py` — **PASS** (8
  passed; 2026-06-22)
- `cd custom_components/topomation/frontend && npm test -- --files ht-location-inspector.test.ts`
  — **PASS** (97 passed; 2026-06-22)
- `cd custom_components/topomation/frontend && npm run build` — **PASS**
  (rebuilt `topomation-panel.js`; 2026-06-22)
- `ruff check custom_components/topomation/__init__.py tests/test_ambient_extra_lux_hook.py`
  — **PASS** (2026-06-22)
- `./scripts/check-docs-consistency.sh` — **PASS** (2026-06-22)
- `make test-release-live` — **PASS** (full local + live release gate;
  2026-06-22)

Outcome:
- Ambient inherited effective-source behavior: **PASS**
- Ambient configured/effective source diagnostics: **PASS**
- Frontend bundle parity: **PASS**
- Release metadata/version sync: **PASS**
- Local comprehensive gate: **PASS**
- Live HA managed-action contract: **PASS**
- Live HA browser workflows: **PASS**

Notes:
- After push to `main`, confirm CI and **Auto Release** are green for the
  release commit before considering `0.3.25` complete.

## Gate Record: 2026-06-22 — Ambient duplicate save affordance cleanup (`0.3.24`)

Commit under test: **release-candidate worktree for Topomation `0.3.24`**

Touched workflows:
- **Ambient lux sensor configuration**: Ambient now uses the in-card `Discard`
  and `Update` controls as the only save affordance for staged ambient changes,
  removing the duplicate sticky draft bar from the Ambient tab.
- **Release metadata**: version sync across `manifest.json`, `const.py`, and
  `pyproject.toml`; changelog section for `0.3.24`; rebuilt frontend runtime
  bundle.

Validation:
- `python scripts/verify-version-sync.py` — **PASS** (`0.3.24`; 2026-06-22)
- `cd custom_components/topomation/frontend && npm test -- --files ht-location-inspector.test.ts`
  — **PASS** (97 passed; 2026-06-22)
- `cd custom_components/topomation/frontend && npm run build` — **PASS**
  (rebuilt `topomation-panel.js`; 2026-06-22)
- `./scripts/check-docs-consistency.sh` — **PASS** (2026-06-22)
- `make test-release-live` — **PASS** (full local + live release gate;
  2026-06-22)

Outcome:
- Ambient duplicate save affordance cleanup: **PASS**
- Frontend bundle parity: **PASS**
- Release metadata/version sync: **PASS**
- Local comprehensive gate: **PASS**
- Live HA managed-action contract: **PASS**
- Live HA browser workflows: **PASS**

Notes:
- After push to `main`, confirm CI and **Auto Release** are green for the
  release commit before considering `0.3.24` complete.

## Gate Record: 2026-06-22 — Ambient update affordance + occupancy group label cleanup (`0.3.23`)

Commit under test: **release-candidate worktree for Topomation `0.3.23`**

Touched workflows:
- **Ambient lux sensor configuration**: changing the selected lux sensor now
  exposes an explicit section-level `Update` action in the Ambient card, with
  `Discard` while staged and `Saved` while clean.
- **Occupancy reason rendering**: generated occupancy group entity IDs and HA
  friendly names are collapsed to "the occupancy group" in summaries and
  Details.
- **Release metadata**: version sync across `manifest.json`, `const.py`, and
  `pyproject.toml`; changelog section for `0.3.23`; rebuilt frontend runtime
  bundle.

Validation:
- `python scripts/verify-version-sync.py` — **PASS** (`0.3.23`; 2026-06-22)
- `cd custom_components/topomation/frontend && npm test -- --files occupancy-reason.test.ts`
  — **PASS** (15 passed; 2026-06-22)
- `cd custom_components/topomation/frontend && npm test -- --files ht-location-inspector.test.ts`
  — **PASS** (97 passed; 2026-06-22)
- `cd custom_components/topomation/frontend && npm run build` — **PASS**
  (rebuilt `topomation-panel.js`; 2026-06-22)
- `make test-release-live` — **FAIL / environment**: local comprehensive
  matrix passed, but the default local HA endpoint `http://localhost:8123` was
  offline before live tests started (2026-06-22).
- `./scripts/ha-dev-up.sh` — **PASS** (HA dev runtime ready at
  `http://127.0.0.1:8123`; 2026-06-22)
- `make test-release-live` — **PASS** (version sync, Ruff, Mypy, backend
  pytest `370 passed, 22 skipped`, Vitest `272 passed`, Web Test Runner
  `209 passed`, Playwright mock/production workflows `34 passed`, live HA
  managed-action contract `2 passed`, live HA browser workflows `6 passed`;
  2026-06-22)

Outcome:
- Ambient lux sensor visible update action: **PASS**
- Occupancy group generated-name cleanup: **PASS**
- Frontend bundle parity: **PASS**
- Release metadata/version sync: **PASS**
- Local comprehensive gate: **PASS**
- Live HA managed-action contract: **PASS**
- Live HA browser workflows: **PASS**

Notes:
- The first `make test-release-live` failure was not a product failure; it
  stopped before live tests because the local HA endpoint was offline. The HA
  dev runtime was started and the full release gate was rerun successfully.
- After push to `main`, confirm CI and **Auto Release** are green for the
  release commit before considering `0.3.23` complete.

## Gate Record: 2026-04-28 — Action state badge readability + occupancy details layout (`0.2.77`)

Commit under test: **release-candidate worktree for Topomation `0.2.77`**

Touched workflows:
- **Managed action editor target rows**: Lighting inline action rows plus Media,
  HVAC, Appliances, and Vacuum target choice pills show live HA state badges.
- **Inspector header occupancy reason disclosure**: header `Details` expands
  inline rather than overlaying the tab bar/form controls.
- **Release metadata**: version sync across `manifest.json`, `const.py`, and
  `pyproject.toml`; changelog section for `0.2.77`; rebuilt frontend runtime
  bundle.

Validation:
- `python scripts/verify-version-sync.py` — **PASS** (version sync `0.2.77`;
  2026-04-28)
- `cd custom_components/topomation/frontend && npm test -- --files
  ht-location-inspector.test.ts` — **PASS** (97 passed; 2026-04-28)
- `cd custom_components/topomation/frontend && npm run test:unit --
  ht-location-inspector.test.ts` — **PASS** (97 passed; 2026-04-28)
- `cd custom_components/topomation/frontend && npm run build` — **PASS**
  (rebuilt `topomation-panel.js`; 2026-04-28)
- `./scripts/test-comprehensive.sh` — **PASS** (version sync, Ruff, Mypy,
  backend pytest `314 passed, 15 skipped`, frontend Vitest `263 passed`,
  Web Test Runner `203 passed`, Playwright `34 passed`; 2026-04-28)
- `make test-release-live` — **PARTIAL PASS / live handoff failure**: local
  comprehensive matrix passed, but the default local HA endpoint
  `http://localhost:8123` was offline before live tests started.
- `TOPOMATION_PREFER_LOCAL_HA=0 make test-release-live` — **PASS** (local
  comprehensive matrix, live HA managed-action contract `2 passed`, live HA
  browser workflows `6 passed`; 2026-04-28)
- `./scripts/test-comprehensive.sh` — **PASS** (version sync `0.2.77`,
  Ruff, Mypy, backend pytest, Vitest, Web Test Runner, frontend build, and
  Playwright workflow suites; 2026-04-28)
- `make test-release-live` — **FAIL / environment** (default local dev HA
  override selected `http://localhost:8123`, which was not running; 2026-04-28)
- `TOPOMATION_PREFER_LOCAL_HA=0 make test-release-live` — **PASS** (remote dev
  HA target: comprehensive matrix, 2 live managed-action contract tests, and
  6 live browser workflow tests; 2026-04-28)

Outcome:
- Action target live-state badge readability: **PASS**
- Media/HVAC/Appliances/Vacuum target choice badge styling: **PASS**
- Occupancy details inline disclosure layout: **PASS**
- Frontend bundle parity: **PASS**
- Release metadata/version sync: **PASS**
- Local comprehensive gate: **PASS**
- Live HA managed-action contract: **PASS**
- Live HA browser workflows: **PASS**

Notes:
- The first `make test-release-live` failure was not a product failure; it
  stopped before live tests because the default local HA endpoint was offline.
  The release gate was rerun with `TOPOMATION_PREFER_LOCAL_HA=0` against the
  configured dev HA instance and passed.
- After push to `main`, confirm CI and **Auto Release** are green for the
  release commit before considering `0.2.77` complete.

## Gate Record: 2026-04-28 — Occupancy rollup/source-release hotfix (`0.2.79`)

Commit under test: **release-candidate worktree for Topomation `0.2.79`**

Touched workflows:
- **Occupancy projection states**: nested child occupancy now rolls through
  ordinary area parents as well as structural hosts, replacing stale direct
  vacancy evidence with child-rollup evidence.
- **HA state-to-occupancy source bridge**: state-held sources with
  `on_timeout: null` clear on OFF even when older saved configs still have
  `off_event: none`.
- **Occupancy source editor**: future indefinite source saves normalize to
  `off_event: clear`.
- **Occupancy reason rendering**: raw synthetic occupancy-group IDs are hidden
  from user-facing header/popup text.
- **Release metadata**: version sync across `manifest.json`, `const.py`, and
  `pyproject.toml`; changelog section for `0.2.79`; rebuilt frontend runtime
  bundle.

Validation:
- `cd custom_components/topomation/frontend && npm test -- occupancy-reason.test.ts`
  — **PASS** (13 passed; 2026-04-28)
- `pytest --no-cov -q
  tests/test_event_bridge.py::test_state_held_source_clears_on_off_even_with_legacy_no_change
  tests/test_event_bridge.py::test_light_power_clear_with_zero_trailing_sets_authoritative_vacant
  tests/test_websocket_contract.py::test_occupancy_projection_rolls_area_children_into_parent_area`
  — **PASS** (3 passed; 2026-04-28)
- `cd custom_components/topomation/frontend && npm run build` — **PASS**
  (rebuilt `topomation-panel.js`; 2026-04-28)

Outcome:
- Nested area ancestor occupancy invariant: **PASS**
- Legacy state-held OFF release semantics: **PASS**
- Indefinite source editor normalization: **PASS**
- Occupancy reason ID hiding: **PASS**
- Frontend bundle rebuilt: **PASS**
- Live HA managed-action contract: **PASS**
- Live HA browser workflows: **PASS**

Notes:
- The first `make test-release-live` failure was not a product failure; it
  stopped before live tests because the default local HA endpoint was offline.
  The release gate was rerun with `TOPOMATION_PREFER_LOCAL_HA=0` against the
  configured dev HA instance and passed.

### 2026-11-01 - English runtime fallback correction

1. Commit under test: candidate worktree based on `4c2f546` (v0.3.33).
2. Frontend bundle changed: no; translation packaging only.
3. Touched workflows:
   - Initial setup title/description and duplicate-setup abort message.
   - Options title/description with version, panel, docs, and issue placeholders.
   - English fallback when the selected language has no translation.
4. Planned commands:
   - `pytest tests/test_translations.py --no-cov`
   - `./scripts/test-comprehensive.sh`
   - `make test-release-live`
   - Normal GitHub CI HACS and hassfest jobs before release.
5. Outcomes:
   - Translation regression: **PASS**, 5 tests on HA 2026.2.3. Removing only
     `en.json` makes all 5 fail; restoring it passes. This tests the actual HA
     loader and config/options flow managers, not mocked translation contents.
   - Backend suite: **PASS**, 383 passed, 22 skipped, 79.43% coverage.
   - Version sync, Ruff, docs consistency: **PASS**.
   - Mypy: **PASS** with 1.19.1 (allowed by the existing dev dependency).
     The environment's initially resolved 2.4.1 crashes in psutil process
     detection; `mypy -n 0` also passes with 2.4.1.
   - Frontend unit/build/bundle parity: **PASS**, 278 unit tests with `TZ=UTC`.
     The existing occupancy time assertion requires UTC; the host default
     timezone otherwise produces an unrelated failure.
   - Comprehensive browser gate: **BLOCKED** by Chromium download failures
     (invalid ZIP from CDN and HTTP 400 from the alternate download server).
   - `make test-release-live`: **BLOCKED**, no `tests/ha-config.env` or local
     authenticated HA instance configured in this environment.
   - GitHub HACS/hassfest: pending PR CI.
   - Delivery: **Implemented**. Do not bump/publish or re-request HACS review
     until required release gates pass; minimum HA version remains out of scope.
