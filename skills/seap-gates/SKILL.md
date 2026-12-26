---
name: seap-gates
description: Review a frozen group and interpret QA evidence.
---

# Review a frozen group and interpret QA evidence

D: documentation review. S: bounded change with tests and explicit reviewer QA decision. M: behavior requires QA. L: architecture, shared contracts or migration require design, QA and documentation. Use the highest tier in a group. Freeze only when all writers are ready and unrelated edits excluded. Pin commit, tree, members and required scenarios. Check each task plus interactions. New changes invalidate old evidence. FAIL means observed failure, BLOCKED missing trustworthy prerequisites, NOT RUN missing execution. Do not merge on an incomplete gate.
