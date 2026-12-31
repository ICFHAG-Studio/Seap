# Install SEAP into an Unreal project

For first install and subsequent [updates](../install.md#updates), run `python install.py "D:\Games\Example"` from the SEAP checkout. On first install, differing project files can receive adjacent `.ToMerge` suggestions; updates do not refresh them. This adapter writes project templates and settings only; it does not install agent profiles, engine binaries, an MCP server or plugins. Windows UE 5.8 and 5.9 are workflow targets, not certification.

```powershell
$game = 'D:\Games\Example'
python install.py $game --diff
python install.py $game
python installers/install_unreal_project.py doctor --project $game
python -m pipeline --project $game actor Door --module Game
python installers/install_unreal_project.py uninstall --project $game
```

Select a directory with exactly one top-level `.uproject`. On first install, missing files include `.seap/features.toml`, `.seap/seap.toml`, `.seap/.gitignore`, `.seap/templates/Actor.h.in` and `docs/task-compass.md`. Adapt the sample map before use. Existing files are not adopted. Keep `.seap/unreal-install.json` with the local update state for ownership checks and recovery. Updates cover eligible text templates, including `Actor.h.in`, not the descriptor, game code, engine or Hermes home. The CLI still runs from the toolkit checkout.

For a pinned first install, the dedicated adapter supports the [reviewed fingerprint procedure](../install.md#pin-the-distribution). It is not the update command. Customize the project's routes and limits before issuing claims. If the project is nested in Git, coordinate writes at the worktree root, not in the game subdirectory. See the [project workflow](../workflow.md).

## Removal and recovery

Use `doctor` and `uninstall` from the checkout matching the current receipt; resolve pending or interrupted updates with `install.py` first. `doctor` inspects delivery and reports ownership drift; it is not an engine check. For transactional receipts, it validates the project settings and requires `docs/task-compass.md` to exist and parse, even if the compass is not installer-owned. Legacy receipts do not get this compass parse check. The project uninstaller does not remove local Git exclusions. For an earlier installation, keep the corresponding receipt, update state and toolkit with its backup.

For a valid transactional receipt with unfinished exclusions, `doctor` reports `status: PENDING_EXCLUSIONS` in JSON and points to `install.py PROJECT --preview` from the matching toolkit. This read-only diagnosis can exit successfully without checking Git; it does not complete the step.

Stop workers and release all claims first. Preview uninstall with the same project path; add `--apply` only after inspecting the list of managed and preserved files. Removal deletes unchanged installer-owned files, the receipt and its base ledger. It preserves edits and pre-existing files; this can include suggestions, but unchanged installer-owned suggestions can be removed. Local workflow state and its ignore rule are retained when state exists. To roll back, restore the matching pre-update backup; do not erase `.seap` to force a reinstall.

## Verification

Start with the [Unreal verification handoff rule](../../integrations/unreal/templates/verification.md), delivered by default as `docs/seap-unreal-verification.md` on first install and added on update if absent and not previously managed. An existing file at that path is preserved; compare it with the shipped rule and reconcile it explicitly. Other project documentation remains subject to the normal [update rules](../install.md#updates).

When a legacy receipt lists the rule but its old template bytes cannot be proved, migration records `unreal_verification_suppressed: true` in the format-2 UE receipt. Later updates and uninstall leave that path alone, even if a local copy reappears or matches the shipped template. The flag is neither file ownership nor an upstream base. Uninstall removes the receipt, so a subsequent first install follows the normal rules. Older installers that do not recognize this field refuse the receipt; use a matching toolkit and do not strip the field to attempt a downgrade.

Follow the [shared workflow](../workflow.md) with the [UE plan](../examples/ue-plan.json) and [UE report](../examples/ue-report.json). A tracked `.uproject` anywhere in the candidate tree requires this format. Use the Git root for `pin` and `verify`, even for a nested project.

Use the [acceptance preflight planner](../handoff.md#plan-verification-and-preflight-acceptance-checks) to check declared prerequisites before running acceptance checks. The separate [opt-in native modal QA runner](../../integrations/unreal/interactive/README.md) documents its isolated Windows desktop prerequisites and proof. Its preview or simulated fixture is not native QA evidence, and a native proof is only an attachment to the full report. Neither the project installer nor the planner provisions or runs it.

- In `ue`, select the exact tracked `descriptor` path relative to the root (case-sensitive, `/` separators), `descriptor_sha256` of its bytes including BOM and line endings, and `engine_association` from `EngineAssociation` (retain an empty string; use `null` if absent). Select explicitly even for a single descriptor. The plan's `engine` is the intended engine build, not its association label.
- Both `build` and `qa` must report their independently observed `ue`, `engine` and `target`. Record logs, loaded artifact and editor instance in the handoff. Include crashes and blocking ensures in `incidents`. Preview output is not execution evidence.

`python -m pipeline --project PATH actor Door --module Game` renders a header to stdout, never overwriting source. Use `--copyright` for the project comment.

`python -m pipeline --project PATH ue-build --target ExampleEditor` previews the Windows build argument vector and UE identity for a single descriptor at `PATH`. Use `--descriptor Games/Example.uproject` for a nested descriptor or to choose among multiple descriptors. Preview does not resolve or launch the engine; its top-level `engine` still shows the descriptor's association, not the observed runtime version. Review toolchain, version and target. For new actors prefer a project-owned `.seap/templates/Actor.h.in` over the [fallback](../../integrations/unreal/templates/Actor.h.in). Replace placeholders with the copyright comment, unprefixed name and uppercase module. Check reflection with a real build.

`timeout_seconds` is the runner deadline, not a build argument. The runner must enforce it.

### Example: a player joins a running match

This Unreal Engine example separates compilation from the behavior a player can observe. Adapt the setup to your game's rules.

```text
Outcome: A player joining a running match receives control of one pawn.
Scope:   Inspect the join and possession path. Do not change input mappings.
Check:   Start a server with one player. Join with a second client.
         Move the second player's pawn from that client.
Expect:  The server and joining client agree on the controlled pawn.
         Only that pawn moves. The first player keeps control.
Report:  Revision, build, observations, evidence and remaining checks.
```

If the agent only compiled the project, an honest handoff might read:

```text
Build: PASS — the editor target compiled.
Multiplayer: NOT RUN — no server or second client was started.
Next: Run the join scenario on this build and compare pawn ownership.
```
