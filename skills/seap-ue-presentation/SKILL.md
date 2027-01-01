---
name: seap-ue-presentation
description: "UMG, Slate, Enhanced Input, Niagara, audio and rendering"
---

# UMG, Slate, input, Niagara, audio and rendering

- UMG and Slate: distinguish initialization from repeat construction. Trace the owning local player, focus path and delegate lifetime. Close and reopen twice; one event must update one visible widget, never its stale predecessor.
- Enhanced Input: resolve the local player subsystem, mapping priorities and consumption. Bind on possession, remove only owned mappings on loss. Repossess and test keyboard and controller conflicts.
- Niagara and materials: verify parameter names and types before activation. Set per-instance values, reset pooled components and compare two simultaneous effects. Check bounds, culling and dedicated server behavior separately.
- Audio: isolate attenuation from concurrency and listener position. Stop looping components on teardown; restart the map and check for doubled playback.
- Sequencer: bind the runtime object, inspect restore-state settings and check camera and input ownership after both completion and interruption.

## Open only the matching reference

- Enhanced Input: duplicate fire or lost control: `references/input.md`
- UMG, Slate and Common UI focus: `references/ui.md`
- Niagara spawn, binding and reuse: `references/niagara.md`
- Material parameters and render passes: `references/materials.md`
- Sound, attenuation and concurrency: `references/audio.md`
- Sequencer playback and interruption: `references/sequencer.md`
