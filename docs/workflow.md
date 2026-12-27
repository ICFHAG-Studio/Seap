# Project workflow

## Before starting a group

1. List the registered worktrees. Confirm the assigned Git root, branch and owner for every participating checkout, including the candidate checkout if separate. Verify the settings in **each** root before claiming work or forming a group: ignored, untracked `.seap/` files do not follow a branch into a linked worktree. The primary checkout's settings do not apply to other roots.
2. Get the approved `seap.toml` and `features.toml` for each root from the project owner or a project-controlled source. Check language, workspace limits, batch limits and feature switches against policy. `init` seeds toolkit defaults, not project policy; do not use it to replicate an approved configuration.
3. Where local settings are missing, verify the assigned root and check both paths for redirects as described below before provisioning. With the owner's approval and writers paused, create only the missing TOML files from the approved pair using a copy method that fails if a destination exists. Compare existing files without changing them; stop on a mismatch or unexpected path and ask the owner to reconcile it. Do not copy the whole `.seap` directory, installer receipts, `.seap/state/`, claim databases or shared resource state. If the project tracks its settings, verify the checked-out files instead. Check that intended local files stay ignored; do not stage them.

### Read-only preflight example

From the SEAP checkout in a POSIX shell, set `ROOT` to the absolute path of the assigned Git root and `APPROVED` to the absolute directory containing its approved TOML pair. Repeat for every participating root. Run these stages separately; do not proceed past a failed check.

**1. Verify the assignment.** Inspect the Git output before opening any settings:

```sh
git -C "$ROOT" worktree list --porcelain
git -C "$ROOT" rev-parse --show-toplevel
git -C "$ROOT" branch --show-current
```

Stop unless `ROOT` itself is the assigned top level and matches a registered worktree entry with the assigned branch. A nested directory is not the root even if Git finds the right repository. Stop on a detached checkout, a branch mismatch or a command error.

**2. Check paths without reading file contents.** Starting at the filesystem root, inspect each component of `ROOT/.seap` and `APPROVED` without following links. Then inspect the metadata of `seap.toml` and `features.toml` in both directories. Require real directories and regular files. Stop on any symlink, junction or other redirection, a missing entry, or uncertainty about the path type. Do not follow a redirect to find a usable copy. If approved provisioning is needed, a missing destination may be created only under a checked, nonredirected path; then restart preflight.

**3. Compare approved settings.** Only after both checks pass, compare exact bytes. Both comparisons must exit zero. Stop on a difference or read error; do not overwrite local files to make the check pass.

```sh
cmp "$APPROVED/seap.toml" "$ROOT/.seap/seap.toml" &&
  cmp "$APPROVED/features.toml" "$ROOT/.seap/features.toml"
```

**4. Probe grouping only when allowed.** Check the approved settings: run this synthetic snapshot only when `[features].build_batching` is `true` and `[build].max_batch_tasks` is at least `2`.

```sh
python -B -m pipeline --project "$ROOT" batch --tasks a b --ready a b
```

Expect `{"status": "FREEZE", "pending": []}` and exit zero. Stop on any other result. If policy disallows groups, skip the probe and do not change settings to pass it. If run anyway with batching disabled or capacity below two, the command exits `2`: this rejects the two-task batch, not an otherwise permitted single-task `claim`. Exit `2` can also indicate invalid settings or input; read the error. `FREEZE` here neither attests to readiness nor checks routing, live ownership or resource availability. Check those separately against the project policy and [task map](#one-map-two-tasks).

## Project settings

Run commands from the SEAP checkout. Replace `PATH` with the target project's absolute root. Use the Git root for coordination and verification, not a nested component. For initial project setup, see [installation](install.md#initialize-the-project). Existing files are preserved.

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

New projects start with `parallel_writes = true`. Where project policy permits, non-conflicting standard claims can share a checkout under one Git owner, up to `max_parallel_tasks`. Conflicts in paths, tags or exclusive resources still cause WAIT. Set `parallel_writes = false` for a single standard writer; `init` preserves existing settings, including an explicit `false`. `max_worktrees` is for checkout planning, not claim capacity.

Both claim modes are cooperative reservations, not permission or enforcement against out-of-band writes. In Git, the common `seap-resources.db` enforces resource and task limits. Standard claims also share path and tag conflicts across trees. Independent board writers must not share a writable checkout. For isolated writers, pass `--isolated` to `claim` with the usual domain and path arguments, targeting each assigned named linked worktree. A primary or detached checkout is not eligible. Two isolated claims may overlap paths and tags on different branches; review that overlap when assembling the candidate. They must not share a worktree, owner or exclusive slot. Use consistent names for build and runtime. Each isolated claim counts against `max_parallel_tasks`. The lowest active limit wins. Do not mix modes on one writing chain. Each tree uses its own settings, and `claim` creates local `.seap/state/claims.db` receipts for audit and release in the original root.

**Before upgrading:** Before enabling this version, stop all writers and pause new claims in the main checkout and every linked worktree. Use the old version and each original checkout and run ID to release all active claims, including ones with no named resources. Confirm there are no active local claims or shared resource slots, then switch every checkout to the new version before resuming. Do not mix versions or delete claim databases to migrate or resolve contention. Use the same canonical names and stop all writers before uninstall. Stop before scope expansion. Keep build outputs and runtime instances separate. Independent clones and machine-wide resources need external coordination. Use parallel writes only with project policy approval.

For a new writing card, `workspace ordinary` recommends an isolated worktree, never the shared checkout. `workspace assigned` returns WAIT: the disk probe cannot attest to ownership. Before reusing a tree verify the live chain, previous writer's release, assigned branch and exact commit/tree separately. Read-only inspections need no extra tree. These decisions are advisory, not allocation. The landing owner resolves conflicts and revalidates changes. Count linked trees, check the actual destination with `--volume PATH`, estimate LFS, binaries, intermediates and cache, include concurrent reservations and recheck before allocation. An unknown estimate for writing means wait. No automatic creation, archive or removal. Name the cleanup owner and preserve unmerged work.

## Review and verification

`python -m pipeline --project PATH batch --tasks a b --ready a --elapsed 125` evaluates a supplied event snapshot. The coordinator records the first ready event and updates elapsed seconds. WAIT holds pending work; REPLAN requires proving independence before splitting. FREEZE recommends creating a clean immutable candidate, not permission to build. Use separate [handoffs](handoff.md) and only compatible targets. Project settings are mandatory for batch, claim, pin and verification.

**From working changes to a candidate.** Suppose cards A and B share a contract. Each author reports readiness on their own card. The coordinator waits for both, stops writers, compares the declared group with the staged, unstaged and untracked inventory, and excludes unrelated WIP. An unstaged review gives feedback, not formal approval. Only the designated Git owner, with explicit project authority, snapshots the selected changes and checks the actual post-hook commit and tree against the intended tree. Without that authority stop here and name the owner; never silently stage someone else's work. On the frozen pair review A, B and their interaction from the base; only then build once for the compatible target. QA checks A, B and their interaction on that artifact. A replacement pair returns to review, even if one task already passed alone.

**Group handoff.** Record one frozen commit/tree pair for the group; SEAP does not require one commit per task. Keep each task's scope, readiness and checks traceable to that same pair. In the [handoff](handoff.md), record the base, group members, pair, per-task and interaction evidence, missing checks and next owner. Review and any required QA use the same pair; landing remains a separate, authorized action after the gates.

## Check the evidence

1. Adapt the [plan](examples/plan.json) outside the checkout. Record the full commit and tree, runtime identifier (`engine`), build `target`, checks per task and distinct interaction checks. If your tree contains an integration-specific project descriptor, check the [adapter requirements](install.md#optional-integrations) first. Additional identity fields may be mandatory. For documentation-only changes, use independent review instead of the code gate.
2. Stop writers. Run `python -m pipeline --project PATH pin PLAN.json` on the clean candidate. Review the complete diff. Store the approved plan and fingerprint independently of the report writer. The fingerprint binds the plan, Git pair, toolkit and effective settings.
3. Adapt the [report](examples/report.json). Replace the synthetic plan hashes with the approved fingerprint. Observe the runtime, target and artifact SHA-256 from the build, then independently identify the artifact loaded for QA. Do not copy expected values as observations. Keep logs, environment and failed attempts in the [handoff](handoff.md). List blocking runtime failures in `incidents` or use `[]` if none. A correctly identified failed build needs no artifact or QA. A confirmed failure still counts when other results are incomplete.
4. Run `python -m pipeline --project PATH verify --plan PLAN.json --report REPORT.json --approved-pin RECORDED_PIN`. Supply the independently recorded fingerprint. A new candidate, plan, configuration or toolkit requires fresh approval and evidence.

In the example, `Import` and `Export` both pass, but `ImportThenExport` is missing. The outcome is **NOT RUN**, not **PASS**. Observed failures yield **FAIL** and mismatched prerequisites yield **BLOCKED**. Invalid inputs or a dirty checkout are command errors. Only complete, consistent passing evidence returns zero.

The verifier checks consistency. It cannot authenticate reviewers, observe execution or prevent concurrent writes. Never merge on the exit code alone.

## Preserve a reusable lesson

Keep project settings, receipts, reports and session history in their approved local locations. Extract only a verified, project-neutral rule and why it matters, backed by a synthetic example if useful. Remove private paths, names, task IDs, logs and project data. With separate approval to share, submit the sanitized lesson as a reviewed change to the owning SEAP guide, skill source or regression test; do not edit installed skills as a way to publish it. The optional [local workflow review](../pipeline/defaults/README.md#featurestoml) is off by default and advisory. Neither local review nor permission to learn locally authorizes automatic edits, upload or sharing.
