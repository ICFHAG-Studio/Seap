# SEAP

![SEAP — Software Engineering Agent Pipeline. A sun dissolves into pixels over a turquoise sea.](assets/brand/seap-social.svg)

**Software Engineering Agent Pipeline** · pronounced _seep_ (/siːp/)

SEAP is an engineering framework for the coding agents you already use. It gives developers and reviewers a shared way to describe a change, set its boundaries and decide what evidence would show it worked.

**Design preview.** The handoff template and worked example are ready to use. Agent integrations, an installer and automated verification are not available yet.

## Why SEAP?

A build can pass while a player still joins a match without a character. SEAP asks the agent to report those two results separately: **build passed; multiplayer behavior not tested**. The next person knows exactly what remains to check.

- **Keep project decisions in the project.** Use your own architecture, vocabulary and permission rules. Share the verification method, not a particular game's assumptions.
- **Use only the steps the change needs.** A documentation fix may need a preview and a link check. A multiplayer change may need a second client and an independent reviewer.
- **Make the result reproducible.** Record the revision, environment, action and observation. Distinguish a failed check from a check that never ran.
- **Control model usage.** The templates work with a single assistant, a team or a human reviewer. They trigger no background model calls. Your AI client's settings and costs still apply.

## Getting started

Copy the [handoff template](docs/handoff.md) into an issue or coding session. Replace the example with one behavior from your project. No installation is required.

The [Unreal Engine example](docs/handoff.md#example-a-player-joins-a-running-match) shows what to report when only the build has been checked.

## Safety and responsibility

> SEAP and AI tools can both make mistakes. Review commands, permissions and changes before accepting them. Back up your work, limit access to private data, set spending limits and verify results independently.

Mistakes can cause data loss, disclosure of confidential information or unexpected charges. SEAP is provided **as is**. The warranty disclaimer and limitations of liability in [Apache 2.0, sections 7–9](LICENSE) apply subject to applicable law.

## Contributing

[Report a problem or suggest an improvement](https://github.com/ICFHAG-Studio/Seap/issues/new/choose), or read the [contribution guide](CONTRIBUTING.md) before sending a pull request. For sensitive issues, use the [private reporting channel](.github/SECURITY.md).

The optional Markdown workflow uses Node.js 22.9+ with compatible npm 10 or 11 and Prettier 3.8.1. The optional Git hook also needs Git 2.9+ and Bash 4.4+. See [local setup](docs/setup.md) for commands and tested versions.

## Support SEAP

Share a reproducible example, improve the documentation or star the repository. If GitHub displays a **Sponsor** button, you can also support the maintainer, [@Segitaru](https://github.com/Segitaru), directly. Financial support is voluntary and never required to use or contribute to SEAP.

## License and attribution

Copyright 2026 [Anatoly (@Segitaru)](https://github.com/Segitaru). SEAP is a project of [ICFHAG Studio](https://github.com/ICFHAG-Studio).

Code and documentation are licensed under the [Apache License 2.0](LICENSE). [Separate terms](assets/brand/BRANDING.md) apply to the artwork.

When distributing a derivative work, include a readable copy of the applicable attribution from [NOTICE](NOTICE) as described in section 4(d). A separate promotional link or GitHub fork is not required.
