# SEAP

![SEAP — Software Engineering Agent Pipeline. A sun dissolves into pixels over a turquoise sea.](assets/brand/seap-social.svg)

**Software Engineering Agent Pipeline** · pronounced _seep_ (/siːp/)

SEAP helps you automate software development with a team of AI agents, from planning a feature to reviewing, testing and integrating the change.

You set the goal and boundaries. Agents coordinate the work, consult each other and ask you for clarification only when a decision requires your input.

## Why SEAP?

- **Save development time.** Agents work in parallel when possible and follow dependencies when they need to.
- **Build once, test together.** Group compatible changes into a single build and QA pass instead of rebuilding the project for every task.
- **Reduce interruptions.** Agents resolve technical questions among themselves without relying on you to coordinate every step.
- **Keep control.** Your project defines permissions, approval requirements and verification rules. No background model calls or automatic learning are required.

<details>
<summary>See how it works</summary>

Suppose a full build takes 30 minutes. If contact import and export can share a build, the team saves half an hour on a single build machine. That saving holds whether agents work in parallel or one task has to wait for the other.

```mermaid
sequenceDiagram
    actor U as You
    participant T as Coordinator
    participant D as Developers
    participant A as Architect
    participant V as Review and QA
    U->>T: Add contact import and export
    T->>D: Agree on the format and checks
    D->>A: How do we handle duplicates?
    opt Only if the team needs your decision
        A->>U: Merge or keep both contacts?
        U-->>A: Keep both
    end
    A-->>D: Confirm the duplicate rule
    par When independent
        D->>T: Submit importer
    and In parallel
        D->>T: Submit exporter
    end
    T->>V: Review both changes together
    Note over T,V: One build, one QA pass for both tasks
    loop If a check fails
        V-->>D: Report the failed check
        D->>V: Submit the fix for review and retesting
    end
    V-->>T: Import, export and round trip passed
    T-->>U: Report results and integration status
```

QA records separate results for import, export and the round trip. A code fix requires a fresh review, build and test run.

Automatic handoffs require a [compatible agent setup](docs/install/hermes.md#when-you-need-seap-flow-local). You can also start with [manual handoffs](docs/handoff.md).

</details>

## What's included

- Templates for assigning work, reviewing changes and reporting test results.
- A local CLI to reserve files and shared resources across Git worktrees and check reports against a test plan.
- Optional [Hermes profiles and procedures](docs/install/hermes.md) for eleven roles.
- Optional [Unreal Engine tools](docs/install/unreal.md) for project setup and verification.

## Getting started

Copy the [handoff template](docs/handoff.md) into an issue or coding session. Describe one outcome and the check that would prove it. No installation is required.

For repeatable checks, follow the [project workflow](docs/workflow.md). To connect SEAP to your project or agent tools, see [installation](docs/install.md).

## Safety and responsibility

> SEAP and AI tools can both make mistakes. Review commands, permissions and changes before accepting them. Back up your work, limit access to private data, set spending limits and verify results independently.

Mistakes can cause data loss, disclosure of confidential information or unexpected charges. SEAP is provided **as is**. The warranty disclaimer and limitations of liability in [Apache 2.0, sections 7–9](LICENSE) apply subject to applicable law.

## Contributing

[Report a problem or suggest an improvement](https://github.com/ICFHAG-Studio/Seap/issues/new/choose), or read the [contribution guide](CONTRIBUTING.md) before sending a pull request. For sensitive issues, use the [private reporting channel](.github/SECURITY.md).

See [local setup](docs/setup.md) for contributor tools and the [changelog](CHANGELOG.md) for version history.

## Support SEAP

Share a reproducible example, improve the documentation or star the repository. If GitHub displays a **Sponsor** button, you can also support the maintainer, [@Segitaru](https://github.com/Segitaru), directly. Financial support is voluntary and never required to use or contribute to SEAP.

## License and attribution

Copyright 2026 [Anatoly (@Segitaru)](https://github.com/Segitaru). SEAP is a project of [ICFHAG Studio](https://github.com/ICFHAG-Studio).

SEAP code and documentation are licensed under the [Apache License 2.0](LICENSE). [Separate terms](assets/brand/BRANDING.md) apply to the artwork.

When distributing a derivative work, include a readable copy of the applicable attribution from [NOTICE](NOTICE) as described in section 4(d). A separate promotional link or GitHub fork is not required.
