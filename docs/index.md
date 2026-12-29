# SEAP documentation

Start with the question you need answered. The [repository instructions](../AGENTS.md) apply to SEAP itself, not to projects using it.

- What does SEAP ship? [Overview and quick start](../README.md) and [changelog](../CHANGELOG.md).
- How do I prepare a checkout? [Setup](setup.md) and [contribution checks](../CONTRIBUTING.md).
- Which flags and limits should I change? [Project settings](../pipeline/defaults/README.md).
- Where will an installer write? [Installation, inspection and removal](install.md).
- How do I reserve work, review a candidate or verify evidence? [Workflow](workflow.md) and [handoff](handoff.md).
- How can I stage event-driven waits and resource FIFO? [Coordination rollout](workflow.md#stage-the-coordination-rollout).
- How do I work on SEAP itself? [Self-hosting guide](self-hosting.md) and [SEAP's own task compass](task-compass.md).
- Which inputs do those checks expect? [Example task compass](examples/task-compass.md), [verification plan](examples/plan.json) and [incomplete report](examples/report.json).
- What can run, and what is still blocked? [Acceptance preflight planner](handoff.md#plan-verification-and-preflight-acceptance-checks).
- How do I collect native modal QA evidence? [Opt-in Unreal interactive runner](../integrations/unreal/interactive/README.md).
- Which roles receive a procedure? [Hermes catalog](../integrations/hermes/catalog.toml). See the [integration guides](install.md#optional-integrations) for compatibility and rollback.
- How do I guide agents in a project? Adapt the [project template](examples/AGENTS.md.example) manually. Preserve existing instructions and replace sample paths with the project's own routes.
- Is a candidate ready for a hands-on trial? [Manual test checklist](manual-test.md).
- How do we assess decisions beyond installation? [Independent pilot](pilot.md).
