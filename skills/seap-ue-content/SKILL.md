---
name: seap-ue-content
description: "World Partition, DataTable, assets, Blueprints and PCG"
---

# World Partition, DataTable, assets, Blueprints and PCG

- Asset Manager: resolve the primary asset ID and cook rules. Contrast editor discovery with packaged loading. Hold the streaming handle while the object is needed and discard callbacks for an unloaded world.
- DataTable: compare row struct, stable keys and references before reimport. Use the project asset pipeline; test a missing row and round-trip one edited value. Never overwrite an unreviewed designer export.
- Blueprints: inspect parent, construction script and graph entry point. Check defaults against placed instance overrides. Compile derived assets and respawn before concluding a native change propagated.
- World Partition: distinguish data layer activation, streaming source coverage and actor readiness. Leave and return across a cell boundary; test a late callback against the unloaded actor.
- PCG: capture seed, input bounds and generation trigger. Regenerate after teardown and compare instance counts, transforms and duplicate ownership.

## Open only the matching reference

- PCG boundaries and repeatable generation: `references/pcg.md`
- Asset discovery and loading: `references/assets.md`
- DataTable and data asset round trips: `references/tables.md`
- Blueprint defaults and events: `references/blueprints.md`
- World Partition readiness: `references/streaming.md`
