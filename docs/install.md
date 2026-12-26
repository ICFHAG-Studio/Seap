# Connect SEAP to a project

For a single task, copy the [handoff template](handoff.md). No installation is required. For the CLI, use Python 3.11+ with the standard library.

## Choose one connection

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

## Initialize the project

Before continuing, choose [the project adapter](#optional-integrations) instead if it should own the generated files. Otherwise run these commands from the SEAP checkout. Replace `PROJECT_ROOT` with the absolute path of the target project, not `..`: a symlink can resolve to a different parent.

```sh
python -m pipeline --project PROJECT_ROOT init
python -m pipeline --project PROJECT_ROOT init --apply
```

The first command previews changes. The second creates missing files only. Keep your own `AGENTS.md` and edit `.seap/seap.toml`, `.seap/features.toml` and `docs/task-compass.md` **in the project**, not in the toolkit. See [project settings](workflow.md#project-settings).

## Optional integrations

- [Hermes profiles and skills](install/hermes.md) — install into a dedicated agent home.
- [Unreal project](install/unreal.md) — use this **instead of generic initialization** if you want the project adapter to manage the generated files.

## Pin the distribution

Preview the chosen installer without `--apply`. Check the destination and `distribution` fingerprint. Stop concurrent writers, repeat with `--expect-distribution FINGERPRINT --apply`, then run `doctor`. Keep the matching checkout, settings and receipt for removal. A fingerprint checks contents, not permissions.
