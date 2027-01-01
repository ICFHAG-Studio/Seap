---
name: seap-ue-cook
description: "Cook, stage and verify packaged Unreal content; Cook/stage -> `references/diagnostics.md`"
---

# Separate cooking from staging

Identify the target, platform SDK, configuration, engine revision, descriptor and launch map. Verify plugin availability and real binary assets before claiming the build slot. Compare free space to intermediate, staged and archived output together. Do not reuse a directory containing another candidate.

Inspect the project's UAT wrapper. For `BuildCookRun`, distinguish compilation, platform conversion (`-cook`), collection (`-stage`), container creation and archive. Capture each phase's log and the first failed package. A successful editor launch is not evidence for any of these phases.

## A map works in PIE but not in a package

1. Compare the effective Game Default Map with the Editor Startup Map. Inspect cook inclusion for both the launch map and the travel destination.
2. If the destination was omitted, trace its primary asset rules, soft paths and plugin mount. Do not enable cooking every map merely to hide one missing dependency.
3. If cooked but absent from stage, compare manifests, chunks and platform exclusions. If present but unreadable, verify runtime module availability and path case on the target.
4. Launch the actual staged executable without editor content paths. Test a fresh start, travel and reload. Record package identifiers, log, artifact identity and untested configurations. Distribution and signing require separate authorization.

See [cook, stage and target diagnosis](references/diagnostics.md) for phase-by-phase evidence.
