---
name: seap-ue-mass
description: "Mass traits, queries and scheduling; Mass compile errors -> `references/compile.md`; Actor-to-Mass transition -> `references/transition.md`"
---

# Mass traits, queries, scheduling and representation

Locate the manager for the intended world and the entity config. Separate template composition from runtime population. Compare traits and BuildTemplate output against fragments, tags and shared values. Confirm actual spawned entities have that composition; declaring an unregistered trait supplies nothing.

## Processor not running

Inspect UMassProcessor overrides against local headers, phase, execution flags and scheduling group. Check FMassEntityQuery registration and required versus optional presence. Match mutable views to declared write access. Count entities before filtering, matching chunks and processed rows. No matches is different from an unregistered processor.

Never retain chunk views across structural edits. Queue composition changes through deferred commands; revalidate handles against the manager after a flush. For template errors isolate the first failing fragment constraint including copyability before replacing headers or opting out of traits. Do not bypass object lifetime rules to silence the compiler.

Compare active count, transforms, LOD, representation and visible instances in order. Test promotion and demotion across distance thresholds before profiling density.

Use [Mass compile diagnostics](references/compile.md) for build failures, [Actor-to-Mass transition](references/transition.md) for spawn and peer visibility, or the [worked procedure](references/field-guide.md) for wave capacity and teardown.
