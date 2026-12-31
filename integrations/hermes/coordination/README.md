# Hermes coordination bridge (opt-in)

Run one event at a time against a deliberately selected Hermes board. The bridge
uses [Coordination](../../../pipeline/coordination.py) for the wait lifecycle,
[NativeBoard](native.py) for the Hermes operations, and [ResourceWake](resources.py)
for resource conditions. It does not discover boards, configure profiles, dispatch
workers, poll, call models, or open a chat. The existing manual workflow remains
in force until an operator approves the integration and its recovery policy.

## Set up a trusted caller

Use a reviewed SEAP checkout, Python 3.11+ with Hermes' existing dependencies,
and the read-only Hermes v1.1.1 source at revision
`4f19896848cf7d09d934ec99c12f1c2e6c7de6ec` on the trusted Python import path.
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
