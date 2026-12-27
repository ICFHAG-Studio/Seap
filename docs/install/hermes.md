# Install into Hermes

From a trusted SEAP checkout, point the same installer at the existing Hermes **data root**, not the program folder or an individual profile. Stop affected sessions and writers first. Review the plan, then answer `y` to apply. `--preview` never writes; `--apply` skips the question.

```powershell
python install.py "D:\AgentData\Hermes"
```

The installer recognizes an existing home by its profile layout or receipt. Use `--hermes` for an empty directory or ambiguous host layout. For a subset add `--roles coder reviewer` and repeat that selection on subsequent installs. It uses repository role names verbatim, including `reviewer` and `qa_engineer`. Skill names stay as declared in the [catalog](../../integrations/hermes/catalog.toml). No second Hermes installation, credentials, permissions or dispatcher changes are required.

## Existing profiles

Missing skills are copied. Conflicting prompts and procedures are offered as `.ToMerge` files. Existing comparison files are never overwritten and may contain older suggestions. Compare them before using the profile. Existing profile configurations are not merged or replaced; `config.yaml.ToMerge` shows suggested settings. Preserve existing auto-load entries and credentials. Installation alone does not activate those suggestions. New profiles get starter settings and opt out of bundled skill seeding. Existing profiles retain their seeding policy.

```powershell
python install.py "D:\AgentData\Hermes" --roles coder reviewer --force --preview
```

`--force` replaces entire conflicting SOUL and selected skill files, **not** directories, host settings or user state. Review the replacement list and remove `--preview` to confirm. Before writing, the installer backs up overwritten content under `.seap-backups/` in the home. Keep that private directory and `.seap-install.json` together. Back up the whole home independently before a live migration. The original home remains selected; start new sessions after review.

The [catalog](../../integrations/hermes/catalog.toml) maps [role templates](../../integrations/hermes/profiles) to procedures. To use the target project's languages, pass `--config-dir D:\Projects\Example\.seap` to the installer. Without it, the installer uses toolkit defaults, not the current project's settings. Changing the project later does not rewrite installed profiles.

The Hermes adapter provides profiles and procedures, not a replacement dispatcher. The coordinator invokes the helpers explicitly. Existing board workspace defaults and mandatory isolation take precedence. No automatic Kanban changes, background analysis, external notifications or runtime tests are performed.

## Selection

- Default: all eleven roles, packs `core kanban game unreal`. Only `seap-context` is pinned. The catalog restricts available procedures per role. The bundled skill opt-out marker applies to these profiles only.
- Minimal alternative in a fresh destination: `python installers/install_hermes.py --home D:\AgentData\Small --roles coder reviewer --packs core kanban --apply`. Core is required. Select all dependencies yourself. Missing roles require a human handoff.
- `editor` also needs `unreal` and `editor_integration = true`. This installs a procedure, not an MCP server. It does not grant editor access.
- Copy mode includes each selected procedure's `references/*.md`. The generated `seap-context/references/routes.md` lists only procedures selected for that role and pack combination. Load it on demand; a route is not evidence the skill ran.
- Use the [verified external checkout](../install.md#use-a-verified-external-checkout). For development, the dedicated installer's `--linked` keeps the context router and index local and points other skills at external directories. Changes there affect all consumers; keep the checkout available. Roles are still snapshots. This is independent of the optional project-root `Seap` symlink: neither requires the other.
- Use `--config-dir PATH` with a reviewed pair of TOML files for language and feature settings. Keep the same files for inspection and removal. Never install from a project you do not trust.

For a build-only specialist use `python installers/install_hermes.py --home D:\AgentData\Build --roles coder --packs core unreal --only seap-ue-build`. Core remains available. Check route and pack dependencies before selecting a subset. Installation receipts include a normalized source fingerprint. For CI, QA and acceptance, omit `--linked` and [pin the distribution](../install.md#pin-the-distribution) from the reviewed checkout. Keep the old checkout and settings for earlier receipts; do not move to a branch tip mid-task.

## Removal and updates

Repeat the command with the same selection to propose changes from a new checkout. A receipt for a legacy prefixed layout is not migrated; inspect it with the original installer. Different selections require removal first. For advanced options use `python installers/install_hermes.py --home HOME` (preview by default); `--force` still needs `--apply` there. The dedicated command defaults to a disposable home if `--home` is omitted.

```powershell
python installers/install_hermes.py doctor --home "D:\AgentData\Hermes"
python installers/install_hermes.py uninstall --home "D:\AgentData\Hermes"
```

Use the matching checkout and settings. Check the removal plan before adding `--apply`. Removal restores the first backed-up originals, removes unchanged installer-owned files and leaves user settings, comparisons and private backups in place. Modified managed prompts or skills stop removal; review those changes first. Do not remove profiles used by other sessions.

## Procedure selection

Board extensions require the base procedure. For example, use `--packs core kanban --only seap-kanban seap-kanban-rework` for the orchestrator. Selecting the extension alone stops before writing.

A role template names mandatory procedures; rendering rejects a missing one before writing. Core-only orchestration uses a manual ledger. Board procedures are listed in the generated context route index only when selected; without the board route do not dispatch. `--only` retains the role's core subset, not every skill in core. The route index also records the SEAP version, installed roster and this team's card language; the templates themselves stay unchanged. Read the generated context route index, then the chosen skill and one named reference. For example, open `seap-ue-content` then `references/pcg.md`. No external skill collection required.

## Hermes profile settings and ownership

`doctor` checks delivery, not runtime behavior. Review `unverified_configs` and `to_merge` before deployment. Check discovery, auto-load, background review and permissions in the intended home. Generated profiles default to background review disabled.

```powershell
hermes -p reviewer config get skills.auto_load --json
hermes -p reviewer config get auxiliary.background_review.enabled --json
hermes -p reviewer skills list --enabled-only
```

Check the [board contract](../../skills/seap-kanban/references/exact-pair.md) before dispatch. Matching names alone do not authorize a transition.
