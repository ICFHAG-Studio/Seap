---
name: seap-kanban
description: "Route board work and evidence. Open this skill for lifecycle, sizing, rework and exact-pair references."
---

# Route board cards, evidence and bounded rework

Every role can ask a specialist for help. Choose a teammate from the project roster, or ask the orchestrator if ownership is unclear. Omit `resolver` only if the orchestrator is enrolled and is not the sender. A team request schedules your task as soon as the board records the independent assignment. Exit on confirmed `scheduled`; do not wait for acknowledgement. A comment on a dependent task is not delivery.

Before a pause or retry, follow the [lifecycle](references/lifecycle.md) and use `seap_flow` when enrolled. Otherwise prepare a checkpoint as shown in `docs/workflow.md` and run `python -B -m pipeline.next_step current.json --hermes worker` from the current routing checkout. Use the absolute checkpoint path. On retries append `--history` with all earlier paths, oldest first.

A missing slot, test setup, observation or technical decision goes to the teammate who can resolve it. Never turn `KEEP_HOLD` into `kanban_block` (including `kind=capability`) or `needs_input`. If you cannot reach the owner, record the unanswered request and keep the task on hold.

Before any board write, check project policy and allowed assignee names. For a machine-checked exact-revision lane read `references/exact-pair.md` and compare its requirements with the installed host. On a mismatch or unknown policy use a manual handoff; do not dispatch or relax a gate.

Open [lifecycle](references/lifecycle.md) before a transition, [sizing](references/sizing.md) before creating work or escalating, and [rework](references/rework.md) on rejection or interrupted recovery. These procedures are available from this skill alone. Use `docs/workflow.md` in the trusted SEAP checkout for supported commands; do not guess syntax or assume platform support. Use a manual ledger if the route, tool, policy or authority is missing. Manual evidence never releases a machine gate.

Before creating work, inspect the live root, latest run, blockers and open work across the board. Match outcome, revision and gate rather than title. Use a stable operation key where supported. Check any explicit intake restrictions before insertion and read back the actual assignment and prerequisites afterwards. Never reword a duplicate to bypass a rejection.

Report a plan, significant findings, long checks and changes of direction in the configured card language. Keep identifiers and commands intact. A progress comment cannot replace a lifecycle transition. When blocked distinguish a dependency, an operator choice, a quota limit and a missing tool. Use the existing card and the host's supported transition. Read back its status before announcing recovery.

Evidence alone may need refreshing; a changed implementation needs a new review. Never infer authority to integrate from the board.

## Handoff

Before assigning a reserved build or editor slot to another worker, verify explicit release or authorized handoff from its owner and confirm that conflicting processes have exited. An idle process list is not a release: the worker may be between runs.

Read the live card, prerequisites and open siblings. Reuse matching work. Split by observable result, not file. Record brief milestones, not idle chat. Keep separate implementation, independent review and required QA cards; verify dependency direction after linking. Hand off base, revision/tree, criteria, tests, remaining risk and next owner. A completed card is not approval. For a reproducible defect, route one bounded correction to the same writer and workspace, then resume verification on the replacement. Avoid circular prerequisites. Escalate recurrent disputes with a reproduction.

## Recover interrupted chains

Concurrency limits apply to running work, not the backlog. Do not count queued or waiting cards against execution slots. Respect any separate explicit intake policy. Preserve machine tags and use the team's task language for human text. After repeated triage, inspect the latest run and what changed. For an independently executable, authorized remainder, reuse or create one bounded follow-up with evidence, exact revision, missing check and a different recovery step. Keep its original gate and coordinator; never depend on the triage item it must unblock. Do not rewrite the specification just to move a card. Never clone a quota pause, missing decision or outstanding reservation.

Name the next owner of the build or test slot in the original decision and link it from the receiving card. Before transfer, confirm that the previous owner released the slot, their processes exited and the recipient's run is the intended one. If the recipient is already running, hand off only the outstanding checks. A failed scheduling command or a queued notification does not tell you the current board status; check it directly. Do not run recurring checks without an explicit request and stop condition.

## Board safeguards

Check the live board policy before creating or splitting work. For a host with no known policy, do not infer permission. Preserve the local capacity limit, operator holds, quota cooldowns, lifecycle tags and commit convention. A restricted handoff review cannot substitute for independent approval of the actual revision. Do not request a writer-confirmation card for isolated branches. Read the exact-pair contract before release.

## Before handing off

Link only actual prerequisites. Check the live parents and children before completion. A comment is not a state transition. Keep one lane per candidate: first-line checks, independent review, required QA and documentation, then authorized landing. Read back the new edges and assignees. If the board cannot enforce the gate, preserve the hold and hand off manually. Report a short plan and time estimate, meaningful milestones, long checks and changes of direction without duplicating the final handoff. Re-read live state before acting on a notification.
