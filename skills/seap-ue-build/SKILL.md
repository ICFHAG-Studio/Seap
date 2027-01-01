---
name: seap-ue-build
description: "UBT target, UHT and Windows build diagnosis"
---

# UBT target, UHT and Windows build diagnosis

Resolve the intended descriptor, engine association and target rules. Record compiler, SDK, plugin set and candidate. Select an editor target for authoring and a runtime target for game dependencies. Reserve shared outputs, check disk and verify required LFS assets before interpreting loader failures.

`python -m pipeline --project PATH ue-build --target ExampleEditor` previews arguments only. Use the preview’s `timeout_seconds` as the wall-clock deadline for the authorized project runner, not as a Build.bat argument. `batch_wait_seconds` limits group formation only. If the wrapper cannot enforce the deadline, stop before launch. On timeout preserve logs and report incomplete verification; do not reassign the slot until the owner confirms the process tree exited. Prefer the project wrapper. Confirm the absolute descriptor and actual engine root before running Build.bat. Do not kill unrelated processes or clear caches to get a slot.

Identify the first broken stage: rules, UHT, compiler, linker or post-build copy. If a unity build masks a transitive include, prove the fix with a non-unity build. For a locked DLL confirm editor ownership rather than rebuilding blindly. Record fresh log, exit, critical warnings, binary path and revision. An editor build cannot prove cook or gameplay.

## Open only the matching reference

- Build and log triage: `references/diagnostics.md`
