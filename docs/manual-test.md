# Manual test checklist

Use a disposable checkout, a new Hermes data root and a synthetic project. Do not point either installer at a live team, game or board. No model, engine, runner or network is required for the offline steps. Stop at the first unexpected result and record the command, exit code, stdout, stderr and exact candidate. Do not continue from a partly applied installation.

From the unpacked candidate in PowerShell:

```powershell
python -B -m unittest discover -s tests
# Expect OK. Make a fresh destination for this run.
$lab = Join-Path ([IO.Path]::GetTempPath()) ('seap-' + [guid]::NewGuid())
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
7. Preview and apply both uninstallers with the original source, options and destinations. Verify customized and pre-existing files survive. Retain the old installation and switch back to its home and matching project revision for rollback.

**Separate decision:** the [blinded role pilot](pilot.md), UE builds and runtime tests, real board dispatch, deployments and publication are not part of this checklist. A passing offline run does not approve them.
