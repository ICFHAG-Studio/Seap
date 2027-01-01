---
name: seap-ue-agents
description: "StateTree, Behavior Tree, navigation and animation; Collision -> `references/collision.md`; Character Movement -> `references/movement.md`"
---

# StateTree, Behavior Tree, navigation and animation

- AI: verify possession, perception filters, blackboard key types and reachability separately. Compare a reachable target with a disconnected island. Preserve the path result, not just movement start.
- Behavior Tree: identify observer abort mode. Abort a latent move and check that its completion cannot finish a later task. Keep per-agent memory out of shared nodes.
- StateTree: list enter conditions, selected state, event source and transition priority. Exercise re-entry, failed selection and simultaneous transitions. Remove listeners on exit.
- Animation and movement: distinguish simulation from mesh pose. Inspect montage slot, root motion ownership and network correction. Interrupt mid-transition; repeated notifications must not apply gameplay twice.
- Collision: compare channel responses on both bodies and query shape at the actual transform. Record blocking hit, overlap and miss separately.

## Open only the matching reference

- AI navigation and perception: `references/navigation.md`
- StateTree selection and events: `references/state-tree.md`
- Behavior Tree interrupts: `references/behavior-tree.md`
- Animation graph and root motion: `references/animation.md`
- Character movement corrections: `references/movement.md`
- Physics queries and contacts: `references/collision.md`
