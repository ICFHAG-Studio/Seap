---
name: seap-architecture
description: "Choose boundaries, lifecycle and contract owner"
---

# Choose boundaries, lifecycle and contract owner

Write the invariant as a counterexample first: two coordinators may not own the same active session. Trace create, use, transfer, cancel and destroy through real callers. Draw a dependency arrow for each import and a separate arrow for each runtime message. A callback can hide a cycle that the build graph misses.

## Compare alternatives

Compare leaving the behavior in place, extending the native lifecycle, and introducing a boundary. For each, name the authoritative field, failure recovery and the cost to existing consumers. If reusable code needs a product type, define the contract on the reusable side and adapt in the product layer. Do not add an interface solely to mirror a base method.

## Decision test

Walk a normal handoff and a delayed callback after teardown. Identify which generation accepts the callback and who releases it. If two answers survive, design is not ready. Hand off allowed paths, forbidden dependencies, compatibility and one test that invalidates the proposal. Require agreement before changing an exported contract.
