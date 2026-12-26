---
name: seap-kanban-sizing
description: Size work, select owners and limit escalation.
---

# Plan around evidence, not file count

Read the current request, dependencies, unresolved decisions and latest attempts. Write one observable outcome and a counterexample. Check whether another open item already owns that result, including replacement revisions. Reuse it rather than cloning a blocked task.

## Estimate before dispatch

Obtain the intended assignee's effective turn limit through an authorized source. Include discovery, implementation, verification, one correction and handoff. Aim for roughly 70% of the limit, not a hard platform rule. Estimate queue and build time separately. With an unknown budget choose a bounded probe and report the assumption. Re-estimate after discovery and each major checkpoint.

Split only where the intermediate result can be checked. A protocol change and its only reader may need one coordinated change, not two parallel owners. Specify repository, checkout, allowed paths, exclusions, base, contract, tier, checks, stop conditions and next owner. Confirm available capacity for the whole batch, then read back every created edge. Link actual prerequisites only.

## Escalation

Use the normal specialist unless technical evidence rules it out. For senior architecture require at least two concrete reasons: shared redesign, insufficient established patterns, systemic resource risk, competing cross-system constraints or a proven platform limitation. For senior implementation identify the agreed design and the specific invariant at risk. Justify repeat escalation on the same parent. A longer task alone is not a senior task.
