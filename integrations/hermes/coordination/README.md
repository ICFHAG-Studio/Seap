# Hermes coordination bridge (opt-in)

Run one event at a time against a deliberately selected Hermes board. The bridge
uses [Coordination](../../../pipeline/coordination.py) for the wait lifecycle,
[NativeBoard](native.py) for the Hermes operations, and [ResourceWake](resources.py)
for resource conditions. It does not discover boards, configure profiles, dispatch
workers, poll, call models, or open a chat. The existing manual workflow remains
in force until an operator approves the integration and its recovery policy.

## Local worker plugin

![SEAP Flow](../seap-flow/icon.png)

The [vector icon](../seap-flow/icon.svg) adapts SEAP’s First light mark. The three stops represent delivery, acceptance and resumption. Keep both files with the plugin. Hermes Desktop 1.1.2 uses catalog artwork rather than reading this local PNG for the catalog tile.

For autonomous technical waits, enable SEAP Flow execution or use a verified managed controller. Preview alone leaves delivery, scheduling and resumption to the team. Do not enroll the same task in both. Use a private profile plugin directory, an operator-owned `enrollment.json` beside `plugin.yaml`, and `hermes -p ROLE plugins enable seap-flow --no-allow-tool-override` only after reviewing the board policy and testing a disposable board. Bind `project`, `router`, `hermes`, `database` to approved absolute roots/file, `distribution` to the routing checkout fingerprint, `board` to its slug, `instance` to a non-reusable instance ID, `file_id` to `[st_dev, st_ino]`, `capacity` to the board limit, `roles` to the permitted profiles, `profile` to this profile and `mode` to `preview` initially. Reserve `worker` for a launcher that supplies a transition service. A changed router requires a new reviewed fingerprint. Keep enrollment outside the toolkit.

### Enroll a local QA run

`after_run` requires the reviewed Hermes 1.1.2 sources (`d8778557d3`). The reviewed 1.1.1 dispatcher omits the assignee from `claimed`; use an exact `run` if known before registration, otherwise coordinate manually.

**Before enabling execution**, check `hermes -p ROLE config get plugins.isolation` for both QA and the resolver. Both require `plugins.isolation: in_process`: Flow verifies that the tool runs in the worker’s own process. A separate plugin host has a different PID. If either profile requires `host` or the actual process is uncertain, keep manual coordination. Do not relax profile isolation to pass this check. `plugins doctor --ci` checks discovery and registration, not worker identity or readiness to execute.

The profile installer does not copy the plugin. With affected workers stopped, copy the reviewed `integrations/hermes/seap-flow` directory into each participating profile’s `plugins` directory. Back up existing files and keep enrollment private. Start with `mode: "preview"` and run `hermes -p ROLE plugins doctor --ci seap-flow` for both roles. Preview registers no veto.

For local execution use `mode: "local_worker"` **instead of** `worker` in both files. Set `roles` to `qa_engineer` and the resolver, and change only `profile` between copies. Use the same `local` object:

- Bind `task`, `project_id`, `kind`, `branch`, `epic`, `remaining_check` and `condition` to the actual QA assignment and check. Use exactly one selector: `run` for an already known run, or `after_run` for the last closed run of this task before dispatch. The latter selects only the first subsequent run of this task, even if unrelated tasks run in between. A missed attempt consumes the authorization. Never guess a run ID. If history is missing, coordinate manually.
- Set `assigned` and `candidate` to objects containing absolute `path`, full `commit` and `tree`. Use `evidence_only: true` for a separate candidate. Set `review` to the direct reviewer’s `task`, `run`, `profile`, absolute `plan` path and approved `pin`.
- If another SEAP version approved the plan, set `local.review.controller` to an object with its absolute `path` and reviewed `distribution` fingerprint. Use a separate source-only snapshot outside the project, router and scratch workspace. Flow checks the fingerprint before and after running the verification CLI in isolation. A mismatch or timeout stops the transition. Do not replace the approved plan pin with the router’s result.
- Set `resolver` to the independent role and `resolver_root` to the dispatcher’s scratch workspace root. Point `holds` at an operator-maintained JSON file outside the checkouts and scratch, with `board`, `instance`, `task`, the same selector and value (`run` or `after_run`) and a `holds` list. Only an explicitly empty list permits transitions. Keep resources released throughout the handoff.

Validate on a disposable board first. Confirm both workers see `seap_flow`, the resolver accepts the independent request, QA parks and exits, and the resolver returns that exact wait to `ready`. This grants the resolver a narrow application-level transition on another card, not general unblock access or additional OS rights. A manual schedule is not a Flow park. Reconcile outstanding waits before restoring the previous files and restarting workers.

**Local pilot.** Use only with cooperative agents on a private development machine. The operator scopes the pilot to a selected task and revision. Local checks catch mistakes, not deliberate edits to the policy or board. A local process check is not a guarantee that all descendants exited. Never use this mode to override a pause, change acceptance criteria or grant OS permissions. Rehearse the full handoff on a disposable board before enrolling a live task.

**Protected deployment.** A trusted launcher must provide the callable `ctx.seap_transition_authority` before registration. The callable takes a `PolicyContext` and returns a `PolicyDecision` as defined in `runtime.py`. No configuration flag or model argument authorizes board writes. Protect the plugin, enrollment and pinned routing installation from worker writes. Use a dedicated worker interpreter per run. The loader verifies the distribution before importing SEAP. Do not enable execution on a shared writable checkout.

Only an executing worker registration installs the pre-tool veto. It does not intercept shell commands or other clients. It uses the normal dispatcher and an independent decision-only scratch card, never a repository assignment. Require an available resolver and a spare worker slot. A stopped dispatcher, failed resolver, unsupported workspace, missing tool or changed checkout requires manual reconciliation. A successful worker result alone is not proof of process exit. No recurring jobs. Finish or hand off open waits before disabling with `hermes -p ROLE plugins disable seap-flow`.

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
