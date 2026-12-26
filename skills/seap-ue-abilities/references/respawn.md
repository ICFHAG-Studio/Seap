# Respawn and interrupted cast

Record player identity, avatar generation, spec handle, active-effect handles, blocking tags and resource balance on both peers. Start with one permanent action and one pawn-specific action.

- On first possession, use each once. Count successful commits, not animation starts.
- Trigger the pawn action and force a supported cancellation before commit. Verify the defined refund policy and that stale completion cannot affect the next pawn.
- Replace the pawn twice. The permanent action must still exist once. Verify the old pawn action no longer activates, the new action resolves its own avatar and a single input gives one authoritative charge.
- Reconnect while the cooldown is active. Check durable state independently of cosmetic playback. A late observer should not receive private resource details unless explicitly intended.

If duplication occurs only on the client, inspect mapping registration and predicted feedback before changing server grants. If the server sees two distinct spec handles, locate the second grant owner instead.
