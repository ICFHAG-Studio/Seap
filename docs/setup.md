# Local setup for SEAP contributors

The [handoff template](handoff.md) is plain text. No account, API key, AI client or package installation is required to read it. This guide covers **editing the repository**, not installing an agent.

For project initialization and optional integrations, see [installation](install.md).

## Tools by task

The baseline below is a support target, not a claim that every older version fails or that every combination was tested. Use a maintained release with security updates.

- **Read or copy examples:** no tools required. Use a current Git client if you want a clone.
- **Format Markdown:** Node.js 22.9 or newer with a compatible npm 10 or 11. Prefer a supported LTS release and its bundled npm. The project pins Prettier **3.8.1** for consistent output. [Prettier itself](https://registry.npmjs.org/prettier/3.8.1) has a lower Node requirement; also check the [npm version's Node requirements](https://registry.npmjs.org/npm/11.11.0).
- **Enable the optional pre-commit hook:** also use Bash 4.4+ and Git with [core.hooksPath](https://github.com/git/git/blob/v2.9.0/Documentation/RelNotes/2.9.0.txt) (introduced in 2.9). Git Bash is included in Git for Windows. If you lack a suitable shell or use another hook manager, use the manual check instead.

Tested on Windows with Git 2.56.1.windows.1, Bash 5.3.15, Node.js 24.14.1, npm 11.11.0 and Prettier 3.8.1. These are **not** all minimum versions.

## Check Markdown without enabling hooks

Run from the root of a trusted checkout. The first `npm exec` may fetch the pinned formatter into the npm cache. No global installation or settings change is necessary.

```sh
git --version
bash --version
node --version
npm --version
npm exec --ignore-scripts --yes --package=prettier@3.8.1 -- prettier --version
npm exec --offline --ignore-scripts --yes --package=prettier@3.8.1 -- prettier --check "**/*.md"
```

To format one file, use `--write README.md` in place of `--check "**/*.md"`. Review the result before staging. If the cache is cleared, repeat the first `npm exec` command with network access. Markdownlint is a separate, optional editor check configured by `.markdownlint.json`.

## Enable the hook in this clone only

Read [the hook](../.githooks/pre-commit) before opting in. Check for existing settings and inspect the hooks directory printed by Git:

```sh
git config --show-origin --get core.hooksPath
git rev-parse --git-path hooks
```

No output from the first command normally means there is no override. If a hooks path or custom hooks already exist, **stop** and use the manual check. Otherwise:

```sh
git config --local core.hooksPath .githooks
git config --local --get core.hooksPath
```

The last command should print `.githooks`. This applies to the repository, including its linked worktrees, not other repositories. Review changes to `.githooks/` before working on another branch. On Unix the hook needs executable mode; if it is missing, use the manual check and notify the maintainer.

On commit, the hook checks staged Markdown paths. If a selected file has unstaged changes, it stops before formatting. Otherwise it runs Prettier offline on the working copies. When edits are needed, the commit stops: inspect `git diff`, stage only the intended changes and retry. The hook does not stage files.

## Undo

If the local value is still `.githooks` and you started without a local override, remove only this clone's setting:

```sh
git config --local --unset core.hooksPath
```

No change to your global Git configuration, editor or shell profile is needed. Return to [contributing](../CONTRIBUTING.md).
