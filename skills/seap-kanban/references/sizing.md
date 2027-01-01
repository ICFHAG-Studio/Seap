# Plan around evidence, not file count

Estimate the work still needed. If QA can prepare and test a fixture within the approved limits, assign that work. If a specific permission is missing, identify it first. Save one checkpoint per run. Reserving a slot does not need a separate card.

Read the current request, dependencies, unresolved decisions and latest attempts. Write one observable outcome and a counterexample. Check whether another open item already owns that result, including replacement revisions. Reuse it rather than cloning a blocked task.

## Estimate before dispatch

Obtain the intended assignee's effective turn limit through an authorized source. Include discovery, implementation, verification, one correction and handoff. Aim for roughly 70% of the limit, not a hard platform rule. Estimate queue and build time separately. With an unknown budget choose a bounded probe and report the assumption. Re-estimate after discovery and each major checkpoint.

Split only where the intermediate result can be checked. A protocol change and its only reader may need one coordinated change, not two parallel owners. Specify repository, checkout, allowed paths, exclusions, base, contract, tier, checks, stop conditions and next owner. Check execution slots at dispatch, not when adding cards. Read back every created edge. Link actual prerequisites only. Require the executable acceptance preflight in the gate procedure before assigning implementation; do not split a missing decision into speculative work.

## Escalation

Use the normal specialist unless technical evidence rules it out. For senior architecture require at least two concrete reasons: shared redesign, insufficient established patterns, systemic resource risk, competing cross-system constraints or a proven platform limitation. For senior implementation identify the approved design and the specific invariant at risk beyond ordinary implementation. Route one bounded decision or slice with previously tried alternatives, acceptance evidence, estimated effort and stop condition. Justify repeat escalation on the same parent. A longer task alone is not a senior task.
