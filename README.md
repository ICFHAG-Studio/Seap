# SEAP

![SEAP — Software Engineering Agent Pipeline. A sun dissolves into pixels over a turquoise sea.](assets/brand/seap-social.svg)

**Software Engineering Agent Pipeline** · pronounced _seep_ (/siːp/)

SEAP is an engineering framework for the coding agents you already use. It gives developers and reviewers a shared way to describe a change, set its boundaries and decide what evidence would show it worked.

**Think → Do → Verify → Preserve.** Define the outcome and how to check it. Make the change. Test it against that outcome. If it falls short, revisit the plan or implementation. Preserve what worked in a regression test, a documented decision or a reproducible handoff.

## Why SEAP?

An importer and an exporter can pass their own tests and still lose a field when used together. SEAP asks the team to name that round-trip check before implementation and report it separately. If nobody ran it, the reviewer knows exactly what remains open.

- **Keep project decisions in the project.** Share the verification method without imposing one team's architecture or permissions on another.
- **Match the checks to the risk.** A link check may be enough for a typo. A data migration needs evidence that existing records survive.
- **Control model usage.** The workflow requires no background model calls or automatic learning. Sharing a proven practice is a separate decision from sharing session history.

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
