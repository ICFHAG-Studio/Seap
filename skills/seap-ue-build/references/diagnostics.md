# Build and log triage

Match the UBT invocation in the fresh log to this checkout, descriptor, engine, target and configuration. A zero-exit wrapper with no matching invocation, another checkout's shared log or a crash GUID without a crash event proves nothing about this build. For a packaged dedicated server check three things separately: the project's `TargetType.Server`, installed engine support for that platform/target, and the `.target` receipt identifying the staged binary. Then run a client join against that binary. Editor `-server` and listen-server runs are different controls; if the packaged target is unavailable, record that scenario NOT RUN.

Before building a fresh LFS checkout, verify that a required asset is the real binary, not an LFS pointer. If it is missing, provision it through the approved project workflow before diagnosing a failed cook.

If the active pre-commit hook formats files, compare the committed tree with the reviewed tree. Inspect changes and repeat the affected review and checks on the new candidate; whitespace-stripped digests do not prove equivalence.

For failed CI capture the earliest causal error with target, toolchain and revision, not just the wrapper exit. Split UHT parsing, compiler, linker, cook, mount and runtime failures. Compare a known-good revision on the same runner before invalidating caches. For a crash match symbols to the loaded image and correlate threads with timestamps. Check executable and log flags in this build. Repeat the smallest failing stage then required downstream checks, preserving redacted logs and first failure.
