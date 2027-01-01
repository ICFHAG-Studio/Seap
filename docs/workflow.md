# Project workflow

## Before starting a group

1. List the registered worktrees. Confirm the assigned Git root, branch and owner for every participating checkout, including the candidate checkout if separate. Verify the settings and [workflow providers](#workflow-providers) in **each** root before claiming work or forming a group: ignored, untracked `.seap/` files do not follow a branch into a linked worktree. The primary checkout's settings do not apply to other roots.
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
  .seap/providers.toml   Optional workflow provider overrides
  docs/task-compass.md   Domains, required reading and shared change areas
```

The [defaults](../pipeline/defaults) seed new projects. Edit the project copy, not a linked toolkit. Under `[language]`, `conversation` and `tasks` default to `en` and can be changed independently. Under `[build]`, `batch_wait_seconds` limits group formation; `timeout_seconds` is a deadline for the external build runner to enforce. SEAP does not launch builds. Adapt the [instructions example](examples/AGENTS.md.example) manually if needed.

## Workflow providers

Before claiming work or forming a group, inspect provider selection in **each** participating Git root, including a separate candidate checkout. The optional `.seap/providers.toml` belongs to that root; an ignored local copy does not follow the branch into another worktree. It is separate from `seap.toml` and `features.toml`.

Providers resolve per area: [toolkit defaults](../pipeline/defaults/providers.toml) first, then the explicitly selected harness defaults, then the project's `[providers]` overrides. Omitted keys inherit from the preceding layers. Select the harness with a top-level `harness` setting or `--harness`; if both are supplied, they must agree. With no harness selected, skip the harness layer. The only supported harness is `hermes`. The only provider values are `seap` and `native`: no `auto`, host discovery or fallback when a selected route is blocked.

| Area              | With `seap` (toolkit default)                                         |
| ----------------- | --------------------------------------------------------------------- |
| `task_management` | `MANUAL`: track scope, readiness and evidence in an issue or handoff. |
| `delegation`      | `MANUAL`: hand off to a named owner; SEAP does not dispatch workers.  |
| `workspace`       | `AVAILABLE`: plan workspaces and reserve slots with `claim`.          |
| `verification`    | `AVAILABLE`: pin the candidate and verify the recorded evidence.      |

The [Hermes defaults](../integrations/hermes/providers.toml) select `native` for task management and delegation. SEAP reports every `native` route as `BLOCKED`; its suggested action is not proof of an installed adapter, live access or authority. Confirm those separately in the host. `AVAILABLE` identifies a SEAP route, not a guarantee that its prerequisites are met.

### Read-only provider preflight

Run from an approved SEAP controller checkout that supports `providers`, with Python 3.11 or newer. Set `ROOT` to the verified absolute project root as in the [preflight example](#read-only-preflight-example). Without installing or initializing anything, inspect the JSON output for each area's `value`, `source`, `status` and `action`.

**Without a harness** (omit the flag and leave the top-level `harness` unset in `.seap/providers.toml`):

```sh
python -B -m pipeline --project "$ROOT" providers
python -B -m pipeline --project "$ROOT" providers --check delegation
```

**With the Hermes harness** (put `--harness hermes` before the subcommand):

```sh
python -B -m pipeline --project "$ROOT" --harness hermes providers --check delegation
python -B -m pipeline --project "$ROOT" --harness hermes providers --check task_management
```

For example, if the project file sets only `task_management = "seap"` in `[providers]` and leaves `harness` unset, the delegation check returns `0` (`seap`, `MANUAL`) without the flag and `1` (`native`, `BLOCKED`) with it. Task management stays `seap` / `MANUAL` and its own check returns `0` with either selection. Omitting the flag does not disable a harness set in the project file.

`providers --check AREA` reports all four areas but returns `0` for `MANUAL` or `AVAILABLE` in the named area, `1` for `BLOCKED`, and `2` for invalid arguments, configuration or paths. Without `--check`, a valid report returns `0` even if it contains blocked areas. On `1`, read the suggested action and do not substitute a route implicitly. On `2`, read the error and resolve it with the project owner before proceeding.

For manual work in direct chat without a board, this partial `.seap/providers.toml` overrides just the two Hermes selections; workspace and verification still inherit `seap`:

```toml
harness = "hermes"

[providers]
task_management = "seap"
delegation = "seap"
```

After the approved change, rerun the preflight. With this file, both `--check task_management` and `--check delegation` return `0` with `MANUAL` for the selected area. Record the task and the named owner's next action in the [handoff](handoff.md).

### Change providers safely

With the owner's approval, stop writers and pause new claims in all participating roots. Use `audit` and then `release` for each active SEAP claim in its original root with its original run ID. For managed resources, follow the [FIFO drain and exit-proof procedure](#enable-and-drain-a-resource-fifo) before changing the route. Review unexpected changes before release and confirm all claims and resource slots have been released. Existing receipts can still be audited and released if the provider configuration is invalid; do not delete state to clear them. Apply the approved settings, rerun the preflight in each root, and resume only when the intended routes are confirmed. This is a coordinated change, not live enforcement against other writers or host actions.

`pin` binds the effective provider snapshot (version, selected harness and all four values). Changing the harness or any effective value requires a fresh pin, approval and evidence. Comments or overrides that leave the snapshot unchanged do not change the provider portion of the pin.

<a name="one-map-two-tasks"></a>

## Reserve files and shared resources

Use the [seven-column task map](examples/task-compass.md) as the only routing source. Remove all `[routes]` tables from older settings after transferring their values.

From the SEAP checkout, run these read-only comparisons. Rows 1 and 2 (import and export) return `NO_TAG_CONFLICT` with exit `0`. Rows 1 and 3 (import and validation) share the `import` tag and return `WAIT` with exit `1`:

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

Use the returned `run` for both commands. Set repository-relative `Paths`, `Depends` (other domain names) and `Resources` (lowercase identifiers) in the task map. Replace example mappings before claiming work. Dependencies add tags, required reading and resources, not write access. Name each writable domain explicitly. Keep one Git owner. `audit` compares the recorded Git base with staged, working and untracked nonignored files across the root. It cannot attribute changes to workers. Review unexpected changes and missing outputs before handoff. A non-Git directory has no audit. Release explicitly ends a reservation; it is not approval. Preserve the run ID and checkout across interruptions.

New projects start with `parallel_writes = true`. Where project policy permits, non-conflicting standard claims can share a checkout under one Git owner, up to `max_parallel_tasks`. Conflicts in paths, tags or exclusive resources still cause WAIT. Set `parallel_writes = false` for a single standard writer; `init` preserves existing settings, including an explicit `false`. `max_worktrees` is for checkout planning, not claim capacity.

Both claim modes are cooperative reservations, not permission or enforcement against out-of-band writes. In Git, the common `seap-resources.db` enforces resource and task limits. Standard claims also share path and tag conflicts across trees. Independent board writers must not share a writable checkout. For isolated writers, pass `--isolated` to `claim` with the usual domain and path arguments, targeting each assigned named linked worktree. A primary or detached checkout is not eligible. Two isolated claims may overlap paths and tags on different branches; review that overlap when assembling the candidate. They must not share a worktree, owner or exclusive slot. Use consistent names for build and runtime. Each isolated claim counts against `max_parallel_tasks`. The lowest active limit wins. Do not mix modes on one writing chain. Each tree uses its own settings, and `claim` creates local `.seap/state/claims.db` receipts for audit and release in the original root.

**Before upgrading:** Before enabling this version, stop all writers and pause new claims in the main checkout and every linked worktree. Use the old version and each original checkout and run ID to release all active claims, including ones with no named resources. Confirm there are no active local claims or shared resource slots, then switch every checkout to the new version before resuming. Do not mix versions or delete claim databases to migrate or resolve contention. Use the same canonical names and stop all writers before uninstall. Stop before scope expansion. Keep build outputs and runtime instances separate. Independent clones and machine-wide resources need external coordination. Use parallel writes only with project policy approval.

For a new writing card, `workspace ordinary` recommends an isolated worktree, never the shared checkout. `workspace assigned` returns WAIT: the disk probe cannot attest to ownership. Before reusing a tree verify the live chain, previous writer's release, assigned branch and exact commit/tree separately. Read-only inspections need no extra tree. These decisions are advisory: `workspace` does not allocate, archive or remove worktrees. Count linked trees, check the actual destination with `--volume PATH`, estimate LFS, binaries, intermediates and cache, include concurrent reservations and recheck before allocation. An unknown estimate for writing means wait. Preserve unmerged work and name one [Landing](#landing) owner.

## What to do when a task is waiting or needs a retry

Before pausing or retrying a task, record the check still outstanding, why it cannot proceed and what would unblock it. Run `next_step` from a trusted SEAP checkout to see who should act next. The command does not change the board.

Keep one JSON record per run in a private evidence directory. For example, save the following as `current.json`; pass its absolute path if you saved it outside the checkout:

```json
{
  "identity": {
    "project": "app",
    "board": "team",
    "task": "job",
    "run": "7",
    "workspace": "checkout",
    "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "tree": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "remaining_check": "cancel"
  },
  "criteria": { "build": "PASS", "cancel": "NOT RUN" },
  "cause": "resource",
  "condition": "slot released",
  "method": "desktop",
  "mode": "AGENT_DRIVEN",
  "missing": [],
  "evidence": "report-7"
}
```

```sh
python -B -m pipeline.next_step current.json --hermes worker
```

On subsequent runs, pass the earlier records in order, oldest first: `--history first.json second.json`. Check that the records match the task, candidate commit and tree, claim, test method, resource release and any decisions. Use stable check IDs and references that do not expose private data. Keep `FAIL`, `BLOCKED` and `NOT RUN` results. If the commit or tree changes, recheck every criterion; if the scope changes, get approval for the new scope. Do not retry just because earlier records are missing, or count a process start as a completed check.

- Use `work`, `defect` or `evidence` for execution, correction or verification. HANDOFF is not a verdict. Complete independent authorized checks first.
- Use `resource`, `quota`, `dependency`, `design`, `fixture` or `environment` for technical waits. Check actual dependency links. If the cause is unclear, use `unknown` and ask the coordinator. Change the approach before retrying the same blocked check.
- Use `fixture` when QA needs a test setup. The coordinator can assign it without asking the user if it preserves the approved result, candidate, plan and criteria, fits the permitted resources, budget and access, and adds no material risk. A method need not be listed by name. Honor explicit limits, including restrictions on who can use a tool.
- Use `authority` for a decision reserved for the user or a change to those limits. State which limit, why an allowed alternative will not work and exactly what approval is needed. For example, QA may run an isolated test on its own process but cannot grant itself access to another team's environment. Reuse an existing decision only within its scope.

### Choose the Hermes mode

For technical waits on an enrolled board, use the [local worker plugin](../integrations/hermes/coordination/README.md#local-worker-plugin). It selects the mode from the enrollment and live claim. The checkout that reproduces an old verification pin does not select the routing code. The following flags are for preview only.

- `--hermes managed`: send the authenticated order to the enrolled controller. It calls `integrations.hermes.coordination.routing.park_checkpoint(host, reference, event, history)` with the outstanding check ID as the topic. Follow the [bridge guide](../integrations/hermes/coordination/README.md). Do not switch paths or release a managed wait directly on the board.
- `--hermes unsupported`: for goal mode, review runs or unknown support, record the missing prerequisite and deliver the request manually.
- `--hermes worker`: only an authorized worker can pause its own run claimed from `ready`. Confirm delivery, account for resources and recheck policy, task and run. Use the returned `kanban_schedule` arguments without a timer. Confirm `scheduled` on the board. Scheduling neither notifies the recipient nor resumes work.

### Technical wait receipt

If the preview returns `handoff.request`, send that exact request and the question to the named recipient. For a missing fixture, the coordinator arranges setup and QA verifies the result. A comment on a dependent epic cannot wake its owner. Never turn `KEEP_HOLD` into `kanban_block`, including `capability` or `needs_input`.

In worker mode, repeat the command with `--worker-observation PATH`. Save these fields in a private JSON file:

| Field                                                                                                                            | Required observation                                                                                                                                     |
| -------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `identity`                                                                                                                       | Exact checkpoint identity.                                                                                                                               |
| `running`, `ready_origin`, `non_goal`, `policy_allows`, `schedule_available`, `resources_accounted`, `worker_owned`, `unmanaged` | Each must be `true` on the live host.                                                                                                                    |
| `receipt`                                                                                                                        | Object with the exact `request`, `accepted: true`, a nonempty `reference` to the acknowledgement and `channel` set to `direct_ack` or `independent_run`. |
| `receipt.task` and top-level `parents`                                                                                           | For `independent_run`, give the accepting task ID and map every task in its prerequisite chain to its parent IDs. Use `[]` for roots.                    |

Confirm a direct reply came from the recipient outside the blocked chain. For a separate run, check that it accepted the request. The preview rejects incomplete graphs, cycles and downstream recipients. It checks consistency, not authenticity: the caller must verify the source, current graph and permissions.

In this record, `method` describes the setup (for example, `desktop`), and `mode` says how the check runs (for example, `AGENT_DRIVEN`). The [acceptance planner](handoff.md#choose-how-to-run-each-check) uses a separate format.

Installing role instructions does not enforce this procedure. Check that the worker followed it and that the host recorded the expected event. The toolkit does not poll the board.

## Stage the coordination rollout

These interfaces can be exercised locally; their presence does not establish live host support. Keep the existing manual workflow unless the project owner approves the next stage and its recovery path.

For Hermes-specific prerequisites and recovery, see the [opt-in coordination bridge](../integrations/hermes/coordination/README.md). Selecting the Hermes harness does not enable the bridge.

1. **Manual baseline.** Verify settings, providers, claims and evidence on the assigned roots. Keep one Git and landing owner. Use the [acceptance preflight planner](handoff.md#plan-verification-and-preflight-acceptance-checks) to identify missing prerequisites, not to grant authority or replace evidence.
2. **Event-driven waits.** Exercise preview and a disposable host first. Enable live delivery or resume only for an explicitly selected, independently verified adapter that meets the contract below. An unsupported or unreachable host stays blocked: preserve state and make an explicit handoff to the owner. Do not switch providers, reroute to a human, clear a hold or launch work as a fallback.
3. **Managed resources.** After draining claims and aligning controller versions, explicitly opt in a selected canonical resource with its first applied request. Exercise FIFO, cancellation, exit and audit, then event recovery. An outbox event can wake a verified consumer; it cannot grant a claim or resume authority. Keep consumption manual if there is no verified event adapter.

Neither interface runs a scheduler, polls while idle, discovers hosts, makes model calls or bridges automatically to the other. Invoke it for a relevant authenticated event, or a deliberately bounded recovery wake-up. Do not loop on local `pending`, `events` or `ready` output.

To pause the wait stage, stop admitting new holds and initiating deliveries or transitions. Reconcile in-flight operation keys with the same host, including keys on retired holds, before handing control back. Keep the local database and host receipts together; if the host is unavailable, leave the affected work blocked and name the recovery owner.

### Host trust and the wait lifecycle

[`pipeline.coordination`](../pipeline/coordination.py) stores waits and operation keys in a dedicated SQLite file, one per coordination domain, shared by its authorized controllers. Protect that file, its parent, the event inputs and the host's durable receipts. The database is local history, not live host authority. The adapter authenticates events, canonicalizes identity and checks current policy and provenance; a JSON principal or role label is not authentication. `--host MODULE:FACTORY` imports and runs Python code in the controller process. Use only a reviewed, explicitly selected no-argument factory from a trusted import path, never a value derived from an event. No provider selection implies this capability.

1. On a trusted hold event, `park` then `deliver` the exact reference. A hold binds project, board, task, run, workspace, commit, tree and remaining check (plus epic when used). Use a distinct lineage for concurrent holds and a higher version for re-parking or a changed binding. Do not recycle lineages. Dependency and coordination waits route to `orchestrator`, design to `architect`, evidence to `qa_engineer`, infrastructure to `dev_ops`, and only `operator_choice` to `human`. Delivery does not clear the wait; retry only on a relevant observation or bounded recovery, using the stored idempotency key and durable readback.
2. Ingest the hold before `answer`. The first authorized explicit answer must use an allowed choice, immutable source provenance and the exact hold/version. Keep answer event IDs stable per project and board; replay of identical content is `DUPLICATE`, not another answer. Missing or stale holds do not bank answers for future work. Separately, `record-decision` accepts an authorized, expiring resolution for a policy-bound topic and scope (project, optionally epic, then board/task, commit/tree and run as applicable). `revoke-decision` takes the recorded `id` and revoking `source`. Reuse requires a matching scope and choice and current authorization on both original scope and target. An explicit answer takes precedence; conflicting applicable decisions block automatic selection. Reuse is not standing permission or a waiver of the pinned check.
3. On an answer, decision or readiness event, call `resume` for affected holds. It requires the exact fresh host identity, the sole unresolved hold, eligibility, no other blockers and no queued or active execution. A bounded, synchronous, non-reentrant host operation must atomically compare the current revision and recheck authority, choice and expiry while applying the answer and transition for that key. Host operations must deduplicate effects, not just replies. Fence any uncommitted transition on timeout or controller death; no delayed apply after losing authorization. Durable readback must distinguish definitely no effect from unknown or in-flight work.
4. Check receipts and run observations using the same host and stored key. `PENDING` (`AWAITING_RECEIPT`) means the transition is not yet confirmed. In this API, `LANDED` (`AWAITING_RUN`) confirms the host transition but not a new run; it is unrelated to the `land` command. `RESUMED` requires a `STARTED` observation for a distinct run caused by that transition, with the same pinned identity and remaining check. This is not QA or integration approval. On cancellation, use `retire` for the exact wait reference. Check unresolved resume receipts even for retired or superseded waits. Stop if receipts are missing or go backward, or if the identity changes. Do not delete the database, replay the operation blindly or invent a replacement run. `status` and `pending` inspect only local observations.

### Exercise wait commands in scratch

Run from the SEAP checkout with Python 3.11+ in a POSIX shell. Set `SCRATCH` to an absolute, fresh private directory outside the checkout. This example uses the single-controller [test fixture](../tests/test_coordination_host.py), which simulates host state and a later run. It does not authenticate real sources or test a live adapter. Never load it on real coordination state.

Save this synthetic event as `park.json` in `SCRATCH`:

```json
{
  "ref": {
    "project": "demo",
    "board": "fixture",
    "task": "T",
    "hold": "review",
    "version": 1
  },
  "identity": {
    "project": "demo",
    "board": "fixture",
    "task": "T",
    "run": "original",
    "workspace": "scratch",
    "commit": "fixture-commit",
    "tree": "fixture-tree",
    "remaining_check": "round-trip"
  },
  "reason": "evidence",
  "topic": "fixture-check",
  "choices": ["standard"]
}
```

Preview first. Expect `PREVIEW` with owner `qa_engineer`, then empty `delivery` and `resume` lists and no database created. Global `--db`, `--apply` and `--host` precede the command. `status`, `retire`, `deliver` and `resume` take just the reference JSON, not the whole wait.

```sh
python -B -m pipeline.coordination --db "$SCRATCH/waits.db" park "$SCRATCH/park.json"
python -B -m pipeline.coordination --db "$SCRATCH/waits.db" pending
```

Save this fixture setup as `seed_wait.py` in `SCRATCH`. Run the remaining wait commands in a disposable shell so the test import path is not retained.

```python
import json
import sys
from pathlib import Path

scratch = Path(sys.argv[1])
wait = json.loads((scratch / "park.json").read_text(encoding="utf-8"))
ref = wait["ref"]
answer = {
    "event": "answer-1",
    "ref": ref,
    "source": {"principal": "qa_engineer", "reference": "signed:test-only"},
    "choice": "standard",
}
host = {
    "token": "revision-1",
    "identity": dict(wait["identity"], epic=None),
    "holds": [ref],
    "eligible": True,
    "blocked": False,
    "active": False,
    "deliveries": {},
    "receipts": {},
    "landed_answers": [],
}
for name, payload in {"ref": ref, "answer": answer, "host": host}.items():
    with (scratch / f"{name}.json").open("x", encoding="utf-8") as stream:
        json.dump(payload, stream)
```

```sh
python -B "$SCRATCH/seed_wait.py" "$SCRATCH"
export PYTHONPATH="$(python -B -c 'from pathlib import Path; print(Path("tests").resolve())')"
export COORDINATION_TEST_HOST="$SCRATCH/host.json"
```

Run one command at a time. Expect `PARKED`, `DELIVERED`, `ANSWERED`, `RESUMED`, then `state: "resumed"`, `receipt: "STARTED"` and `actual.run: "later"`. Park and retire ingest trusted events without loading a host; the other mutations require the explicit factory. The CLI exits `0` for a returned outcome (even `DENIED`, `STALE` or an unconfirmed transition) and `2` for command errors. Read the JSON status. If uncertain, inspect local status and reconcile the exact key with the same host, not a replacement factory.

```sh
python -B -m pipeline.coordination --db "$SCRATCH/waits.db" --apply park "$SCRATCH/park.json"
python -B -m pipeline.coordination --db "$SCRATCH/waits.db" --apply --host test_coordination_host:host_factory deliver "$SCRATCH/ref.json"
python -B -m pipeline.coordination --db "$SCRATCH/waits.db" --apply --host test_coordination_host:host_factory answer "$SCRATCH/answer.json"
python -B -m pipeline.coordination --db "$SCRATCH/waits.db" --apply --host test_coordination_host:host_factory resume "$SCRATCH/ref.json"
python -B -m pipeline.coordination --db "$SCRATCH/waits.db" status "$SCRATCH/ref.json"
```

### Enable and drain a resource FIFO

The queue uses the Git common `seap-resources.db` across linked worktrees. Independent clones do not share it. It requires file-backed SQLite with on-disk rollback journals and full sync for queue writes and attached claim/release transactions; do not enable WAL for these registries. The **first applied request permanently manages that resource** in this registry. Preview does not opt in. Cancelling or consuming all tickets does not opt out. There is no lease expiry, force release or supported reset/downgrade to an older controller that ignores tickets.

Before enabling, pause admissions and writers across the main and all linked worktrees. With the original controller, audit and release each active claim (including claims with no resource) in its original root with its original owner and run. Confirm no active local receipts or shared slots; align every controller and verify the `seap` workspace route before resuming. Do not mix queue-aware and older controllers. If a resource was opted in while still held, even an older claim for that now-managed resource needs the managed release procedure below. If an unsupported controller or host cannot release reservations safely, leave them intact and escalate; do not switch routes to bypass them.

Once enabled, tickets are retained and bound to owner, resource and original checkout. FIFO order is the generation of the committed request, not arrival at a notifier. A pending head with a free slot can claim only if the ordinary route, scope and capacity checks also pass; give `claim` one distinct `--queue-ticket` per managed resource, including those added by routing. Claim acquisition consumes the tickets and reserves the resources atomically. Reusing the matching request ID does not issue a new generation. A cancelled or consumed ticket is never reusable for new work.

A claim holding a managed resource must be the only active claim in its checkout: its release audit sees the whole checkout, so even a disjoint claim could block release. Admission waits in either order without consuming a ticket. Disjoint unmanaged claims can still share a checkout under the ordinary rules; compatible work in a different checkout remains subject to the shared limits and slots.

To drain after enabling, pause new requests and claims, cancel pending tickets in their original roots with the matching owner and resource, and let active work stop before auditing and releasing with a queue-aware controller. A consumed ticket cannot be cancelled. Confirm no live users, claims, slots or pending tickets before a coordinated change. Keep the registry, retained events and release records; an empty queue is still managed. `resource-queue` is gated by the selected workspace provider; `audit` and `release` remain available for existing receipts when provider or project settings are invalid. If configuration blocks queue operations, stop and reconcile it with the project owner rather than bypassing the gate.

### Exercise the resource queue in scratch

From the SEAP checkout with Python 3.11+, Git and a POSIX shell, set `ROOT` to the absolute root of a fresh disposable Git repository with a clean `HEAD`, the default TOML pair, `.seap/state/` ignored, and a task-compass row `assets` with tag `assets`, path `Assets` and resource `build`. Use the default `seap` workspace provider. Do not run the fixture in an active worktree.

Run the preview separately: expect `mode: "preview"`, `state: "absent"` and no database created. Then apply the requests and read the outbox: the first is `pending` with `ready: true`, the second has a higher generation and `ready: false`; expect one `head-ready` event for `demo-1`. Keep the event `id` as the consumer cursor after processing it, separately from the ticket generation.

```sh
python -B -m pipeline --project "$ROOT" resource-queue request build first --ticket demo-1
```

```sh
python -B -m pipeline --project "$ROOT" resource-queue request build first --ticket demo-1 --apply
python -B -m pipeline --project "$ROOT" resource-queue request build second --ticket demo-2 --apply
python -B -m pipeline --project "$ROOT" resource-queue events --after 0 --limit 1
```

Run the first command below separately: the tail is rejected with `WAIT` and exit `2`. Then recheck and claim the head; save the returned `run` as `RUN`. A successful claim is a reservation, not a launch. `events` reads retained observations, not current readiness; a delivered event may already be stale. Check `ready: true` in the matching request preview and confirm the project prerequisites before claiming; the claim revalidates under the write lock.

```sh
python -B -m pipeline --project "$ROOT" claim second --domains assets --paths Assets --queue-ticket demo-2
```

```sh
python -B -m pipeline --project "$ROOT" resource-queue request build first --ticket demo-1
python -B -m pipeline --project "$ROOT" claim first --domains assets --paths Assets --queue-ticket demo-1
```

Before any real managed release, the coordinator must observe that the exact worker and any resource-using child processes have exited, and record that observation in the approved evidence store. `--process-exit` is a reference to that evidence, not a PID probe: CLI validation does not authenticate the reference or stop processes. Do not use a completion message, launch acknowledgement or elapsed time as exit proof. In this no-worker fixture only, the literal below represents a synthetic observation. Set `CURSOR` to the first event's `id`. Audit should exit `0` with no unexpected paths. Release from the original root with the original owner and run; it independently reruns audit, records the exit reference and audit, clears the reservation and emits the next ready head in one transaction. Expect a silent successful release, then an event for `demo-2`. Stop on an unexpected path, stale receipt, missing proof or other error; preserve the slot and investigate rather than editing state to pass audit.

```sh
python -B -m pipeline --project "$ROOT" audit first --run "$RUN"
python -B -m pipeline --project "$ROOT" release first --run "$RUN" --process-exit fixture:no-worker-started
python -B -m pipeline --project "$ROOT" resource-queue events --after "$CURSOR"
```

Cancel the remaining ticket: preview reports the current `pending` state, apply returns `cancelled`. For bounded recovery, `reconcile` previews missing events for current free heads; add `--apply` only after inspection to record them. It never releases a live claim. Both reconcile calls below should report an empty `missing_generations` list. Successful queue calls exit `0`; a blocked workspace provider exits `1`, and invalid input or registry errors exit `2`. Old events remain readable after cancellation; do not dispatch from them.

```sh
python -B -m pipeline --project "$ROOT" resource-queue cancel build second --ticket demo-2
python -B -m pipeline --project "$ROOT" resource-queue cancel build second --ticket demo-2 --apply
python -B -m pipeline --project "$ROOT" resource-queue reconcile
python -B -m pipeline --project "$ROOT" resource-queue reconcile --apply
```

## Review and verification

`python -m pipeline --project PATH batch --tasks a b --ready a --elapsed 125` evaluates a supplied event snapshot. The coordinator records the first ready event and updates elapsed seconds. WAIT holds pending work; REPLAN requires proving independence before splitting. FREEZE recommends creating a clean immutable candidate, not permission to build. Use separate [handoffs](handoff.md) and only compatible targets. Project settings are mandatory for batch, claim, pin and verification.

**From working changes to a candidate.** Suppose cards A and B share a contract. Each author reports readiness on their own card. The coordinator waits for both, stops writers, compares the declared group with the staged, unstaged and untracked inventory, and excludes unrelated WIP. An unstaged review gives feedback, not formal approval. Only the designated Git owner, with explicit project authority, snapshots the selected changes and checks the actual post-hook commit and tree against the intended tree. Without that authority stop here and name the owner; never silently stage someone else's work. On the frozen pair review A, B and their interaction from the base; only then build once for the compatible target. QA checks A, B and their interaction on that artifact. A replacement pair returns to review, even if one task already passed alone.

**Group handoff.** Record one frozen commit/tree pair for the group; SEAP does not require one commit per task. Keep each task's scope, readiness and checks traceable to that same pair. In the [handoff](handoff.md), record the base, group members, pair, per-task and interaction evidence, missing checks and next owner. Review and any required QA use the same pair. After the gates, hand off to the authorized [Landing](#landing) owner.

## Check the evidence

1. Adapt the [plan](examples/plan.json) outside the checkout. Record the full commit and tree, runtime identifier (`engine`), build `target`, checks per task and distinct interaction checks. If your tree contains an integration-specific project descriptor, check the [adapter requirements](install.md#optional-integrations) first. Additional identity fields may be mandatory. For documentation-only changes, use independent review instead of the code gate.
2. Stop writers. Run `python -m pipeline --project PATH pin PLAN.json` on the clean candidate. Review the complete diff. Store the approved plan and fingerprint independently of the report writer. The fingerprint binds the plan, Git pair, toolkit and effective settings.
3. Adapt the [report](examples/report.json). Replace the synthetic plan hashes with the approved fingerprint. Observe the runtime, target and artifact SHA-256 from the build, then independently identify the artifact loaded for QA. Do not copy expected values as observations. Keep logs, environment and failed attempts in the [handoff](handoff.md). List blocking runtime failures in `incidents` or use `[]` if none. A correctly identified failed build needs no artifact or QA. A confirmed failure still counts when other results are incomplete.
4. Run `python -m pipeline --project PATH verify --plan PLAN.json --report REPORT.json --approved-pin RECORDED_PIN`. Supply the independently recorded fingerprint. A new candidate, plan, configuration or toolkit requires fresh approval and evidence.

Use the same harness selection for [preflight](#read-only-provider-preflight), `pin` and `verify`. If no harness was selected, leave it unset in the project file and omit the flag throughout. If you selected Hermes via the CLI, use the same global flag before both subcommands. From the same approved controller checkout, use the preflight `ROOT` and replace `RECORDED_PIN` with the independently recorded fingerprint:

```sh
python -B -m pipeline --project "$ROOT" --harness hermes pin PLAN.json
python -B -m pipeline --project "$ROOT" --harness hermes verify --plan PLAN.json --report REPORT.json --approved-pin RECORDED_PIN
```

In the example, `Import` and `Export` both pass, but `ImportThenExport` is missing. The outcome is **NOT RUN**, not **PASS**. Observed failures yield **FAIL** and mismatched prerequisites yield **BLOCKED**. Invalid inputs or a dirty checkout are command errors. Only complete, consistent passing evidence returns zero.

The verifier checks consistency. It cannot authenticate reviewers, observe execution or prevent concurrent writes. Never merge on the exit code alone.

<a name="landing"></a>

## Fast-forward a verified change and remove its worktree

One authorized owner runs `land` after independent approval. The command fast-forwards the target to the verified commit, runs the approved checks there, saves the approved local evidence and removes the source worktree. Report `land: LANDED` only after confirming the target revision, check results, saved evidence and removal of the worktree. The source branch stays unchanged. `land` does not create a checkout, switch branches, reset, auto-stash or push.

**Choose checks before drafting the request.** Separate already accepted archival evidence from obligations that must be verified on the actual target. For each proposed check, name the target-specific obligation or observed risk, the pass criterion and what a `FAIL` would change in the Landing decision. Do not rerun accepted checks just to reproduce archived evidence. If identity is the only obligation, use only Git ref, index and worktree checks. Retain explicit target-specific checks and all required hook-equivalent checks.

**Qualify the actual invocation before requesting approval.** Verify that the executable named in `argv[0]` meets the pinned controller's executable predicates. Use a trusted executable at a canonical path, with the expected digest and required file properties; a regular file with multiple hard links does not qualify. Verify that the arguments, scripts and dependencies used by that invocation are trusted too. This is preflight for the selected checks, not another test suite.

**Stop on refusal.** Record the reason and correct the condition that caused the refusal before requesting a new decision. Do not resend the unchanged request, reuse prior consent for a refused or changed request, or weaken independent approval. An unchanged, still-authorized request does not need duplicate approval for supported recovery. Preparing the request or a documentation patch does not authorize application or a commit.

Use a separate, approved read-only SEAP controller checkout that supports `land`, with Python 3.11+ and Git on `PATH`. Run from the controller, never from a project worktree or the candidate's own copy of SEAP. Use the same controller distribution, effective source settings and harness selection used for `pin` and `verify`; `land` recomputes the pin and requires the SEAP verification provider and `PASS` evidence, even if the project normally uses a lighter documentation gate. The controller disables Git hooks for its Git calls; any required hook-equivalent validation must be covered by the independently approved checks. Those checks are trusted executable code, not sandboxed; hashing the executable does not authenticate its arguments, scripts or dependencies.

Before approval, verify the clean, named linked source and the clean, named target (primary or another linked worktree) in the same repository. Confirm that the pre-landing target commit is an ancestor of the candidate. Check the approved `.seap/seap.toml` and `.seap/features.toml` in the source, target and primary. Record the actual source and target branches and checkout allocations, the clean candidate pair and the distinct pre-landing target pair.

The authorized owner must keep the exclusive external reservation until the result is confirmed: stop writers and consumers (including children), pause new claims and coordination, and reconcile outstanding holds and resources with their owners. Audit and release claims through their original owners and checkouts.

The command does not release claims or discover processes, hosts, lockers or omitted wait stores. Its lock coordinates only cooperating landing controllers using the same reservation file; proof references are not authentication or enforcement against other writers. Unknown scope, ownership or quiescence means stop.

**Schema 1 request.** Use a UTF-8 JSON object (at most 256 KiB) with exactly the fields below. Duplicate keys are rejected; embed `plan` and `evidence` as objects, not paths. SHA-256 values are nonzero 64-character lowercase hex. Use canonical absolute paths with forward slashes (including on Windows), exact spelling and no redirects or aliases.

- `schema`: integer `1`.
- `authority`: exactly six nonblank strings: `owner`, `authorization`, `target_reservation`, `consumer_release`, `coordination_release`, `preservation_review`. Use independently verified references for the authorization, reservation, releases and preservation review.
- `storage`: existing private evidence directory outside the controller and every project worktree.
- `primary`, `primary_registration`: absolute root of the primary worktree and its observed registration hash.
- `source`: exactly `root`, `branch`, `registration`: the registered linked source, its full `refs/heads/...` name and its observed registration hash.
- `target`: exactly `root`, `branch`, `commit`, `tree`, `registration`: the exact target root, a different full `refs/heads/...` name, its pre-landing pair and its observed registration hash. Full lowercase Git IDs (40 or 64 hex characters) must match the plan's ID width.
- `plan`, `evidence`, `approved_pin`: the [schema 1 verification plan and evidence report](#check-the-evidence) and the independently recorded verification pin. `plan.commit` and `plan.tree` identify the source candidate; include `plan.ue` when required by a tracked Unreal descriptor.
- `wait_stores`: up to 32 distinct absolute paths to relevant external coordination databases; `[]` only when none apply.
- `transcripts`: object mapping up to 64 exact source-relative, ignored transcript paths to objects with exactly `size` (nonnegative integer bytes) and `sha256`; use `{}` if none. Reserved names and sensitive names such as `.env` and private key files are rejected. Review the contents too; a path check is not sanitization.
- `checks`: ordered list of 1–32 objects with exactly `id` (unique nonblank string), `argv` (nonempty array of strings), `sha256` (of `argv[0]`) and `timeout_seconds` (integer 1–3600). `argv[0]` is an absolute executable path (`.exe` on Windows), outside the source and report storage. Apply runs checks without a shell in the actual target. A target-local executable is verified after the fast-forward.
- `disk`: exactly `target_bytes` (positive integer estimate) and `reserved_bytes` (nonnegative integer). Include checkout and check costs and concurrent reservations. The command accounts for report and archive costs and checks the configured free-space floor by volume.

Obtain allocation hashes from the trusted controller's `pipeline.landing.registration(root, git_dir, primary=...)` with `Path` arguments, using the actual absolute Git directory of each root (`git rev-parse --absolute-git-dir` in that worktree). Use `primary=True` for the primary, including when it is the target. The [disposable landing fixture](../tests/test_landing.py) shows the complete request and registration calls; neither a folder name nor a commit identifies a worktree allocation.

Have an independent approver validate the exact request and record the SHA-256 of its **raw bytes** through a trusted channel separate from the request writer. Provision `<storage>/landing-reservation.json` as the single shared reservation file for this project: its JSON object contains exactly `approved_request` (that SHA-256) and the six `authority` fields flattened at the top level with identical values. Do not derive approval from a locally edited request, an exit code, or the reservation file alone. Keep the request, reservation, report and wait stores distinct. Keep probes in approved disposable scratch and requests, logs and other retained outputs in approved private evidence locations; do not leave loose sibling files or directories beside the worktrees. The command does not inventory or retire neighboring paths.

**Preview first.** From that controller, set `TARGET` to the exact absolute target root, `REQUEST` to the approved absolute request path outside all project worktrees, and `APPROVED_REQUEST` to the independently recorded digest. In a POSIX shell:

```sh
python -B -m pipeline --project "$TARGET" land "$REQUEST" --approved-request "$APPROVED_REQUEST"
```

If `--harness hermes` was used for verification, repeat that global flag before `land`. `PREVIEW` (exit `0`) is read-only: no merge, check execution, report creation, archive copy or worktree removal. It does not acquire the apply lock or prove future checks will pass. Inspect the JSON target, source allocation, check IDs and destinations. Only with fresh authority and the reservation held, rerun the same command with `--apply`. `LANDED` exits `0`; `BLOCKED` exits `1` with a reason and may already have changed the target. Do not treat an observed merge or `PREVIEW` as the Landing outcome.

**Preservation within Landing.** The only permitted nontracked source files are the linked `.git` marker, the ignored `.seap/state/claims.db` (required, empty, known rollback-format SQLite schema, no sidecars) and the exact approved ignored transcripts. Unknown files or empty directories, unknown private Git data or commits without durable refs, unexpected paths, changed identities, occupied destinations, live claims, pending tickets or unresolved waits block the operation. Unsupported Git state, including checkout filters on tracked files (such as LFS), submodules or sparse checkouts, also blocks. Never use bare `git worktree remove` as a substitute: even without force it can discard ignored files. After the fast-forward and passing checks, `land` publishes and verifies these paths in the **primary** worktree, even when a linked worktree is the target:

- `.seap/state/claims.<worktree-id>.db`: the retiring source's empty receipt, not the live registry.
- `.seap/state/archive/<worktree-id>/<source-relative-path>`: the approved transcript copies.
- `.seap/state/archive/<worktree-id>/manifest.json`: approved request, candidate and file provenance with sizes and hashes. Journal-owned `.landing-copy/` staging under that archive is not a final destination.

Here `<worktree-id>` is `source.registration`. The paths must be ignored and untracked; the primary live `.seap/state/claims.db` is never overwritten, copied to the archive or used as a migration destination. When primary is the target its live claims are inspected read-only, as are the target receipt and shared registry when present. The owner must account for claims and consumers outside the command's inspected stores too. Only after verified publication does `land` remove the exact source without force and read back the result.

**Retention and recovery.** Keep the request, approval, reservation, `<storage>/land-<worktree-id>.jsonl` journal and primary archives together under local retention policy; the command does not expire or prune them. On interruption preserve the source if still present and inspect the journal and current target before retrying. With the same request bytes, digest, controller, harness and still-valid exclusive reservation, use the same `land` command: preview first, then `--apply` for supported recovery. It can continue a journaled fast-forward observed at the exact clean pair without replaying it, resume proven archive publication or confirm an already retired source. An uncertain or failed check, unverified merge attempt, reused worktree path, damaged report or unowned copy requires operator reconciliation. Do not edit the journal, adopt an archive by matching bytes alone, or reset the target to retry. Record `BLOCKED` and the observed progress in the handoff; it is not a rollback or permission to force removal.

**Recovery compatibility.** Landing records the controller distribution fingerprint validated against the approved pin in the durable intent. Both preview and apply compare the journal with the running distribution before any recovery, including after source retirement and when reading back a completed Landing. A different distribution returns `BLOCKED` without changing the journal, not even to append a `BLOCKED` record. Journals written by older controllers without this provenance also block and require operator reconciliation. Preserve the journal and archives as evidence; do not backfill the fingerprint from the approved pin or use another controller to bypass the check.

## Preserve a reusable lesson

Keep project settings, receipts, reports and session history in their approved local locations. Extract only a verified, project-neutral rule and why it matters, backed by a synthetic example if useful. Remove private paths, names, task IDs, logs and project data. With separate approval to share, submit the sanitized lesson as a reviewed change to the owning SEAP guide, skill source or regression test; do not edit installed skills as a way to publish it. The optional [local workflow review](../pipeline/defaults/README.md#featurestoml) is off by default and advisory. Neither local review nor permission to learn locally authorizes automatic edits, upload or sharing.
