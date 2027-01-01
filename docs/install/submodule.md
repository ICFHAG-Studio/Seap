# Migrate from SEAP submodule delivery

SEAP no longer provides submodule delivery or the SHA-256-to-SHA-1 snapshot exporter. Use a [verified external checkout](../install.md#use-a-verified-external-checkout) for local work and a [pinned copy](../install.md#pin-the-distribution) for CI and QA.

Pause writers and audit and release active claims with the previous toolkit before switching. Retain the old checkout, settings and receipts for inspection, removal or rollback. Preview from the replacement checkout, record its distribution fingerprint and obtain a fresh workflow plan pin and evidence before reusing a gate.

The switch does not rewrite `.gitmodules` or change any existing gitlinks. Leave user-owned gitlinks alone; retiring a legacy SEAP gitlink, if needed, is a separate project-owner change.
