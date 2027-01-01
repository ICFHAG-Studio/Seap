# Example: replace a timer owner

Baseline: start twice, cancel once, advance past expiry, reload. Capture registrations, completion count, remaining duration and side effects. Run with the old scheduler and the proposed subsystem using the same clock.

- Two timers on the new path: check whether registration replaced an existing handle.
- No completion after reload: check whether elapsed or absolute time was persisted and whether world time reset.
- One callback after cancellation: distinguish queued work from active registration; invalidate the old generation before detaching.

Re-enable the prior owner only after draining callbacks. If the new save cannot be read by the old version, rollback needs an independent pre-migration snapshot.
