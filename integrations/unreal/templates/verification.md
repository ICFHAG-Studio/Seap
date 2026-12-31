# Unreal verification handoff

For every Unreal verification run, publish a durable evidence package before handing off. Run builds and checks in the assigned worktree; it is an execution location, not the evidence store. Resolve `<primary>` from the project's registered primary Unreal project root and confirm its descriptor and registration. Do not infer it from the current directory or the linked worktree's Git top level. In a nested project, use the registered Unreal project directory in the primary checkout, not its enclosing Git root.

The producer or an authorized coordinator publishes to `<primary>/Saved/Reports/<task-id>/run-<run-id>/` using a new run directory. Do not overwrite or reuse a run directory. This rule grants no write access. If the primary or publication rights cannot be confirmed, stop the handoff and ask the authorized coordinator to resolve it.

Include a readable report and a manifest. For each acceptance criterion record:

- Exact command and inputs: candidate commit and tree, descriptor, target, and observed engine/build configuration where applicable.
- The observed SHA-256 of the tested artifact, not an expected digest copied from a plan. Identify which artifact was actually loaded when relevant.
- The corresponding retained log path relative to the package and its line or range. Hash retained files with SHA-256 in the manifest and map them to the criteria they support.
- The observation and result (`PASS`, `FAIL`, `BLOCKED` or `NOT RUN`). Give reasons for missing checks or evidence; a preview or a process start is not a pass.

Copy only the relied-on, safe logs, traces, screenshots or scripts into the private evidence store; don't copy all of `Saved` or copy secrets or customer data. If a needed attachment cannot be retained safely, say so and arrange an approved alternative. Do not delete source files or change worktree preservation procedures.

Before handoff, read the report and verify the manifest hashes and evidence references from the primary package. No reference needed to review the result may depend on a retired execution worktree. Attach the report and manifest or an approved archive when needed for reviewer access or retention; an ignored directory is not a backup.
