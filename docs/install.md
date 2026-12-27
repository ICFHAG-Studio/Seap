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

In a standard Git root, the installer hides local settings under `.seap/` but keeps `.ToMerge` suggestions visible in `git status -uall`. It migrates old exclusions under `# SEAP local files` in `.git/info/exclude`. Separate project or user rules may still hide files. A `Seap` link to this checkout is excluded if present. Tracked files stay tracked. For shared settings use `--no-local-ignore` from the start. Linked worktrees and external Git directories skip these rules. Do not edit the shared `info/exclude` just to hide a link in one linked worktree; use the external checkout directly instead. To undo a change to a private exclude file, restore the previous SEAP block without disturbing other rules.

## Updates

After changing the toolkit, stop writers, release active claims and back up the previous toolkit, settings, receipt and exclusions. Run the same installation command again. An Unreal receipt with a different distribution fingerprint triggers an update automatically; a matching installation is checked without recreating dismissed suggestions. `--update` remains available to force reconciliation.

Review the proposed changes before confirming. This does not fetch updates or modify agent profiles. For a compatible Unreal receipt it creates missing templates and refreshes the receipt. Existing files stay in place; outdated or edited templates become project-owned. Existing comparison copies may contain older suggestions: finish or set them aside before updating. Generic projects repeat initialization. Incompatible versions or invalid settings require manual migration. Recheck evidence after changing the toolkit. For rollback restore the matching backup and remove only newly created files after inspection.

### Existing files

If a project file differs from a template, SEAP leaves it in place and offers the template alongside it, for example `docs/task-compass.md.ToMerge`. Compare the two, copy the parts you want into the original and remove the comparison file when finished. Existing comparison files are never overwritten. Identical text, including LF/CRLF variations, needs no copy. Invalid settings must be corrected before installation.

Open `.seap/README.md` for the [settings guide](../pipeline/defaults/README.md). `AGENTS.md.ToMerge` is a suggestion only, even when no `AGENTS.md` exists. Edit [project settings](workflow.md#project-settings) in the target project. Keep your own `AGENTS.md`. To undo a generic initialization, remove only the newly created files you no longer need. For an Unreal installation use the matching uninstaller below.

## Optional integrations

- [Hermes profiles and skills](install/hermes.md) — use the same command with the Hermes home instead of a project.
- [Unreal project](install/unreal.md) — inspection, templates, verification and removal.

## Use a verified external checkout

Keep SEAP outside the project checkout. Obtain it from a trusted source and verify the full Git commit and tree against the reviewed pair; stop on a mismatch or any local changes. With Python 3.11+, run the CLI directly from that checkout. For example, in a POSIX shell set `SEAP` and `PROJECT` to the absolute paths of the external checkout and project Git root:

```sh
git -C "$SEAP" rev-parse HEAD 'HEAD^{tree}'
git -C "$SEAP" status --porcelain --untracked-files=all
```

Expect the reviewed pair and no status entries. Only then inspect the CLI and project install plan:

```sh
(cd "$SEAP" && python -B -m pipeline --project "$PROJECT" --help &&
  python -B install.py "$PROJECT" --preview)
```

Expect CLI help followed by the detected project and its proposed changes, without writes. If the destination or plan is unexpected, stop and correct the inputs before applying anything.

**Optional local development link.** From a standalone project Git root, use the exact name `Seap` at an unused path. Point it to the verified external checkout. Changes there are visible immediately. Do not add the link to Git. On Windows, if your session cannot create symlinks, skip the link and run the CLI directly.

```powershell
New-Item -ItemType SymbolicLink -Path Seap -Target 'D:\Tools\Seap'
```

On macOS or Linux, with `SEAP` set as above, use `ln -s "$SEAP" Seap`. Confirm that `Seap` resolves to the reviewed checkout and, after applying the project installer with local exclusions enabled, that `git check-ignore -- Seap` prints `Seap`. If links are unavailable or the path cannot be kept local, use the CLI directly. To undo, remove only the link you created, not its target. See the [migration note](install/submodule.md) for older delivery setups.

## Pin the distribution

For CI and QA, use a clean copy pinned to the reviewed commit and tree, not a link to a mutable development checkout. Use Hermes copy mode. From the pinned source, preview the dedicated [Hermes](install/hermes.md) or [Unreal](install/unreal.md) installer without `--apply`. Check the destination and record its `distribution` fingerprint. Stop concurrent writers, repeat the same command with `--expect-distribution FINGERPRINT --apply`, then run `doctor` with the matching inputs. On a mismatch, stop and preview the approved source again; do not remove the guard. Keep the matching checkout, settings and receipt for removal. A distribution fingerprint checks contents, not permissions, and is not a [workflow plan pin](workflow.md#check-the-evidence). When moving to a new toolkit, record its fingerprint and obtain a fresh plan pin and evidence for any workflow gate.
