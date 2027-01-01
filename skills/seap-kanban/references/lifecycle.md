# Lifecycle, clarification and scheduled waits

## Before pausing or retrying a task

Save one JSON checkpoint per run in the approved private evidence directory. Use the example in `docs/workflow.md`. Keep the check ID, resume condition, evidence location, commit, tree and all verdicts. Use a frozen controller only for the verification operations bound to its pin. Route waits with the current installation.

### Enrolled Hermes workers

If the tool offers `question` and `resolver`, use the team route. Finish independent work first. Save progress and release your resources. Use `seap_flow` with `action=request`, a specific `question`, the `condition` for resuming, a safe `evidence` reference and `resources_released=true`. Set `resolver` to the specialist who can answer. Omit it to ask `orchestrator` when unsure. Do not ask yourself or create a cycle. A request for advice does not delegate implementation, change permissions or waive review.

For example, a developer who needs a design decision can ask `architect` which component owns retries. Include the conflicting requirements and a reference to the failing case. If the board returns `scheduled` with a target and an event, exit immediately. Do not wait for anyone to accept, poll, call `park` or send another terminal command. If delivery is uncertain, check both cards and contact the coordinator directly rather than duplicating the request.

On the independent decision card, verify the condition and evidence. Send `action=resolve` with `verified=true`, `answer` and `evidence`. Check that the original task returned to `ready` before closing your decision. No acknowledgement is required. A refusal is not permission to unblock manually. Resume the original work from the saved progress and check the answer against the current revision.

Use absolute paths in the approved evidence directory for agent-created fixtures, reports and selected evidence. Leave routine build and runtime logs, caches and temporary files in their normal locations unless project policy says otherwise. Preserve only the excerpts or traces needed to verify a result. Set the build working directory on the subprocess, not the session. If an agent writes an artifact outside its scope, stop the affected operation, record the path and hash, preserve the file and notify the coordinator directly. Continue safe offline diagnosis. Cleanup requires separate authorization.

### Workers with a checkpoint-based tool

These steps apply only if the tool offers `checkpoint` and `preview`. `next_action=request` means send the technical request, not that it was delivered. `KEEP_HOLD` keeps the gate closed during delivery. A separate safety incident must stay stopped until assessed; never hide it in a fixture request or restart on a comment alone.

Use `seap_flow` with `action=preview`, the absolute `checkpoint` path and `history` in chronological order. If the result says `preview_only`, no transition or delivery is available. Send the request directly to the coordinator and keep the manual hold. Do not switch to another controller.

For checkpoint-based local QA, release resources, check existing work and use `action=request` with the same inputs and `resources_released=true` when offered. On confirmed `scheduled`, exit immediately. If delivery fails, keep the manual hold and notify the coordinator. Do not poll or call `kanban_block`.

Verify the changed condition, pair, plan, prior worker exit, slot release and absence of other holds before resolving a QA request. Never mark the original gate passed. Only a controller that explicitly requires a separate receipt uses `accept` followed by `park`.

### Preview without the plugin

From the current routing checkout run `python -B -m pipeline.next_step current.json --history prior.json --hermes worker` with absolute paths. Include all earlier checkpoints, oldest first. Omit history only on the first run.

- **Managed:** use `--hermes managed` instead. Send the order only to the authenticated controller.
- **Unsupported:** for a goal or review run, missing tool, unknown policy or unclear ownership, use `--hermes unsupported`. Record the obstacle and contact the owner directly. Keep the manual hold even after acknowledgement. Do not switch to worker mode.
- **Worker:** pause only your own authorized run claimed from `ready`. Account for resources and confirm the owner received the request. If the preview includes `handoff.request`, follow the receipt steps below.

Send the exact request through an authorized channel. A mention on a dependent epic cannot start its owner. Get a direct acknowledgement outside that chain or confirm that an independent run accepted the request. Check all its prerequisites. Reuse existing work; only an authorized coordinator may assign separate work after checking capacity and duplicates.

Without a receipt, report the undelivered request to the coordinator and keep a manual hold. Never substitute `kanban_block` or `needs_input`.

**Worker mode only:** after confirming receipt, repeat the preview with `--worker-observation PATH` as described in `docs/workflow.md` under “Technical wait receipt”. Recheck the task, run, commit and tree before using the returned `kanban_schedule` arguments. Set no timer. Confirm `scheduled` on the board and check dependency links separately.

On `ESCALATE`, `REVALIDATE` or `AWAIT_DECISION`, consult the named owner before retrying. `HANDOFF` does not waive review or tests. If the host lacks a required operation, record the hold and next owner in the manual ledger.

## Intake and running work

Read the live item, current owner, latest attempt, parents, children and project policy. Check one observable outcome, exclusions, executable acceptance, exact workspace, resources and all real prerequisites before dispatch. Record a short plan and estimate. Mark readiness only when the owner has supplied the required evidence and the dependencies are satisfied; report actual transitions after readback. A progress comment records a meaningful milestone or change of direction, not readiness or completion.

The coordinator chooses the method within the approved task. QA can prepare and run an isolated fixture without a new approval if it preserves the candidate, plan and criteria, stays within authorized resources, access and budget, and adds no material risk. Respect explicit holds and role restrictions. A permission granted only to the author does not extend to QA.

Check existing decisions first. Ask the researcher for evidence, the architect for design, DevOps for environment issues or the steward for host policy. Record who decided, under what authority, why and how to verify it. Keep that decision within its original scope.

Ask the user for product choices, risk acceptance, changes to scope, criteria, budget or access, destructive actions, releases and any explicitly reserved decision. Name the limit, evidence, alternatives, recommendation and cost of delay. Request only the necessary change. Continue unaffected work. Silence or a deadline does not grant permission.

## Wait without redispatch

- **Dependency:** Keep its real prerequisite edge. If it already holds the item, do not add a second block. On a dependent item, verify the prerequisite's accepted outcome, not simply its completion.
- **Event wait:** Use the supported `scheduled` state on the existing item, with a designated resolver, expected event and objective resume condition. Record the reason, last run, revision, evidence, next action, and resource disposition; include a time or cooldown only when relevant. Do not create a duplicate, keep a worker polling, or set up recurring monitoring without explicit authorization and a stop condition. If this state or routing is unavailable, record the same hold and resolver manually without pretending it was scheduled.
- **Block:** For a missing permission, tool, infrastructure prerequisite or explicit human decision that cannot be arranged as a supported wait, record what would resolve it and who owns that resolution. Do not loosen a gate or start an unauthorized substitute.

On wake, the designated resolver verifies the actual event, current policy, live item, candidate and resource ownership, then uses the authorized transition and reads back status and owner. A mere comment, notification, elapsed time or new session is not an unblock. For a timed cooldown also confirm it cleared; for a failed schedule inspect the failure separately rather than guessing the item's state. Resume only outstanding authorized work. If a run is already active, give the owner the new evidence without starting another.

## Continuity and handoff

Persist one record per chain: outcome and exclusions, decision owners and open questions, live item and run IDs, repository/branch, base and full pair or working state, approved criteria, prerequisites and gate outcomes, known evidence, next action/owner, and active reservations or releases. After interruption, reconcile this record with actual state before acting. At completion verify deliverables and direct prerequisite edges, name the next authorized owner, and distinguish delivery, approval, integration, publication and cleanup. A closed item certifies none of the later actions.
