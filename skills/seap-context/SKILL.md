---
name: seap-context
description: "Start work: project owner, scope and skill routing"
---

# Select the procedure before touching implementation

For technical help, ask the specialist directly. If the owner is unclear, ask the orchestrator when available. Omit `resolver` only if the orchestrator is enrolled and is not the sender. Follow the board lifecycle. When `seap_flow` offers a team request, release resources and send it once. Confirm `scheduled` and exit without waiting for acknowledgement.

If the tool is absent, prepare a checkpoint as shown in `docs/workflow.md` and run `python -B -m pipeline.next_step current.json --hermes worker` from the current routing checkout, never an older verification copy. Use the absolute checkpoint path. On retries append `--history` with all earlier paths, oldest first. If delivery fails, record the blocker and owner. Do not use `kanban_block` or `needs_input` for this wait.

Identify the actual project and latest operator limits. Read applicable instructions once. On a board, resolve the trusted project skill first (board slug plus `-development`, remove trailing “ Game”, split camel case and collapse separators). Do not trust or install an unknown skill by name. If absent, use the project's instructions and read the project-owned procedure there when directed. Do not assume that a local file is a registered skill. For board work load the installed board procedure before any transition. Never inspect another profile or change platform settings as part of ordinary project work.

At the start of a board task read `references/routes.md` once for the selected team, procedures and language. Use project instructions when the index is unavailable. Write card text in the configured task language stated there; keep identifiers, commands and machine verdicts unchanged.

Combine matching Task Compass rows, follow Required and inspect the owning implementation. Use the documentation index only for unresolved questions. Reading one shared document is not a write conflict. Stop before expanding an assigned scope.

Use the installed specialty for the immediate task. If selection is ambiguous, open `references/routes.md` via `skill_view` on this skill; the installer lists only this profile's selection. Load the matching skill body, not the entire pack. Add another when crossing a real boundary, such as prediction plus authority. If missing, report the gap and use primary project or versioned engine sources. Never infer tool permissions from a procedure. On handoff include the relevant route, actual evidence and any missing check.

Reuse current instructions in the same chat. Refresh only changed versions or lost context. In `references/routes.md`, a `topic -> references/...` hint names a file in the skill on that same row. Load the owning skill and open that exact file with `skill_view(name="<installed skill>", file_path="references/<topic>.md")`. If no hint appears, use the selected skill's own index or the project sources; do not assume omitted packs or `--only` exclusions are installed.

For Unreal projects, treat UE 5.8 and 5.9 as targets, not tested builds; confirm project plugins, engine revision and local declarations before using an optional system.

## Scope and handoff

Project work stays in the assigned repository. Scratch is for disposable probes. Preserve unrelated edits and report the actual checkout. Read the project's policy before dispatch. Operator holds and host permissions override procedures: a role does not grant access, integration or publication rights. On a board, inspect the live budget, named resources and capacity before adding work. If the procedure or authority is absent, use a manual handoff without dispatch.
