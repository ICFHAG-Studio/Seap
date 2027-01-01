# Changelog

## Unreleased

### Added

- SEAP Flow Local 0.1.0 adds an opt-in local pilot for trusted teams and a First light icon. Default installations remain in preview.

- [SEAP Flow Local](docs/install/hermes.md#when-you-need-seap-flow-local) coordinates technical waits in Hermes. Autonomous handoffs require execution mode or a verified managed controller. Preview leaves coordination to the team. Automatic binding to the next run (`after_run`) requires the reviewed Hermes 1.1.2 revision. On the reviewed 1.1.1 revision, use a known run ID or coordinate manually.
- `python -m pipeline.next_step` reads a task's status and earlier attempts, then recommends who should act next. It does not change the board. See [what to do when a task is waiting or needs a retry](docs/workflow.md#what-to-do-when-a-task-is-waiting-or-needs-a-retry).
- `pipeline.coordination` provides preview-first commands to record waits, route them to owners, and reconcile delivery and resume receipts. Live delivery and resume require an explicitly selected, independently verified host adapter. See [coordination rollout](docs/workflow.md#stage-the-coordination-rollout).
- `resource-queue` adds opt-in FIFO tickets for shared resources across linked worktrees. Managed claims consume head tickets; release requires a clean audit and a reference to observed process exit. Readiness events do not grant claims or launch work.
- `pipeline.evidence_plan` checks prerequisites for task and interaction tests. Interactive methods require an input probe for each check. The planner can recommend rerunning only missing checks for the same approved candidate and artifact. It does not run or waive tests; `pin` and `verify` still use the full plan. See [verification preflight](docs/handoff.md#plan-verification-and-preflight-acceptance-checks).
- [`land`](docs/workflow.md#fast-forward-a-verified-change-and-remove-its-worktree) previews an approved fast-forward. On apply, it runs checks in the target checkout, saves the approved evidence, then removes the source worktree without deleting its branch. It refuses to proceed with active claims.

### Changed

- Coordinators can assign isolated test setup within the approved task. Ask the user only when a decision exceeds that authority or requires explicit approval.
- Hermes worker previews now check who received a technical request and whether that person can act before suggesting a pause.
- `python install.py PATH` now handles first install and receipt-driven updates for generic and Unreal projects and eligible native Hermes copy installs. Review with `--preview` or `--diff`. Three-way text updates use a proven local base; conflicts stay in separate result files until resolved. See [updates and recovery](docs/install.md#updates).

### Removed

- Removed `install.py --update`. Drop the flag from scripts and rerun the same installer against the target; use `--apply` only for explicit non-interactive application.

- Removed SEAP submodule delivery and the SHA-256-to-SHA-1 snapshot exporter. Use a [verified external checkout](docs/install.md#use-a-verified-external-checkout) or a pinned copy for CI and QA. See the [migration note](docs/install/submodule.md) for older receipts and project gitlinks.

### Compatibility and rollout

- Manual handoffs and ordinary claims for unmanaged resources remain available. Existing claims can still be audited and released if provider settings are invalid. Unsupported coordination routes stay blocked rather than falling back automatically; no idle polling or automatic dispatch is added.
- Before enabling FIFO, pause writers and new claims, release active claims in their original checkouts, and align all linked-worktree controllers. The first applied request opts that resource in permanently in the shared registry; an empty queue does not permit downgrade. See [FIFO rollout and drain](docs/workflow.md#enable-and-drain-a-resource-fifo).
- See the [opt-in Unreal interactive runner guide](integrations/unreal/interactive/README.md) for prerequisites and evidence limits. Runner evidence is a QA attachment, not a substitute for the full verification report.
- The [Hermes coordination bridge](integrations/hermes/coordination/README.md) is opt-in. Installing profiles or selecting the Hermes harness does not enable it.

## 0.1.0

Local preview. See [installation](docs/install.md) and the [manual test checklist](docs/manual-test.md).

### Added

- Project settings guide, optional write routes and an inert `AGENTS.md.ToMerge` example. The one-command installer offers local Git exclusions without editing the shared ignore file.

- One-command project installation with automatic adapter selection, verification and `.ToMerge` copies for manual comparison.

- Project-owned settings, task routing and cooperative write reservations across linked checkouts.
- Independent review and verification of one candidate against a pinned plan, including interactions between tasks.
- Eleven [Hermes roles and their procedures](integrations/hermes/catalog.toml), with manual handoff when board permissions or procedures are unavailable.
- [Unreal project templates and verification](docs/install/unreal.md#verification) and offline submodule delivery (since removed; see the [migration note](docs/install/submodule.md)).

### Changed

- Install role prompts unchanged. List team settings and available procedures in the context index. An artifact-only review does not approve the source revision.

- Give each new board task that edits files its own worktree. Reuse it only for corrections to that task, after checking ownership and revision. The board guide explains when to ask for a fresh review and how to transfer a reserved build or test slot.

- The shared installer recognizes existing Hermes homes. Native role names replace prefixed profiles. Compare conflicts by default or back up and replace selected prompts and skills with `--force`. Use the original installer to remove legacy prefixed installations.

- Breaking: routing requires seven Task Compass columns. Move paths, dependencies and resources out of `seap.toml` before updating. Keep the previous toolkit and project files together for rollback.

- Rerun the same installer command for updates. Local Git rules keep comparison files visible.
- Optional `workflow_review` provides manual, offline report feedback. It is independent of the editor pack.

- New projects and profiles default to English for conversations and tasks. Existing settings are preserved.
- Verification requires an independent `--approved-pin`. A replacement report cannot redefine the agreed checks.
- Build deadlines and group formation limits are separate.

### Fixed

- Confirmed failures remain visible when other results are incomplete.
- Project initialization preserves existing files. Line ending changes alone no longer prevent removal of managed project files.

### Compatibility

Do not reuse unpublished draft receipts or approvals. Release active claims before switching versions. Retain the matching toolkit, settings and home for removal or rollback. Check [role behavior](docs/pilot.md) before switching teams. Installation does not change dispatcher permissions or certify runtime behavior.
