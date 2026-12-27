# Project settings

Start here after installation. Edit the two TOML files in the project, not in the toolkit. Keep both files and the existing section names. No routing setup is needed to get started.

## features.toml

Use `true` or `false` under `[features]`.

| Flag                 | Default | Effect                                                                                                        |
| -------------------- | ------- | ------------------------------------------------------------------------------------------------------------- |
| `parallel_writes`    | `true`  | Allow concurrent non-conflicting standard claims. Set `false` to limit standard claims to one writer.         |
| `build_batching`     | `true`  | Allow compatible tasks to share one build. Does not start a build.                                            |
| `editor_integration` | `false` | Allow selection of the optional editor pack. Does not grant access or start an editor.                        |
| `workflow_review`    | `false` | Permit an explicit local review of a verification report. No background jobs, model calls or automatic edits. |

From the toolkit run `python -m pipeline --project PATH review-workflow --plan PLAN.json --report REPORT.json --approved-pin PIN`. Omit the pin only for the synthetic examples. A successful command means the analysis ran, not that the work passed. Review suggestions manually; use `verify` for the actual gate. Older files without the flag default to disabled.

## seap.toml

| Section     | Key                  | Default | Effect                                                                                              |
| ----------- | -------------------- | ------- | --------------------------------------------------------------------------------------------------- |
| `language`  | `conversation`       | `en`    | Chat language for newly rendered profiles, e.g. `ru`.                                               |
| `language`  | `tasks`              | `en`    | Task language, independent of chat. Pass this folder via `--config-dir` when installing profiles.   |
| `workspace` | `max_parallel_tasks` | `3`     | Upper bound on concurrent standard claims when parallel writes are enabled, and on isolated claims. |
| `workspace` | `min_free_gib`       | `30`    | Free disk space to retain after estimated costs and reservations.                                   |
| `workspace` | `max_worktrees`      | `2`     | Limit used when evaluating an additional checkout, not a claim cap.                                 |
| `build`     | `max_batch_tasks`    | `3`     | Largest group of compatible tasks.                                                                  |
| `build`     | `batch_wait_seconds` | `120`   | How long to wait for the group before replanning.                                                   |
| `build`     | `timeout_seconds`    | `3600`  | Deadline for an external build runner to enforce.                                                   |

## Write coordination

`init` seeds these defaults for new projects without overwriting existing settings. Under project policy, non-conflicting standard claims can share a checkout with one Git owner. Independent board writers using `claim --isolated` still need separate named linked worktrees.

Use only `docs/task-compass.md`. Every row has seven columns: Task domain, Required, Main Implementation area, Tags, Paths, Depends, Resources. Separate multiple entries in the last four cells with commas. Use lowercase tags and resource identifiers, repository-relative paths and exact domain names for dependencies. Dependencies add constraints, not write access. No tags or no writable paths means no direct claim. Migrate older tables before claiming work and remove all route tables from `seap.toml`.
