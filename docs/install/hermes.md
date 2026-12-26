# Install the Hermes team

This adapter creates a dedicated team of named profiles. It does not install Hermes or write to your project. Start from the [installation guide](../install.md) and a reviewed toolkit checkout.

Use a trusted checkout and Python 3.11 or newer. From the repository root in PowerShell:

```powershell
python installers/install_hermes.py
python installers/install_hermes.py --apply
python installers/install_hermes.py doctor
```

By default the installer creates new `seap-` profiles under `$HOME\.seap-hermes\profiles`. It does not modify your shell, contact a service, start an agent, patch Hermes or copy credentials. Use `--home D:\AgentData\Team` consistently to select another dedicated data root. Keep this outside the project. Never point it at a profile directory. Review the preview first. Existing profile names, altered managed files and mismatched receipts stop installation. Run with no concurrent writers.

To try the profiles, open a **new** PowerShell window without an active profile override, then run:

```powershell
$env:HERMES_HOME = Join-Path $HOME '.seap-hermes'
hermes -p seap-coder skills list --enabled-only
hermes -p seap-orchestrator skills list --enabled-only
```

Hermes itself may download dependencies and prepare a separate runtime on first use of a new data root. Check space and network policy first. Close the shell to leave the temporary selection. Configure model access separately using Hermes before chatting. No tool privileges are granted by a role. Inspect the actual profile and project trust settings, including plugins and extra skills. A fresh profile is not a security sandbox.

The [catalog](../../integrations/hermes/catalog.toml) maps [role templates](../../integrations/hermes/profiles) to procedures. To use the target project's languages, pass `--config-dir D:\Projects\Example\.seap` to the installer. Without it, the installer uses toolkit defaults, not the current project's settings. Changing the project later does not rewrite installed profiles.

The Hermes adapter provides profiles and procedures, not a replacement dispatcher. The coordinator invokes the helpers explicitly. Existing board workspace defaults and mandatory isolation take precedence. No automatic Kanban changes, background analysis, external notifications or runtime tests are performed.

## Selection

- Default: all eleven roles, packs `core kanban game unreal`. Only `seap-context` is pinned. The catalog restricts available procedures per role. The bundled skill opt-out marker applies to these profiles only.
- Minimal alternative in a fresh destination: `python installers/install_hermes.py --home D:\AgentData\Small --roles coder reviewer --packs core kanban --apply`. Core is required. Select all dependencies yourself. Missing roles require a human handoff.
- `editor` also needs `unreal` and `editor_integration = true`. This installs a procedure, not an MCP server. It does not grant editor access.
- Copy mode includes each selected procedure's `references/*.md`. The generated `seap-context/references/routes.md` lists only procedures selected for that role and pack combination. Load it on demand; a route is not evidence the skill ran.
- Pin the repository or a Git submodule at a reviewed revision. For development `--linked` keeps the context router and index local and points other skills at external directories. Changes there affect all consumers; keep the checkout available. Roles are still snapshots.
- Use `--config-dir PATH` with a reviewed pair of TOML files for language and feature settings. Keep the same files for inspection and removal. Never install from a project you do not trust.

For a build-only specialist use `python installers/install_hermes.py --home D:\AgentData\Build --roles coder --packs core unreal --only seap-ue-build`. Core remains available. Check route and pack dependencies before selecting a subset. Installation receipts include a normalized source fingerprint. Compare both installer outputs and retain the exact checkout (for a submodule, initialize the recorded gitlink in each checkout; never update to the branch tip mid-task). Linked skills are mutable; use copy mode for acceptance. Start a new home for a new distribution. No in-place migration of pre-release settings: compare the TOML defaults, explicitly port local routes and limits and re-run doctor.

After removal Hermes may leave runtime files. Prefer a fresh destination. For an inspected, stopped team only, preview the original install command with `--reconnect`; this allows existing directories, never a collision at a managed file. Keep the same arguments for apply. Back up first.

## Removal and updates

Stop the team, preserve local settings and back up the dedicated home. Run `python installers/install_hermes.py uninstall` for a preview, then `python installers/install_hermes.py uninstall --apply` with the same home and configuration. The installer checks its receipt against the original sources before removal and preserves unrelated files. Resolve drift manually; do not erase the home or force replacement. Hermes may retain state and directories, including its own installation. Use a fresh home per version and switch back to the previous one for rollback. No automatic updates or telemetry.

## Procedure selection

Board extensions require the base procedure. For example, use `--packs core kanban --only seap-kanban seap-kanban-rework` for the orchestrator. Selecting the extension alone stops before writing.

A role template names mandatory procedures; rendering rejects a missing one before writing. Core-only orchestration uses a manual ledger. Board instructions are generated only for selected board skills; without the board route do not dispatch. `--only` retains the role's core subset, not every skill in core. The installer appends version, chat and card languages, selected roster, context startup, available board hints and authority limits to the template. Read the generated context route index, then the chosen skill and one named reference. For example, open `seap-ue-content` then `references/pcg.md`. No external skill collection required.

## Hermes profile settings and ownership

New SEAP profiles set `auxiliary.background_review.enabled: false` in each profile's `config.yaml`. This opts out of Hermes's automatic background review, not the SEAP reviewer role or manual reviews. To opt back in, use `hermes -p seap-coder config set auxiliary.background_review.enabled true` with the intended SEAP root selected; repeat for other profiles as needed.

In the checked local Hermes source (`750c82d8c6ea`), `-p` selects the profile's `HERMES_HOME` before config loading. The file backend merges defaults with that home's `config.yaml`; it does not layer the default profile's YAML or a per-profile `config.d` on top. A separate administrator-managed overlay can override user settings. SEAP writes only the profile's initial file, not the root config or managed policy. The generated opt-out is not a runtime guarantee if Hermes ignores or overrides the user config.

For installations made with this distribution, the receipt and original sources identify the exact bytes SEAP installed. Doctor checks immutable files strictly. It lists byte-different profile configs in `unverified_configs` without parsing them or verifying that the skill routing and review opt-out still work. Even a formatting-only change counts; invalid YAML is also preserved, not accepted as valid. Check these settings with Hermes before running the team. Neither doctor nor preview writes anything. Exit 0 is a file check, not permission to start the team. In a separate shell pointing at the disposable home, check each affected profile, for example:

```powershell
hermes -p seap-coder config get skills.auto_load --json
hermes -p seap-coder config get auxiliary.background_review.enabled --json
hermes -p seap-coder skills list --enabled-only
```

Expect `seap-context` in auto-load, the intended skill list, and background review off unless the operator explicitly opted in. Hold the pilot on an unexpected result, invalid configuration or unresolved `unverified_configs`. Keep the previous home intact. For boards that require literal assignee names, `seap-reviewer` is not `reviewer`; use a manual handoff rather than dispatching incompatible cards. See the [exact-pair contract](../../skills/seap-kanban/references/exact-pair.md).

Uninstall preview and apply list the same exceptions. Apply removes byte-identical managed files (including unchanged profile configs) and the receipt; it leaves edited configs byte-for-byte along with unrelated runtime files. A retained config may still reference removed skills or linked paths. Missing configs, non-file or redirected managed paths, immutable-file drift, and mismatched receipts still block removal before any deletion. Install never overwrites edited configs; even `--reconnect` refuses a retained config that collides with a file it would create. Back it up and move it aside or use a fresh root. This is not an in-place migration: receipts from earlier distributions still require their original checkout and options.

Preview rejects an existing non-directory in the destination's directory chain. It does not test write permissions or lock the tree; stop Hermes and other writers before applying an install or uninstall.
