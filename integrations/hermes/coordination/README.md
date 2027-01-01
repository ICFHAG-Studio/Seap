# Hermes coordination bridge

Run one event at a time against a deliberately selected Hermes board. The bridge
uses [Coordination](../../../pipeline/coordination.py) for the wait lifecycle,
[NativeBoard](native.py) for the Hermes operations, and [ResourceWake](resources.py)
for resource conditions. It does not discover boards, configure profiles, dispatch
workers, poll, call models, or open a chat. The existing manual workflow remains
in force until an operator approves the integration and its recovery policy.

## Local worker plugin

![SEAP Flow](../seap-flow/icon.png)

The [vector icon](../seap-flow/icon.svg) adapts SEAP’s First light mark. The three stops represent delivery, waiting and resumption. Keep both files with the plugin. Hermes Desktop 1.1.2 uses catalog artwork rather than reading this local PNG for the catalog tile.

### Choose a coordination mode

Start in `preview`. Your team delivers requests, schedules waits and resumes tasks. To automate those steps, enable Flow execution or use a verified managed controller. Never enroll the same task in both. Reserve `worker` for a launcher that supplies a transition service.

### Register the board and profiles

Keep the operator's `enrollment.json` beside `plugin.yaml` in a private profile plugin directory outside the toolkit. Set these fields:

- `project`, `router`, `hermes`, `database`: approved absolute paths to the three roots and board database file.
- `distribution`: fingerprint of the routing checkout. Review and update it whenever the router changes.
- `board`, `instance`, `file_id`: board slug, unique instance ID that must never be reused, and `[st_dev, st_ino]` for the database.
- `roles`, `profile`: permitted profiles and the profile using this file.
- `capacity`: a positive value for older enrollments, not a queue limit.
- `mode`: start with `preview`.

Review the board policy and test on a disposable board before running `hermes -p ROLE plugins enable seap-flow --no-allow-tool-override`.

### Ask a teammate for help

Team mode requires Hermes 1.1.2 at `d8778557d3`. Use `mode: "team_worker"` for the participating profiles on one private board. Give them the same approved `roles` list and `team` object instead of `local`.

Set `team.worktrees` to the absolute root of project task checkouts, `team.resolver_root` to the dispatcher scratch root and `team.holds` to an operator file with `board`, `instance` and `holds`. Keep the file outside both roots.

Use `evidence_roots` at the top level to restrict file tools for specific evidence tasks. Map each task ID to an existing absolute directory inside its assigned checkout. Normal build logs and system caches do not belong in this map.

After releasing resources, call `seap_flow` with `action=request`, `question`, `condition`, `evidence`, `resources_released=true` and an optional `resolver`. Choose another enrolled specialist. Omit `resolver` only when the orchestrator is enrolled and is not the sender. The board records the assignment and schedules the sender together. Confirm the target and schedule event, then exit.

The recipient verifies the condition and calls `resolve` with `answer`, `evidence` and `verified=true`. A reply resumes work, not approval. If delivery fails, keep the gate closed and reconcile with the coordinator.

### Enroll a local QA run

`after_run` requires the reviewed Hermes 1.1.2 sources (`d8778557d3`). The reviewed 1.1.1 dispatcher omits the assignee from `claimed`; use an exact `run` if known before registration, otherwise coordinate manually.

**Before enabling execution**, check `hermes -p ROLE config get plugins.isolation` for both QA and the resolver. Both require `plugins.isolation: in_process`: Flow verifies that the tool runs in the worker’s own process. A separate plugin host has a different PID. If either profile requires `host` or the actual process is uncertain, keep manual coordination. Do not relax profile isolation to pass this check. `plugins doctor --ci` checks discovery and registration, not worker identity or readiness to execute.

The profile installer does not copy the plugin. With affected workers stopped, copy the reviewed `integrations/hermes/seap-flow` directory into each participating profile’s `plugins` directory. Back up existing files and keep enrollment private. Start with `mode: "preview"` and run `hermes -p ROLE plugins doctor --ci seap-flow` for both roles. Preview registers no veto.

For local execution use `mode: "local_worker"` **instead of** `worker` in both files. Set `roles` to `qa_engineer` and the resolver, and change only `profile` between copies. Use the same `local` object:

- Bind `task`, `project_id`, `kind`, `branch`, `epic`, `remaining_check` and `condition` to the actual QA assignment and check. Use exactly one selector: `run` for an already known run, or `after_run` for the last closed run of this task before dispatch. The latter selects only the first subsequent run of this task, even if unrelated tasks run in between. A missed attempt consumes the authorization. Never guess a run ID. If history is missing, coordinate manually.
- Set `assigned` and `candidate` to objects containing absolute `path`, full `commit` and `tree`. Use `evidence_only: true` for a separate candidate. Set `review` to the direct reviewer’s `task`, `run`, `profile`, absolute `plan` path and approved `pin`.
- If another SEAP version approved the plan, set `local.review.controller` to an object with its absolute `path` and reviewed `distribution` fingerprint. Use a separate source-only snapshot outside the project, router and scratch workspace. Flow checks the fingerprint before and after running the verification CLI in isolation. A mismatch or timeout stops the transition. Do not replace the approved plan pin with the router’s result.
- Set `resolver` to the independent role and `resolver_root` to the dispatcher’s scratch workspace root. Point `holds` at an operator-maintained JSON file outside the checkouts and scratch, with `board`, `instance`, `task`, the same selector and value (`run` or `after_run`) and a `holds` list. Only an explicitly empty list permits transitions. Keep resources released throughout the handoff.

Validate on a disposable board first. Confirm both workers see `seap_flow`, QA exits with its task scheduled and the independent request queued, and the resolver returns that exact wait to `ready`. This grants the resolver a narrow application-level transition on another card, not general unblock access or additional OS rights. A manual schedule is not a Flow park. Reconcile outstanding waits before restoring the previous files and restarting workers.

On the reviewed Hermes 1.1.2 source set, `after_run` can recognize a retained
`capability` marker only from the exact prior QA run with a native capability
block, an explicit native unblock to `ready`, and the next ready-origin QA
claim. This also requires a recorded launcher and bound worker, a successful
`worker_result` tied to that worker and claim, and confirmed exit of both local
processes. An unlaunched claim, missing evidence or an unverifiable process
is a refusal. Flow does not reset the recurrence counter, unblock a currently
blocked card, or clear any other hold.

For local QA, a verified technical preview returns `next_action=request`. It does not dispatch. Use `request` to queue the decision and schedule QA together. Exit on confirmed `scheduled`.

On the reviewed Hermes 1.1.2 release, if the same QA worker instead attempts a
native block (including `needs_input` or an omitted kind), SEAP vetoes the
block. If the exact claim and assignment are still owned by that interpreter,
no request was delivered, and the enrolled resource registries prove release,
SEAP ends that run with a native `scheduled` hold **without a timer**. It
creates no resolver card or acceptance and is not a Flow park. Report the hold
to the coordinator and exit only after a confirmed schedule. The coordinator
must verify worker exit and reconcile the wait before explicitly unblocking;
`seap_flow resolve` cannot release it. If scheduling is not confirmed, do not
exit or resume work: reconcile with the coordinator. After delivery this
fallback does not apply; check the recorded wait instead.

For evidence-only QA set `local.evidence_root` to the existing absolute private directory beneath the assigned checkout in both profiles. Without it the path check covers the whole assigned checkout. The hook checks single absolute destinations for `write_file` and `patch` and rejects bulk patches. This is a working-directory mistake guard, not a sandbox: shell commands, subprocess outputs and other clients still need independent checks.

For the separate case of a retained capability **loop** followed by a manual
pause, opt in explicitly in both profiles' `local` objects. Use `after_run`
for the run that entered the manual `scheduled` pause. Set `manual_resume`
to `{"pause_event":120,"loop_events":[90,108],"recurrences":4}` using the
actual event IDs and retained counter, not those example numbers. The two
legacy QA loop attempts must be consecutive for this task, with matching
successive capability counters and observed `todo` → `promoted` transitions.
The pause run must be a newer QA claim with a native schedule without a
deadline, successful worker exit and an explicit native unblock to `ready`
before the first subsequent claim. Flow checks gateway admission and worker
history, ignores comments as authority, and does not perform that initial
unblock. The binding cannot be reused on a later claim or used to clear holds.

Local `ESCALATE` may deliver a repeated technical `fixture` wait only to the
independent `orchestrator`. Use the prior `after_run` checkpoint and the new
checkpoint with the same pair, focus criterion, condition, method, mode and
missing capability. The prior run must have an observed native capability
resume or explicit reclaim to `ready` of a claim that never launched. A reclaim
with any launch evidence requires manual reconciliation, even if termination
was attempted. Unknown causes, defects and decisions
reserved for a human are not eligible. Keep the prior proof, request and
schedule event intact through `resolve`.

For `manual_resume`, `local.fixture_replan` is mandatory. Set it to
`{"method":"<approved new
method>","history":["<first checkpoint pin>","<second checkpoint pin>"]}`
and set `local.condition` to the exact new condition. The operator pins the
unchanged historical JSON objects with `pipeline.flow.pin` (not a verification
plan pin), in chronological order: the two bound loop runs, optionally
followed by the pause run's fixture checkpoint. Pass those same checkpoints
as `history`. The new checkpoint must name the approved method and condition,
with the same scope, pair and focus. This binding accepts only the verified
fixture escalation, not an initial preparation request or an authority,
unknown, or defect route. Flow rechecks the recorded proof through `resolve`.
If any part is missing or no longer verifiable, keep the hold and reconcile
manually; do not rewrite the checkpoints or native history to make it pass.

`resolve` refuses a nonzero `consecutive_failures` or nonempty
`last_failure_error` on the source card, both before recording the answer and
under the native unblock lock. If diagnostics appear between those steps, the
recorded answer remains but the card stays parked; reconcile the diagnostics
before retrying the same answer. Do not clear them to force a release.

### Prepare an empty QA registry

An evidence-only QA linked worktree may have no `.seap/state/claims.db` because
real claims are taken in the separate candidate checkout. Do not take a dummy
claim. Before dispatch, the operator can prepare just the empty local schema
from the approved routing checkout. Use the **assigned QA** commit and tree, not
the candidate pair unless they actually match:

```sh
python -B -m integrations.hermes.coordination.prepare_qa_registry --project /absolute/qa-worktree --commit "$QA_COMMIT" --tree "$QA_TREE"
```

`WOULD_CREATE` is a read-only preview. After reviewing the reported paths,
repeat the same command with `--apply` to create the empty registry. Keep the
checkout, Git registration and registries stable throughout: stop writers and
avoid concurrent publication, backup/restore and Git maintenance. The command
requires a clean, registered, unlocked linked worktree at the supplied full
pair, valid project settings with the SEAP workspace provider, and an absent
or empty, Git-ignored `.seap/state/` directory. It reads the existing
`seap-resources.db` from that worktree's Git common directory, requires a known
and intact rollback-mode registry with no active claims, slots or outstanding
resource tickets, and never writes it. Completed queue history may remain.

**Git LFS support is limited to `prepare_qa_registry`.** This does not change
Flow, its verification gates, or Landing. Use a Git version with
`check-attr --source` support and a fully materialized, clean QA worktree. The
command reads the pinned tree and the unchanged index; for each `filter=lfs`
path it checks the checkout file's size and SHA-256 against the canonical LFS
v1 pointer in that tree. Other paths must match their Git blobs, allowing only
verified Git CRLF-to-LF normalization. Missing or unmaterialized files,
noncanonical pointers (including pointer extensions), filters other than LFS,
explicit `-filter` (indistinguishable from `filter=unset` in Git output),
unsupported conversions, dirty files or index, and unproven state cause
`BLOCKED`. The command never runs Git LFS or a filter driver, fetches content,
changes attributes or Git config, or refreshes the index. Keep the worktree
and attributes stable during the full scan. If the data cannot be verified,
use the manual handoff below rather than disabling filters or bypassing a gate.

`CREATED` records schema preparation only: no claim, capacity reservation,
review, profile change or board transition. Flow still performs all of its
normal checks in both checkouts. An existing local DB (even empty), sidecar,
link, recovery artifact, unknown schema or unverified path causes `BLOCKED`.
Publication requires a filesystem supporting an exclusive hard link; the
staging name is removed so the final DB has one name. After interruption or
uncertain publication leave any resulting files for operator inspection; do
not delete, migrate or replace a registry to make the command pass. If this
preparation cannot be verified, keep the hold and manually hand off the exact
pair, remaining check, resource state and blocker to the resolver. Do not use
manual coordination as authorization to release a Flow-managed wait.

**Local pilot.** Use only with cooperative agents on a private development machine. The operator scopes the pilot to a selected task and revision. Local checks catch mistakes, not deliberate edits to the policy or board. A local process check is not a guarantee that all descendants exited. Never use this mode to override a pause, change acceptance criteria or grant OS permissions. Rehearse the full handoff on a disposable board before enrolling a live task.

**Protected deployment.** A trusted launcher must provide the callable `ctx.seap_transition_authority` before registration. The callable takes a `PolicyContext` and returns a `PolicyDecision` as defined in `runtime.py`. No configuration flag or model argument authorizes board writes. Protect the plugin, enrollment and pinned routing installation from worker writes. Use a dedicated worker interpreter per run. The loader verifies the distribution before importing SEAP. Do not enable execution on a shared writable checkout.

Only an executing worker registration installs the pre-tool veto. It does not intercept shell commands or other clients. It uses the normal dispatcher and an independent decision-only scratch card, never a repository assignment. The dispatcher applies its running limit when starting work, not when creating cards. A stopped dispatcher, failed resolver, unsupported workspace, missing tool or changed checkout requires manual reconciliation. A successful worker result alone is not proof of process exit. No recurring jobs. Finish or hand off open waits before disabling with `hermes -p ROLE plugins disable seap-flow`.

Run `python -B -m unittest discover -s tests -p test_hermes_flow.py` with `SEAP_TEST_SCRATCH` set to private scratch and both `SEAP_TEST_HERMES_ROOT` and `PYTHONPATH` pointing to the reviewed host. See the [worker procedure](../../../skills/seap-kanban/references/lifecycle.md).

## Set up a trusted caller

Use a reviewed SEAP checkout, Python 3.11+ with Hermes' existing dependencies,
and a complete reviewed Hermes v1.1.1 or v1.1.2 source set from `native.py` on the trusted Python import path.
A no-argument operator-owned factory constructs `NativeBoard(hermes_root=...,
board=..., resolve_board=...)` and returns `HermesHost(board, waits_db,
bridge_db, policy, shared=registry_db)`. `shared` is optional. The factory and
its import path are executable policy, never supplied by an event or model.

- Pin one existing, canonical board file to a stable instance ID. Never reuse
  that ID for a restored or replaced board. Use exclusive control of the
  private store directory (OS permissions/ACLs); use separate files for the
  coordination DB, bridge journal, native board and optional shared registry.
  Keep all of them, their sidecars, and authenticated event records together
  through restarts. Do not replace, migrate, move, roll back, or selectively
  restore stores while enabled. Do not mix in other Host adapters or raw board
  release operations on the managed waits.
- Implement `Policy.park_order(reference)` with a durable authenticated ingress
  record from the authorized task coordinator. Return an exact `ParkOrder`,
  including the complete native `Assignment`, independently checked
  `Identity` (candidate commit/tree and unchanged remaining check), wait reason,
  topic, and allowed resolutions. The worker must have claimed the task from
  `ready`, and that run must still be active. Use the decimal native run ID in
  `Identity.run` and one stable event reference per request, not a free-form
  board comment.
- `Policy.current(task)` must independently verify the current checkout,
  assignment, candidate pair, remaining work and run binding, and enumerate
  **all** external holds and blockers, including operator stops, lost authority
  or unknown prerequisites. Return `None` when unknown. Use a stable,
  non-reused revision for these facts (including changes away and back). For a
  parked task the identity describes the parked run, not a predicted new run.
  The native guard checks the exact park, six assignment fields and live parent
  gate; Coordination separately checks other unresolved waits in its store.
- `Policy.resolver(wait)` maps the exact routed wait to one authenticated
  principal, or returns `None`. Routing names such as `architect` are not
  identities. The bridge records an inbox item for that principal in its
  private journal, with the retained delivery key and exact `Wait` including
  native generation. `host.inbox(ref)` returns the item only while current;
  enforce recipient access before exposing it. There is no inbox server or
  notifier. `Policy.authenticated_answer(inbox, reference)` must check an
  immutable authenticated ingress record that names the **same inbox key**,
  principal, exact hold/run generation, topic and selected allowed resolution.
  Return the verified `Answer` with a stable event ID, or `None` if untrusted,
  expired, revoked, stale or out of scope. Merely copying a principal or a
  provenance string into an `Answer` is not authentication. Do not put secrets
  or free-form payloads in choice keys: applied choices and author labels are
  written to the board.
- `Policy.attest_run(park, run)` must independently verify the actual run's
  immutable assignment, candidate pair and remaining check against trusted
  run evidence. Return an observed `Identity`, not the expected identity with
  a substituted run number. Native claim/spawn evidence alone is not enough.
- `Policy.prior_worker_exited(park)` must return `True` only on trusted
  evidence bound to that board, task and exact parked run: the run's worker
  and any children that could still touch its workspace or resources have
  exited, or the run verifiably never launched and cannot launch late. For
  example, use the launch supervisor's exact process-exit and launch-fence
  records, not a chat message, a bare PID check, a missing registration, or
  the task's cleared PID after scheduling. Return `False` for a live or
  in-flight worker and `None` if unknown. Missing evidence keeps the task
  parked (`HOST_NOT_READY` if the answer is otherwise authorized); the
  bridge rechecks exit evidence inside the native release veto. A caller
  without independent launch/exit evidence must keep release manual.

Policy calls must be bounded, synchronous, non-reentrant and read-only. Do not
call the board, Coordination, the network or a model from the policy checks
under the native write lock. The caller must establish stability of external
policy/checkout facts through the operation (for example, serialize operator
policy changes and freeze the checkout for the invocation). A read-only
snapshot of separately writable policy is not a cross-store transaction.
Without that guarantee or independent evidence, keep the wait manual.

## One-shot events

From the SEAP root, run the module from a trusted environment. Preview only
names the requested operation; it does not open the file or load a factory.
Use `--apply` with a reviewed factory to consume a single event:

```sh
python -B -m integrations.hermes.coordination.bridge park park-event.json
python -B -m integrations.hermes.coordination.bridge --apply --factory operator_bridge:create park park-event.json
```

`operator_bridge:create` is a placeholder for the caller's own integration,
not a bundled policy. The JSON for `park` is `{"reference":"opaque-park-id"}`.
For later operations, copy the exact `ref` returned by `park` (`project`,
`board`, `task`, `hold`, `version`). The `hold` is the board-instance lineage;
the `version` is the native park event ID. Do not reconstruct them from titles
or queue contents. Use the same CLI prefix for these commands:

| Operation        | Event fields       | Behavior                                                                                                                                                                                                                     |
| ---------------- | ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `park`           | `reference`        | Authenticate the order, park the exact native run and persist the designated inbox item. Replaying a known current order can recover its delivery without re-parking.                                                        |
| `answer`         | `ref`, `reference` | Resolve a verified response to the retained inbox item; attempt at most one exact release. No raw choice, principal, board or checkout parameters.                                                                           |
| `resource-ready` | `ref`, `event_id`  | For the bound infrastructure wait, compare the retained queue event against the ticket/generation/owner/resource/checkout and recheck readiness at the native veto. The worker must still acquire the actual resource claim. |
| `recover`        | `ref`              | Recover delivery, evaluate a previously accepted answer if no native attempt was made, or read back an existing attempt. Use only on a relevant event, not a timer loop.                                                     |
| `observe-run`    | `ref`              | Read back an existing release and check causal run evidence; never initiate a release.                                                                                                                                       |

The resource ticket and allowed condition choice come from the trusted park
order. Resolver-produced answers cannot override a resource condition. Queue
readiness and native release are not atomic across stores; readiness can be
lost after the check. No event consumes the ticket or grants a reservation.
If a matching ready event arrives before resolver delivery is acknowledged,
`resource-ready` returns `DELIVERY_PENDING` without consuming the answer event
ID. Retain the event for replay after `recover` reports `DELIVERED` for the
same `ref`. Queue readiness and authorization are checked again on replay.
The equivalent Python entry points have the same names with underscores.
CLI exit 0 means the invocation returned a status, not that work resumed;
inspect the JSON. Invalid input or an unavailable host returns exit 2.

## Manual holds and limits

The native answer comment and native release are separate commits. **This is a
bounded Host integration, not a fully atomic implementation of the generic
Host contract.** It first commits a private fence binding the Coordination key
and exact request to the park, then records the native answer and calls the
native CAS once. It persists only the exact returned landing receipt. An
answer-only result, lost acknowledgement, or foreign/unkeyed unblock (native
`UNATTRIBUTED`) is never evidence of landing or permission to retry.

- `PARK_PENDING`: the exact park acknowledgement was not retained. Leave the
  task alone; inspect the original event and native state manually.
- `AWAITING_RECEIPT`: the private key is fenced and reported as `PENDING`.
  Preserve the records and hand off to the operator for manual reconciliation.
  The board may still be parked **or may already be eligible**; this status does
  not undo a native commit, and the operator must prevent further automation
  where required. Do not retry release, clear fences, backfill receipts, or
  use plain unblock. The adapter does not admit a new park for a task with a
  fenced, unattributed operation.
- `AWAITING_RUN`: an exact release was retained and verified, but no matching
  distinct claim and spawn with independent work attestation has been observed.
  A new exact park can supersede that hold without discarding the older
  `LANDED` receipt or asserting execution. A claim with no spawn is not
  `STARTED`; use `observe-run` on the old reference for receipt readback.
  `RESUMED` means that specific execution was attested, not that the remaining
  check passed or that any Git landing is authorized.

Stop on missing/regressed receipt evidence, board identity or assignment drift,
unavailable policy, or an unsupported host. This bridge does not support scoped
reusable decisions, review-origin runs, deadline wake-ups, multiple concurrent
native parks on one task, default routing to a human, or an automatic repair or
fence-clear command. If a caller needs atomic answer and release, or cannot
serialize external changes, do not use this bridge to resume work. See the
[coordination rollout](../../../docs/workflow.md#stage-the-coordination-rollout).

## Focused disposable verification

Point `SEAP_TEST_HERMES_ROOT` at the reviewed read-only Hermes checkout and
`SEAP_TEST_SCRATCH` at an existing disposable scratch directory. Include the
SEAP root and Hermes checkout on `PYTHONPATH` (`;` on Windows, `:` on POSIX)
and use a Python environment with Hermes' dependencies. From the SEAP root:

```sh
python -B tests/test_hermes_bridge.py -v
```

The suite uses real native API operations on disposable SQLite boards with
synthetic trusted policy input. It does not test production ingress, live
profiles, external Git/QA attestations, or actual Hermes worker execution.
The worker-exit regression uses a disposable Python child process.
