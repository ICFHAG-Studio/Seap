# Connect SEAP to a project

For a single task, copy the [handoff template](handoff.md). No installation is required. For the CLI, use Python 3.11+ with the standard library.

## Choose a destination

Use `python install.py PATH` for either a project or an existing [Hermes data root](install/hermes.md). The installer previews the detected destination and asks before writing. For Hermes only, `--force` replaces conflicting role and skill files after backup; host settings remain separate.

## Initialize the project

Run the [installer](../install.py) from your SEAP checkout with the path to your existing project:

```powershell
python install.py "D:\Projects\Example"
```

Review the file list and type `y` to install. The installer detects one top-level `.uproject`, otherwise uses generic settings when none is present, and checks the result. No symlink, agent setup or separate initialization command is required. Use `--preview` to inspect only or `--apply` for an explicit non-interactive install.

### Local Git rules

In a standard Git root, the installer hides local settings under `.seap/` but keeps `.ToMerge` suggestions visible in `git status -uall`. It migrates old exclusions under `# SEAP local files` in `.git/info/exclude`. Separate project or user rules may still hide files. A `Seap` link to this checkout is excluded if present. Tracked files stay tracked. For shared settings use `--no-local-ignore` from the start. Nested projects and external Git directories skip these rules. To undo, restore the previous SEAP block without disturbing other rules.

## Updates

After changing the toolkit, stop writers, release active claims and back up the previous toolkit, settings, receipt and exclusions. Run the same installation command again. An Unreal receipt with a different distribution fingerprint triggers an update automatically; a matching installation is checked without recreating dismissed suggestions. `--update` remains available to force reconciliation.

Review the proposed changes before confirming. This does not fetch updates or modify agent profiles. For a compatible Unreal receipt it creates missing templates and refreshes the receipt. Existing files stay in place; outdated or edited templates become project-owned. Existing comparison copies may contain older suggestions: finish or set them aside before updating. Generic projects repeat initialization. Incompatible versions or invalid settings require manual migration. Recheck evidence after changing the toolkit. For rollback restore the matching backup and remove only newly created files after inspection.

### Existing files

If a project file differs from a template, SEAP leaves it in place and offers the template alongside it, for example `docs/task-compass.md.ToMerge`. Compare the two, copy the parts you want into the original and remove the comparison file when finished. Existing comparison files are never overwritten. Identical text, including LF/CRLF variations, needs no copy. Invalid settings must be corrected before installation.

Open `.seap/README.md` for the [settings guide](../pipeline/defaults/README.md). `AGENTS.md.ToMerge` is a suggestion only, even when no `AGENTS.md` exists. Edit [project settings](workflow.md#project-settings) in the target project. Keep your own `AGENTS.md`. To undo a generic initialization, remove only the newly created files you no longer need. For an Unreal installation use the matching uninstaller below.

## Optional integrations

- [Hermes profiles and skills](install/hermes.md) — use the same command with the Hermes home instead of a project.
- [Unreal project](install/unreal.md) — inspection, templates, verification and removal.

## Optional ways to share the toolkit

Run from your project root. Use an unused path for `seap`.

**Local development: symlink.** Point to a trusted checkout. Changes there take effect immediately. Keep this machine-specific link out of Git.

```powershell
New-Item -ItemType SymbolicLink -Path seap -Target 'D:\Tools\Seap'
```

On macOS or Linux: `ln -s /path/to/Seap seap`. If links are unavailable, run the CLI directly from your checkout.

**Shared project: submodule.** Use a repository with the same Git object format as your project. Replace `SEAP_URL` and `REVIEWED_COMMIT` with the repository URL and approved commit ID. If the formats differ, see [SHA-256 to SHA-1 delivery](install/submodule.md).

```sh
git submodule add SEAP_URL seap
git -C seap checkout --detach REVIEWED_COMMIT
git add .gitmodules seap
```

Review and commit both entries together. Other contributors run `git submodule update --init -- seap` to get the recorded version.

## Pin the distribution

Preview the chosen installer without `--apply`. Check the destination and `distribution` fingerprint. Stop concurrent writers, repeat with `--expect-distribution FINGERPRINT --apply`, then run `doctor`. Keep the matching checkout, settings and receipt for removal. A fingerprint checks contents, not permissions.
