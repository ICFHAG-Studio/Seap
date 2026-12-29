# Lifecycle, clarification and scheduled waits

Use `docs/workflow.md` in the trusted checkout for supported operations and the selected host's actual policy for board transitions. If either the operation or authority is missing, retain the hold in a manual ledger and name the next owner. Never invent a command or map an unknown state by similarity.

## Intake and running work

Read the live item, current owner, latest attempt, parents, children and project policy. Check one observable outcome, exclusions, executable acceptance, exact workspace, resources and all real prerequisites before dispatch. Record a short plan and estimate. Mark readiness only when the owner has supplied the required evidence and the dependencies are satisfied; report actual transitions after readback. A progress comment records a meaningful milestone or change of direction, not readiness or completion.

Resolve a technical unknown first from existing decisions, evidence and the owning teammate. Send one bounded question with the disputed constraint, options, evidence, recommended default and impact of delay. Use the researcher for an evidence gap, architect for a design choice, DevOps for an environment problem and steward for a host-policy question. Do not ask the user to resolve ordinary technical questions. Continue independent authorized work, not the affected decision path. Record a delegated decision with its owner, authority, scope, rationale and validation; do not reuse it as precedent outside that scope. Send product intent, risk acceptance, added scope or spend, new access, destructive actions and release decisions to the authorized human. Silence, deadlines and board activity do not supply consent.

## Wait without redispatch

- **Dependency:** Keep its real prerequisite edge. If it already holds the item, do not add a second block. On a dependent item, verify the prerequisite's accepted outcome, not simply its completion.
- **Event wait:** Use the supported `scheduled` state on the existing item, with a designated resolver, expected event and objective resume condition. Record the reason, last run, revision, evidence, next action, and resource disposition; include a time or cooldown only when relevant. Do not create a duplicate, keep a worker polling, or set up recurring monitoring without explicit authorization and a stop condition. If this state or routing is unavailable, record the same hold and resolver manually without pretending it was scheduled.
- **Block:** For a missing permission, tool, infrastructure prerequisite or explicit human decision that cannot be arranged as a supported wait, record what would resolve it and who owns that resolution. Do not loosen a gate or start an unauthorized substitute.

On wake, the designated resolver verifies the actual event, current policy, live item, candidate and resource ownership, then uses the authorized transition and reads back status and owner. A mere comment, notification, elapsed time or new session is not an unblock. For a timed cooldown also confirm it cleared; for a failed schedule inspect the failure separately rather than guessing the item's state. Resume only outstanding authorized work. If a run is already active, give the owner the new evidence without starting another.

## Continuity and handoff

Persist one record per chain: outcome and exclusions, decision owners and open questions, live item and run IDs, repository/branch, base and full pair or working state, approved criteria, prerequisites and gate outcomes, known evidence, next action/owner, and active reservations or releases. After interruption, reconcile this record with actual state before acting. At completion verify deliverables and direct prerequisite edges, name the next authorized owner, and distinguish delivery, approval, integration, publication and cleanup. A closed item certifies none of the later actions.
