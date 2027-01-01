# Framework ownership and C++ search

Trace native possession in a reachable join or respawn: server `Possess`, owning client's `ClientRestart` (including a retry), local acknowledgement, then receipt on the server. `AcknowledgedPawn` on one peer is not proof of receipt on another. Correlate pawn identity, view target and first input-driven tick in each world's log; compare a no-delay control.

Before adding a synchronization protocol, trace the native possession and restart path on the server and owning client. Verify the scenario reaches the changed callback. When replacing a custom path, map each retired test to a replacement that observes the same behavior, including respawn or late join where applicable.

For state lost on respawn trace the reflected declaration, native writers and Blueprint references in the current engine and project. Distinguish server rules from replicated match state and pawn lifetime from persistent player state. Use a tracked strong reference for an owned object or a weak observation for a disposable target. Check generated bindings against the local UHT version. Destroy the pawn, collect garbage in a fixture and reconnect; verify retained state and no callbacks to dead components.
