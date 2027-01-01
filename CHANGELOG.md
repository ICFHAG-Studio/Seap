# Changelog

## Unreleased

## 0.1.0

First public preview of SEAP. Start with the [handoff template](docs/handoff.md) or use the local CLI with Python 3.11 or later.

### Project workflow

- Use a [task compass](docs/workflow.md#reserve-files-and-shared-resources) to identify the files, dependencies and resources a task needs. Reserve work across Git worktrees. For shared resources, teams can opt into a first-in, first-out queue.
- Check test prerequisites before implementation. Compare review and QA reports against an agreed revision and test plan, including interactions between tasks. SEAP checks the reports; it does not run the tests for you.
- Preview an approved [fast-forward](docs/workflow.md#fast-forward-a-verified-change-and-remove-its-worktree). On request, SEAP runs the target checks, saves the evidence and removes the source worktree without deleting its branch.
- Use [next_step](docs/workflow.md#what-to-do-when-a-task-is-waiting-or-needs-a-retry) to identify who can unblock a task without changing the board.

### Installation and updates

- Preview and [install project files](docs/install.md) or Hermes profiles with `python install.py PATH`.
- Rerun the installer to update supported copies. Review local changes with `--diff` and resolve conflicts in separate files before applying the update.

### Optional integrations

- [Hermes](docs/install/hermes.md) includes eleven roles. Installing profiles does not enable automatic handoffs or change dispatcher permissions.
- [SEAP Flow Local](integrations/hermes/coordination/README.md#local-worker-plugin) lets agents ask a teammate for help and resume work after a verified answer. Team mode requires the supported Hermes 1.1.2 revision and explicit enrollment. In preview, the team handles delivery and resumption manually.
- [Unreal Engine](docs/install/unreal.md) includes project templates and verification tools. The [interactive runner](integrations/unreal/interactive/README.md) collects supporting evidence, not a complete QA report.
