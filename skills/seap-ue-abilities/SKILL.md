---
name: seap-ue-abilities
description: GAS grants, activation, costs and effect cleanup.
---

# Follow a single ability through possession

Identify the owning `UAbilitySystemComponent`, its persistent owner and current avatar. For a PlayerState-owned component, compare the server possession path with client readiness after PlayerState replication. Verify `InitAbilityActorInfo` binds the current avatar on each relevant peer. A valid component may still point at the previous pawn.

## Locate the first missing transition

1. No spec: check authority and grant timing. Record the `GiveAbility` handle. Separate permanent grants from avatar-scoped grants; never clear the entire shared component on respawn.
2. Spec present but inactive: check input routing, required and blocking gameplay tags, cooldown and cost. Inspect failure tags before changing activation policy. Verify whether this ability is actually eligible for local prediction.
3. Activation without the intended effect: inspect the result of `CommitAbility`, the effect context, target and attribute set. Compare the server's value with the owner's predicted value after reconciliation. Do not charge twice through both an animation notify and the ability.
4. Stuck activation: trace task completion, cancellation, delegate release and `EndAbility` on every exit. Remove only grants and effects owned by the departing feature.

Use the [respawn matrix](references/respawn.md) before accepting a fix.
