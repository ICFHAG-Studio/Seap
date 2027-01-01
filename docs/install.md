# Connect SEAP to a project

For a single task, copy the [handoff template](handoff.md). No installation is required. For the CLI, use Python 3.11+ with the standard library.

## Choose a destination

Use `python install.py PATH` for either an existing project directory or an existing [Hermes data root](install/hermes.md). Run it from the trusted SEAP checkout you want to install. The installer previews the detected destination and asks before writing. Use `--preview` to inspect the plan without writes, or `--diff` to include a local-to-incoming text comparison. The diff is not a patch or a prediction of the final merge. `--apply` explicitly skips confirmation; do not combine it with inspection or conflict-session flags.

**Using Hermes?** Before installing, check [when you need SEAP Flow Local](install/hermes.md#when-you-need-seap-flow-local). Profiles alone do not automate technical handoffs.

## Initialize the project

Run the [installer](../install.py) from your SEAP checkout with the path to your existing project:

```powershell
python install.py "D:\Projects\Example"
```

Review the file list and type `y` to install; decline to leave the target unchanged. One top-level `.uproject` selects Unreal; none selects a generic project, and multiple descriptors are rejected. No symlink, agent setup or separate initialization command is required.

### Local Git rules

In a standard Git root, the installer hides local settings under `.seap/` but keeps `.ToMerge` suggestions visible in `git status -uall`. It migrates old exclusions under `# SEAP local files` in `.git/info/exclude`. Separate project or user rules may still hide files. A `Seap` link to this checkout is excluded if present. Tracked files stay tracked. For shared settings use `--no-local-ignore` from the start. Linked worktrees and external Git directories skip these rules. Do not edit the shared `info/exclude` just to hide a link in one linked worktree; use the external checkout directly instead. To undo a change to a private exclude file, restore the previous SEAP block without disturbing other rules.

## Updates

Before switching toolkit versions, stop writers, release active project claims with their original controller and stop any affected Hermes sessions. Back up the target, including its receipt, private update state and local Git exclusions where applicable. From the new, reviewed checkout, rerun `python install.py PATH --diff`, then `python install.py PATH` to review and confirm. The command does not fetch anything. Remove `--update` from old scripts: it is no longer accepted. Use `python install.py PATH --apply` only for an intentionally non-interactive apply after review, and handle nonzero exits rather than retrying blindly.

A compatible receipt distinguishes an update from a first install. A matching transactional project receipt or matching Hermes copy delivery can report `NO_OP` without asking or writing. This is not a repair: it does not recreate removed suggestions or certify runtime behavior. Projects validate settings and the compass before committing a result, or on a no-op; use the matching adapter's `doctor` where available for delivery inspection.

SEAP compares eligible UTF-8 text against a proven upstream base, the current local text and the incoming template. If only upstream changed, it can replace unchanged local text; if only local text changed, it keeps it. If both changed, apply uses `git merge-file` (have Git on `PATH`), without a repository merge or Git index changes. Preview can report `NEEDS_MERGE` but does not run Git to resolve it. A missing local update file is not recreated. Keep the receipt and local `bases.json` together: project state is under `.seap/state/update/`, Hermes copy state under `.seap-hermes-update/` in the data root. A first one-command Hermes copy install seeds upstream text in `.seap-install.json` before a transactional update moves the base into the ledger. These are private installer files, not shared project settings or general backups.

For a compatible legacy receipt, SEAP only uses base bytes it can prove from receipt snapshots or by matching the incoming template against a recorded digest. For legacy project receipts, only the digest match is available. SEAP does not infer the base from live files. Text without a proven base stays as-is, including absence; compare it manually with a trusted older template if available. This does not repair missing required settings or a missing or invalid compass: restore or correct the project copy before applying. A missing or damaged required ledger is not a legacy receipt: stop and restore the matching state and receipt from backup. Unsupported receipts require inspection, not a forced overwrite. Recheck workflow evidence after changing the toolkit.

### Resolve a conflict or recover an interruption

- `CONFLICT` exits with status 1 and prints a session and the exact editable result paths. Markers such as `<<<<<<< LOCAL` and `>>>>>>> INCOMING` appear only in numbered `<session>/<n>.result` files under the update-state directory above, not in the live files or `.ToMerge` suggestions. No live update or receipt change is applied while a conflict is pending.
- With the same toolkit, target and selection, edit only the printed result files, keep valid UTF-8 text and remove all conflict markers. Run `python install.py PATH --continue` to validate and apply the pending update. It rejects unresolved or invalid results and changed inputs. Use `python install.py PATH --abort` to discard the pending session without changing live files; after drift, review the new inputs before starting over. Neither flag starts a new update.
- `RECOVER` means an interrupted transaction needs attention before preview, continue or abort. Keep writers and sessions stopped. Run `python install.py PATH --apply` against the same target with the matching inputs (or rerun without flags and confirm recovery). It rolls back an uncommitted write or finishes bookkeeping for a verified committed write, then exits; rerun preview separately. If recovery refuses drift, retain the journal and backups and stop. Do not delete state to clear the error. Recovery is not an undo of a completed update; for rollback use a matching pre-update backup.
- If a rerun reports `PENDING_EXCLUSIONS`, the first project install committed its files and receipt but has not recorded completion of the local Git exclusions. A toolkit fingerprint mismatch stops before settings validation, prompting or writing, even with `--preview` or `--diff`. From the matching toolkit, run `python install.py PATH --preview` against the same project and original private Git directory. Review the plan, then rerun without `--preview` and confirm, or use `--apply`. This completes only the exclusions and receipt bookkeeping; it does not reinstall files or apply a toolkit update. With matching inputs, `--no-local-ignore` leaves the step pending without accessing Git metadata. If the original Git directory is missing or changed, stop rather than editing the receipt. Older receipts without a pending marker cannot resume this step, and ordinary updates do not repair exclusions. Preview again after completion to inspect any toolkit update.

### Existing files

On first install, a differing pre-existing project file is left in place and may get an adjacent suggestion, for example `docs/task-compass.md.ToMerge`. Compare the two, copy the parts you want into the original and remove the suggestion when finished. Identical text, including LF/CRLF variations, needs no copy. Updates do not refresh or recreate `.ToMerge` files, even if they are stale. A matching pre-existing file is not thereby installer-owned, and accepting a merge is not permission for uninstall to delete it. Invalid settings must be corrected before installation.

Open `.seap/README.md` for the [settings guide](../pipeline/defaults/README.md). `AGENTS.md.ToMerge` is a suggestion only, even when no `AGENTS.md` exists. Edit [project settings](workflow.md#project-settings) in the target project. Keep your own `AGENTS.md`. Updates leave `.seap/.gitignore` and local Git exclusions alone. There is no dedicated generic `doctor` or uninstaller: check with the shared installer and use your backup and install record to undo only changes you intend to remove. For Unreal use the matching uninstaller below.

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
