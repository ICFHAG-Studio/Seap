---
name: seap-kanban-rework
description: Route a rejected candidate without circular waits.
---

# Preserve one verification chain

Inspect the latest review and QA findings, live graph, writer workspace and downstream holds. Match existing correction work by candidate, defect and required outcome. A stale comment or a completed writer card does not mean that the writer has resumed.

1. For missing evidence, request the exact missing run on the unchanged pair. For a reachable defect supply the smallest failing sequence, owner, expected result and allowed correction. For unavailable infrastructure identify the prerequisite instead of creating a speculative fix.
2. Reuse the writer's assigned checkout after checking its branch and current state. If a new correction card is necessary, check authorization and capacity first. Never make it wait on the very review it must unblock.
3. Hold the current gate and all dependent work on the correction. Read back edges and statuses. If the board cannot express the hold, stop release and report the unsatisfied dependency. Do not bypass a terminal verdict by editing history.
4. On resumption compare the new commit and tree with the old pin. Supersede changed candidates, obtain fresh approval and repeat required checks. A corrected report on an unchanged revision is evidence, not a new implementation.

Example: QA finds a stale binding after review passed. Route the fix to the author, invalidate review for the changed code and keep integration waiting for both replacement verdicts.

## Closed or superseded gates

A completed negative gate cannot be reopened as a review in progress. Mark the old verdict superseded. After correction, pin the new pair on a fresh instance of that gate and route all affected downstream gates through it. Reuse the rest of the lane. Never release a downstream stage on an older verdict. A genuine unsatisfied parent already holds a task: do not block twice. For a resumed run check the repaired criterion against primary evidence and route only remaining failures. An out-of-contract expectation is not a defect; report it separately without waiving required checks.
