---
name: seap-game-save
description: "Version save data and recover interrupted loads"
---

# Version save data and recover interrupted loads

List persistent identities, transient caches and external references. Persist stable identifiers and versioned data, not pointers or runtime indices. Separate decoding from mutation: read into a temporary model, validate required fields, migrate and resolve references before replacing live state.

## Compatibility matrix

Exercise a fresh start, current save, last supported schema, missing optional content and unknown future version. Preserve the original on failed decode. For a renamed item verify quantity, equipped slot and dependent quests after migration. Loading twice must not duplicate rewards or bindings.

Simulate interruption before replacement using disposable data. Check that either the previous complete snapshot or the new complete snapshot can be loaded. Reject a partial mix even if the UI opens. Report the oldest fixture tested and any downgrade that requires restoration from backup.
