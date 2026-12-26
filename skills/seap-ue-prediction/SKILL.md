---
name: seap-ue-prediction
description: Diagnose Mover corrections and replayed side effects.
---

# Compare the same simulation step

For origin shifts, exercise rebase before and after delivery of the same network correction, with unacknowledged moves and a simulated proxy interpolating. Compare identity, input and position in one stable frame against a no-shift control. If using local coordinates, record the frame epoch with each sample. Verify serializer range and actual callback dispatch in the installed prediction backend before changing its driver.

Confirm the movement backend, simulation tick policy and plugin version. Inspect local Mover and Network Prediction declarations before changing a callback. Do not apply Character Movement saved-move assumptions to an unrelated backend.

Capture a short deterministic input sequence with simulation frame, input command, start state, movement mode, base transform, step duration and resulting sync state. Compare the authoritative frame with the prediction for that frame, not the latest rendered pose.

- Different commands: inspect quantization, consumption and frame assignment. Replaying a stored command must not sample live input.
- Same command but different starts: inspect reconciliation history, origin shifts and movement-base identity. Convert both observations into the same coordinate frame before computing error.
- Same inputs and start but different finish: isolate a world query, random source or wall-clock dependency. Repeat without the moving base before changing tolerances.
- Identical simulation but visible jitter: inspect presentation smoothing and duplicate transform writers. Do not compensate by changing authoritative motion.

For a dash, force a correction across its start. Assert final position within the agreed tolerance, one resource deduction and no duplicate cue. Repeat with delayed input and possession change. Preserve paired frame traces and restore network emulation settings after the run.
