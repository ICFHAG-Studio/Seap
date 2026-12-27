# Project workflow

## Project settings

Run commands from the SEAP checkout. Replace `PATH` with the target project's absolute root. Use the Git root for coordination and verification, not a nested component. [Initialize the project](install.md#initialize-the-project) once. Existing files are preserved.

```text
project/
  AGENTS.md              Project instructions, maintained by the team
  .seap/seap.toml        Languages and limits
  .seap/features.toml    Feature switches
  docs/task-compass.md   Domains, required reading and shared change areas
```

The [defaults](../pipeline/defaults) seed new projects. Edit the project copy, not a linked toolkit. Under `[language]`, `conversation` and `tasks` default to `en` and can be changed independently. Under `[build]`, `batch_wait_seconds` limits group formation; `timeout_seconds` is a deadline for the external build runner to enforce. SEAP does not launch builds. Adapt the [instructions example](examples/AGENTS.md.example) manually if needed.

## One map, two tasks

Use the [seven-column task map](examples/task-compass.md) as the only routing source. Remove all `[routes]` tables from older settings after transferring their values.

The sample importer and validator share a change area. The exporter is separate. Compare rows 1 and 2, then 1 and 3:

```sh
python -m pipeline.compass docs/examples/task-compass.md --left 1 --right 2
python -m pipeline.compass docs/examples/task-compass.md --left 1 --right 3
```

Use exactly `Task domain`, `Required`, `Main Implementation area`, `Tags`, `Paths`, `Depends` and `Resources`. The last four cells use comma-separated values. Escape literal pipes. The comparison checks tags only; blank tags are unresolved. Matching tags mean WAIT for ordinary claims. When comparing already isolated writers, add `--isolated` to `python -m pipeline.compass`: REVIEW_OVERLAP flags a landing review, not a dependency. This does not verify isolation or reserve resources. No comparison grants write permission.

```sh
python -m pipeline --project PATH workspace experiment --estimate-gib 130 --reserved-gib 20
python -m pipeline --project PATH claim task1 --domains "Record import" --paths src/Import --resources build
python -m pipeline --project PATH audit task1 --run RUN_ID
python -m pipeline --project PATH release task1 --run RUN_ID
```

Use the returned `run` for both commands. Set repository-relative `Paths`, `Depends` (other domain names) and `Resources` (lowercase identifiers) in the task map. Replace example mappings before claiming work. Dependencies add tags, required reading and resources, not write access. Name each writable domain explicitly. Keep one Git owner. `audit` compares the recorded Git base with staged, working and untracked nonignored files across the root. It cannot attribute changes to workers. Review unexpected changes and missing outputs before handoff. A non-Git directory has no audit. Release is an explicit cleanup action, not approval. Preserve the run ID and checkout across interruptions.

Claims are cooperative. In Git, the common `seap-resources.db` enforces resource and task limits. Standard claims also share path and tag conflicts across trees. For isolated board writers, run `claim TASK --isolated` with the usual domain and path arguments from each named linked worktree. A primary or detached checkout is not eligible. Two isolated claims may overlap paths and tags on different branches, never the same worktree, owner or exclusive slot. Use consistent names for build and runtime. Each isolated claim counts against `max_parallel_tasks`; ordinary claims retain the single-writer cap when `parallel_writes` is off. The lowest active limit wins. Do not mix modes on one writing chain. Each tree needs its own settings and `.seap/state/claims.db` receipts for audit and release.

**Before upgrading:** Before enabling this version, stop all writers and pause new claims in the main checkout and every linked worktree. Use the old version and each original checkout and run ID to release all active claims, including ones with no named resources. Confirm there are no active local claims or shared resource slots, then switch every checkout to the new version before resuming. Do not mix versions or delete claim databases to migrate or resolve contention. Use the same canonical names and stop all writers before uninstall. Stop before scope expansion. Keep build outputs and runtime instances separate. Independent clones and machine-wide resources need external coordination. Do not enable parallel writes without project policy approval.

For a new writing card, `workspace ordinary` recommends an isolated worktree, never the shared checkout. `workspace assigned` returns WAIT: the disk probe cannot attest to ownership. Before reusing a tree verify the live chain, previous writer's release, assigned branch and exact commit/tree separately. Read-only inspections need no extra tree. These decisions are advisory, not allocation. The landing owner resolves conflicts and revalidates changes. Count linked trees, check the actual destination with `--volume PATH`, estimate LFS, binaries, intermediates and cache, include concurrent reservations and recheck before allocation. An unknown estimate for writing means wait. No automatic creation, archive or removal. Name the cleanup owner and preserve unmerged work.

## Review and verification

`python -m pipeline --project PATH batch --tasks a b --ready a --elapsed 125` evaluates a supplied event snapshot. The coordinator records the first ready event and updates elapsed seconds. WAIT holds pending work; REPLAN requires proving independence before splitting. FREEZE recommends creating a clean immutable candidate, not permission to build. Use separate [handoffs](handoff.md) and only compatible targets. Project settings are mandatory for batch, claim, pin and verification.

**From working changes to a candidate.** Suppose cards A and B share a contract. Each author reports readiness on their own card. The coordinator waits for both, stops writers, compares the declared group with the staged, unstaged and untracked inventory, and excludes unrelated WIP. An unstaged review gives feedback, not formal approval. Only the designated Git owner, with explicit project authority, snapshots the selected changes and checks the actual post-hook commit and tree against the intended tree. Without that authority stop here and name the owner; never silently stage someone else's work. On the frozen pair review A, B and their interaction from the base; only then build once for the compatible target. QA checks A, B and their interaction on that artifact. A replacement pair returns to review, even if one task already passed alone.

## Check the evidence

1. Adapt the [plan](examples/plan.json) outside the checkout. Record the full commit and tree, runtime identifier (`engine`), build `target`, checks per task and distinct interaction checks. If your tree contains an integration-specific project descriptor, check the [adapter requirements](install.md#optional-integrations) first. Additional identity fields may be mandatory. For documentation-only changes, use independent review instead of the code gate.
2. Stop writers. Run `python -m pipeline --project PATH pin PLAN.json` on the clean candidate. Review the complete diff. Store the approved plan and fingerprint independently of the report writer. The fingerprint binds the plan, Git pair, toolkit and effective settings.
3. Adapt the [report](examples/report.json). Replace the synthetic plan hashes with the approved fingerprint. Observe the runtime, target and artifact SHA-256 from the build, then independently identify the artifact loaded for QA. Do not copy expected values as observations. Keep logs, environment and failed attempts in the [handoff](handoff.md). List blocking runtime failures in `incidents` or use `[]` if none. A correctly identified failed build needs no artifact or QA. A confirmed failure still counts when other results are incomplete.
4. Run `python -m pipeline --project PATH verify --plan PLAN.json --report REPORT.json --approved-pin RECORDED_PIN`. Supply the independently recorded fingerprint. A new candidate, plan, configuration or toolkit requires fresh approval and evidence.

In the example, `Import` and `Export` both pass, but `ImportThenExport` is missing. The outcome is **NOT RUN**, not **PASS**. Observed failures yield **FAIL** and mismatched prerequisites yield **BLOCKED**. Invalid inputs or a dirty checkout are command errors. Only complete, consistent passing evidence returns zero.

The verifier checks consistency. It cannot authenticate reviewers, observe execution or prevent concurrent writes. Never merge on the exit code alone.
