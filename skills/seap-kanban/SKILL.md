---
name: seap-kanban
description: Route board cards, evidence and bounded rework.
---

# Route board cards, evidence and bounded rework

Before any board write, check project policy and allowed assignee names. For a machine-checked exact-revision lane read `references/exact-pair.md` and compare its requirements with the installed host. On a mismatch or unknown policy use a manual handoff; do not dispatch or relax a gate.

Before creating work, use `seap-kanban-sizing` if available. Inspect the live root, latest run, blockers and open work across the board. Match outcome, revision and gate rather than title. Use a stable operation key where supported. Check capacity immediately before insertion and read back the actual assignment and prerequisites afterwards. Never reword a duplicate to bypass a rejection.

Report a plan, significant findings, long checks and changes of direction in the configured card language. Keep identifiers and commands intact. A progress comment cannot replace a lifecycle transition. When blocked distinguish a dependency, an operator choice, a quota limit and a missing tool. Use the existing card and the host's supported transition. Read back its status before announcing recovery.

For rejected work use `seap-kanban-rework` where available. Evidence alone may need refreshing; a changed implementation needs a new review. Never infer authority to integrate from the board.

## Handoff

Before assigning a reserved build or editor slot to another worker, verify explicit release or authorized handoff from its owner and confirm that conflicting processes have exited. An idle process list is not a release: the worker may be between runs.

Read the live card, prerequisites and open siblings. Reuse matching work. Split by observable result, not file. Record brief milestones, not idle chat. Keep separate implementation, independent review and required QA cards; verify dependency direction after linking. Hand off base, revision/tree, criteria, tests, remaining risk and next owner. A completed card is not approval. For a reproducible defect, route one bounded correction to the same writer and workspace, then resume verification on the replacement. Avoid circular prerequisites. Escalate recurrent disputes with a reproduction.
