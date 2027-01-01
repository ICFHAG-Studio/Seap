---
name: seap-gates
description: Review a frozen group and interpret QA evidence.
---

# Review a frozen group and interpret QA evidence

Before assigning an interactive check, declare its `method` and prerequisites in the evidence planner. Probe input on the actual target; seeing a window is not enough. For an assisted check, identify who triggers the action and who observes it, and confirm how they will report the result. If a prerequisite is missing, prepare the test setup; do not report a product failure.

D: documentation review. S: bounded change with tests and explicit reviewer QA decision. M: behavior requires QA. L: architecture, shared contracts or migration require design, QA and documentation. Use the highest tier in a group. Freeze only when all writers are ready and unrelated edits excluded. Pin commit, tree, members and required scenarios. Check each task plus interactions. New changes invalidate old evidence. FAIL means observed failure, BLOCKED missing trustworthy prerequisites, NOT RUN missing execution. Do not merge on an incomplete gate.

## Executable acceptance preflight

Before dispatching implementation, agree with the writer and verification owner how each criterion will be executed. Record the fixture and initial state, target/environment, exact invocation or reproducible input sequence, observable assertion, failure/control, deadline, cleanup, evidence location and responsible role. Include an interaction check when grouping changes. Verify tool availability and permissions, required data and resource capacity; run a small authorized discovery or fixture control when feasibility is uncertain. A planned probe is not an executed acceptance check. If only the harness is missing, assign bounded harness preparation with its own criterion; otherwise hold the affected work and name the resolver. Do not silently make a required check optional or move it to the human.

Before formal review and QA, bind the approved plan and evidence to the clean exact commit/tree and task membership. QA checks actual runtime, target and loaded artifact against build observations, not copied expectations. An unchanged pair with missing evidence may receive the missing run if the approval and prerequisites are still valid. A changed pair, membership, approved plan or bound inputs require fresh approval and applicable checks. Use `docs/workflow.md` in the trusted SEAP checkout for supported preflight, pin and verification operations. These checks do not authenticate execution or authorize landing.
