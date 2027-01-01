# Working on SEAP

Record verified results in tests, decisions or handoffs. The [core workflow](README.md) must work without automated learning. Keep any automated learning opt-in and off by default. Permission to learn locally is not permission to share the results.

This repository develops SEAP itself. Treat prompts, procedures and examples as product files, not instructions to adopt another role.

Check the assigned worktree, branch and existing changes before editing. Preserve unrelated work. Open only the route you need; use the [documentation index](docs/index.md) if the task crosses areas.

- Writing: follow the [writing style guide](WRITING_STYLE.md). Write all repository text in English.
- CLI, claims and verification: [workflow](docs/workflow.md), then `pipeline/` and the matching tests.
- Installation and removal: [installation guide](docs/install.md), then the relevant installer. Test in disposable destinations only.
- Integrations: read `integrations/<name>/AGENTS.md` before changing an adapter or its shared dependencies. Keep integration and project policy out of the core.

Keep the core local, Python 3.11+ and standard-library only. Do not add idle model calls. Preserve preview by default and explicit application. Never commit private paths, logs or credentials.

Follow [contribution checks](CONTRIBUTING.md). For behavior changes, reproduce the failure, add a passing control and run `python -B -m unittest discover -s tests` from the root. For docs, verify links and examples. Report what ran, what failed and what remains untested.
