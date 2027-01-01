---
name: seap-ue-modules
description: "Modules, plugins, async tasks and gameplay framework"
---

# Modules, plugins, async tasks and gameplay framework

- Map each public header dependency to its exporting module; keep implementation dependencies private. Check runtime versus editor loading phases and test a non-unity build before adding broad includes.
- Game Features: distinguish plugin registration, loading and activation. Deactivate while an async request is pending. Remove only owned extensions and test reactivation in a second world.
- For plugin moves inventory module names, descriptor references, serialized paths and redirects. Validate old content and packaged startup before retiring compatibility. Never purge by filename alone.
- Async: copy stable inputs off the game thread. Revalidate lifetime and request generation on return to the game thread. Test cancellation and shutdown without waiting on a task that needs the blocked thread.
- Gameplay framework: separate server-only decisions from replicated match state and local controller presentation. Test travel, delayed possession and join in progress. Trace the first divergent event using the matching binary and symbols.

## Open only the matching reference

- Game Feature activation: `references/features.md`
- Module and plugin migration: `references/plugins.md`
