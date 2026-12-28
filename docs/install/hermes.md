# Install into Hermes

From a trusted SEAP checkout, point the same installer at the existing Hermes **data root**, not the program folder or an individual profile. Stop affected sessions and writers first. Review the plan, then answer `y` to apply. `--preview` never writes; `--apply` skips the question.

```powershell
python install.py "D:\AgentData\Hermes"
```

The installer recognizes an existing home by its profile layout or receipt. Use `--hermes` for an existing empty directory or when the Hermes layout is not detected. For a subset add `--roles coder reviewer` on first install. Subsequent runs inherit the receipt's selection; explicit `--roles` and `--packs` must match. Role names are used verbatim, including `reviewer` and `qa_engineer`. Skill names stay as declared in the [catalog](../../integrations/hermes/catalog.toml). The installer does not change permissions or dispatcher settings.

## Existing profiles

On first install, missing selected skills are copied. Conflicting prompts and procedures are offered as `.ToMerge` files. Existing comparison files are never overwritten and may contain older suggestions. Compare them before using the profile. Existing profile configurations are not merged or replaced; `config.yaml.ToMerge` shows suggested settings. Preserve existing auto-load entries and credentials. Installation alone does not activate those suggestions. New profiles get starter settings and opt out of bundled skill seeding. Existing profiles retain their seeding policy.

```powershell
python install.py "D:\AgentData\Hermes" --roles coder reviewer --force --preview
```

For initial comparison/replacement, `--force` replaces entire conflicting SOUL and selected skill files, **not** directories, host settings or user state. Review the replacement list and remove `--preview` to confirm. Before writing, the installer backs up overwritten content under `.seap-backups/` in the home. Keep that private directory and `.seap-install.json` together. Back up the home independently before a live migration. `--force` is not an update fallback; it cannot be used with `--diff`, `--continue` or `--abort`.

The [catalog](../../integrations/hermes/catalog.toml) maps [role templates](../../integrations/hermes/profiles) to procedures. To use the target project's languages, pass `--config-dir D:\Projects\Example\.seap` to either installer for a Hermes home. Without it, the installers use toolkit defaults. Only the dedicated `installers/install_hermes.py` command accepts `--only`; shared copy updates inherit the receipt's selection. Changing the project later does not rewrite installed profiles.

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

Use `python install.py HOME --diff`, then `python install.py HOME` for an eligible native copy receipt, following the [shared update and recovery procedure](../install.md#updates). Keep affected Hermes sessions and other writers stopped through resolution and inspection; start new sessions only after review. Updates cover selected delivered Markdown (SOUL, skill procedures, references and the generated route index) with a proven base. They do not inspect or update YAML, seeding markers, `.ToMerge` files, or unrelated home state.

Copy updates inherit the recorded roles, packs and `--only` selection. Changing the selection or delivered path set is not supported in place; plan a separate migration. Linked homes are rejected by the shared installer; use the matching dedicated installer for those. Legacy prefixed receipts are not migrated; inspect them with the original installer. For initial advanced delivery use `python installers/install_hermes.py --home HOME` (preview by default); `--force` still needs `--apply` there. That command is not the update path for a transactional copy.

If the home was installed with custom SEAP settings, pass the original `--config-dir` to `install.py HOME` for preview, apply and `--continue`, and to the dedicated installer for `doctor` and `uninstall`. For example, use `python install.py HOME --config-dir SETTINGS --diff`. An update cannot change the recorded route languages or proceed when it cannot verify them. Restore the original settings or use the matching checkout to investigate; a local edit to a route index does not establish its original language.

For legacy native copy receipts, SEAP also ships one exact historical base for `profiles/<role>/skills/seap-workspace/SKILL.md`. It uses those bytes only for a selected, installer-owned copy whose recorded source and ownership digests both match, and only when the receipt or incoming text has not already provided a base. When the incoming workspace source changes, inspection and apply stop without writing if the managed workspace has no proven base, even if the local copy is untouched. This also applies to transactional copies with no usable workspace base; the historical fallback is not used for those. Use the matching checkout and backups to investigate; do not edit the receipt. With a proven base, use the normal update and conflict-resolution commands above.

```powershell
python installers/install_hermes.py doctor --home "D:\AgentData\Hermes"
python installers/install_hermes.py uninstall --home "D:\AgentData\Hermes"
```

Use the checkout and settings matching the current receipt. Resolve pending updates before running either command. Check the removal plan before adding `--apply`. Removal deletes unchanged installer-owned deliveries or restores the first backed-up original where the file is still removable. For transactional copies, `preserved_text` lists paths kept outside removal ownership, including accepted local text and accepted absence. Uninstall leaves that text or absence in place and does not restore any original listed under `retained_backups`. If the text changes or disappears, or an accepted missing file reappears, `doctor` and `uninstall` reject the drift as `Missing or modified`. Existing settings, comparisons and private backups are not replaced by uninstall. Do not remove profiles used by other sessions.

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
