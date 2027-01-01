# UMG, Slate and Common UI focus

For a stale panel trace the owning player, model instance, activation stack and focused Slate path. Build immutable children once; connect transient subscriptions on activation and release them on deactivation. Choose field notifications for changing values rather than a per-frame search. Check enabled Common UI routing before changing input mode manually. Count callbacks after two opens and a model swap; close the modal and verify keyboard and controller focus return to the initiating player.
