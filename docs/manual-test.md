# Manual test checklist

Use a disposable checkout, a new Hermes data root and a synthetic project. Do not point either installer at a live team, game or board. No model, engine, runner or network is required for the offline steps. Stop at the first unexpected result and record the command, exit code, stdout, stderr and exact candidate. If an update was interrupted, follow [recovery](install.md#resolve-a-conflict-or-recover-an-interruption) before attempting another update.

## One-command install and update

From the unpacked candidate in PowerShell, set `TMPDIR` to an existing disposable scratch directory if it is not already set. Keep Git on `PATH`. These commands exercise install and no-op without starting Hermes or Unreal:

```powershell
if (-not $env:TMPDIR) { throw 'Set TMPDIR to a disposable scratch directory first' }
$probe = Join-Path $env:TMPDIR ('seap-update-' + [guid]::NewGuid())
$project = Join-Path $probe 'project'
$homeProbe = Join-Path $probe 'home'
New-Item -ItemType Directory -Path $project, $homeProbe | Out-Null
python -B install.py $project --diff
python -B install.py $project --apply
python -B install.py $project
python -B install.py $homeProbe --hermes --roles reviewer --packs core --preview
python -B install.py $homeProbe --hermes --roles reviewer --packs core --apply
python -B install.py $homeProbe
```

Expect the inspection runs to leave their destinations empty, then install to create the project receipt and a reviewer-only Hermes home, respectively. Both final reruns should report `NO_OP` without writing or prompting. On a separate fresh target repeat without `--apply` and decline; expect no writes.

For the update cases, use fixture toolkits and targets under scratch, not edits to the candidate checkout. The [project](../tests/test_install_update.py), [Hermes](../tests/test_hermes_update.py) and [transaction](../tests/test_update_session.py) regression tests provide reproducible fixtures. Check the following outcomes:

- Change upstream and local text on different lines. Review `--diff` and decline once; both runs must leave the target unchanged. Apply, then repeat with a second upstream revision. Confirm both changes survive and the next rerun is a no-op. For a legacy receipt without a proven base, confirm that the local path is preserved rather than adopted for removal.
- Change the same line on both sides. Apply must report `CONFLICT` with a numbered `.result` path and leave live files and the receipt unchanged. Abort once, then reproduce the conflict. Confirm `--continue` rejects markers and live drift. With the original inputs intact, edit only the result and continue, then check the applied text and ownership with the matching adapter. Check that existing `.ToMerge` suggestions are untouched by the update.
- Use the interruption fixture in the regression tests. Expect a read-only `RECOVER` result from preview, then rollback when the receipt was not committed. Verify the retained content before rerunning preview. Do not interrupt or alter a live installation to test recovery.
- For Hermes, check that omitted selection is inherited, changed selection and linked delivery are rejected by the shared update path, and `doctor`/`uninstall` distinguish accepted local text from unchanged removable files. For Unreal, confirm an edited or pre-existing file survives uninstall.

## Pinned delivery and workflow checks

From the unpacked candidate in PowerShell:

```powershell
python -B -m unittest discover -s tests
# Expect OK. Make a fresh destination for this run.
$lab = Join-Path $env:TMPDIR ('seap-' + [guid]::NewGuid())
$team = Join-Path $lab 'team'
$game = Join-Path $lab 'Example'
New-Item -ItemType Directory -Path $game | Out-Null
Set-Content -Encoding ascii (Join-Path $game 'Example.uproject') '{}'
python installers/install_hermes.py --home $team
python installers/install_unreal_project.py --project $game
```

1. Compare both preview fingerprints and destinations. Use the same reviewed fingerprint for `--expect-distribution` when applying (see [installation](install.md)). Run `doctor` for each destination. Inspect the eleven rendered `SOUL.md` files under `$team/profiles`, the routes for a specialist and the repository-owned project files. This checks delivery, not operator consent or model behavior.
2. In this disposable home only, change a profile's auto-load setting. Hermes installer `doctor` should list `unverified_configs`; do **not** mark the team ready. Follow [effective settings checks](install/hermes.md#hermes-profile-settings-and-ownership). Do not run a chat or dispatch to test file discovery.
3. In a fresh Git project commit the installed Unreal files, clone with `core.autocrlf=true`, run project doctor there, then preview and apply uninstall in the clone. Clean text with Windows line endings remains owned and removable. Repeat with one real content edit and a separately pre-existing custom file: neither may be removed.
4. Use a verified external checkout and a separate disposable Git project with no `Seap` link. Follow the [direct CLI and preview example](install.md#use-a-verified-external-checkout); expect no project writes. If testing the optional link, use exactly `Seap` in a standalone Git root and confirm it stays untracked and ignored with local exclusions enabled. In a disposable linked worktree, confirm the shared `info/exclude` stays unchanged. For CI and QA repeat from a [pinned copy](install.md#pin-the-distribution), without Hermes `--linked`. A wrong distribution fingerprint must stop apply without writes; the reviewed fingerprint must allow install and `doctor`. If the fixture has unrelated gitlinks, verify they remain unchanged.
5. Follow the [verification workflow](workflow.md) with a frozen group and an independently recorded plan pin. Review the combined diff and interactions, use one compatible build, then check each required scenario. Matching project/build/QA observations may pass; a different or ambiguous descriptor must not pass. Missing a required interaction is not success. A synthetic report tests the verifier, never the game.
6. Before a real board operation, compare the actual gate policy with the [delivered exact-pair procedure](../skills/seap-kanban/references/exact-pair.md). If the installed role names or permissions do not match, stop at a manual handoff. Do not remove a gate to make dispatch work.
7. Preview and apply both uninstallers with the source, options and destinations matching the current receipts. Check preserved files and any drift that blocks removal. Use matching pre-update backups for rollback, not uninstall.

**Separate decision:** the [blinded role pilot](pilot.md), UE builds and runtime tests, real board dispatch, deployments and publication are not part of this checklist. A passing offline run does not approve them.
