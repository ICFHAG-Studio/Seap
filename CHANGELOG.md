# Changelog

## 0.1.0

Local preview. See [installation](docs/install.md) and the [manual test checklist](docs/manual-test.md).

### Added

- Project-owned settings, task routing and cooperative write reservations across linked checkouts.
- Independent review and verification of one candidate against a pinned plan, including interactions between tasks.
- Eleven [Hermes roles and their procedures](integrations/hermes/catalog.toml), with manual handoff when board permissions or procedures are unavailable.
- [Unreal project templates and verification](docs/install/unreal.md#verification) and [offline submodule delivery](docs/install/submodule.md).

### Changed

- New projects and profiles default to English for conversations and tasks. Existing settings are preserved.
- Verification requires an independent `--approved-pin`. A replacement report cannot redefine the agreed checks.
- Build deadlines and group formation limits are separate.

### Fixed

- Confirmed failures remain visible when other results are incomplete.
- Project initialization preserves existing files. Line ending changes alone no longer prevent removal of managed project files.

### Compatibility

Do not reuse unpublished draft receipts or approvals. Release active claims before switching versions. Retain the matching toolkit, settings and home for removal or rollback. Check [role behavior](docs/pilot.md) before switching teams. Installation does not change dispatcher permissions or certify runtime behavior.
