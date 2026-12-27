# Install SEAP into an Unreal project

For the [one-command installation](../install.md#initialize-the-project), run `python install.py "D:\Games\Example"` from the SEAP checkout. For separate preview, apply and removal steps, use the commands below. On first installation, differing project files receive adjacent `.ToMerge` templates. Uninstall removes only unchanged installer-owned copies and preserves existing or edited ones. Choose one existing Unreal project. This adapter writes project templates and settings only; it does not install agent profiles, engine binaries, an MCP server or plugins. Windows UE 5.8 and 5.9 are workflow targets, not certification.

```powershell
$game = 'D:\Games\Example'
python installers/install_unreal_project.py --project $game
python installers/install_unreal_project.py --project $game --apply
python installers/install_unreal_project.py doctor --project $game
python -m pipeline --project $game actor Door --module Game
python installers/install_unreal_project.py uninstall --project $game
```

Select a directory with exactly one `.uproject`. The installer creates missing `.seap/features.toml`, `.seap/seap.toml`, `.seap/.gitignore`, `.seap/templates/Actor.h.in` and `docs/task-compass.md`. Adapt the sample map before use. Existing files are not adopted. Keep `.seap/unreal-install.json` with the project for ownership checks. Doctor reports drift. Append `--apply` to the last command to remove unchanged managed files and the receipt; modified files become project-owned. The CLI still runs from the toolkit checkout. No engine, game code, descriptor or Hermes settings are modified.

For a pinned install, follow the [reviewed fingerprint procedure](../install.md#pin-the-distribution). Keep the original checkout for inspection and removal. Customize the project’s routes and limits before issuing claims. If the project is nested in Git, coordinate writes at the worktree root, not in the game subdirectory. See the [project workflow](../workflow.md).

## Removal and recovery

See [updates and local exclusions](../install.md#updates). The project installer does not remove local Git rules. Keep the previous receipt and matching toolkit together for rollback.

Stop workers and release all claims first. Preview uninstall with the same project path; add `--apply` only after inspecting the list of managed and preserved files. Local state and its ignore rule are retained when state exists. A valid edited settings or compass file is a project customization, not permission to overwrite it. Review project-owned ignore rules independently. Restore the previous pinned checkout and retained settings to roll back; do not erase the project or its `.seap` directory to force a reinstall.

## Verification

Follow the [shared workflow](../workflow.md) with the [UE plan](../examples/ue-plan.json) and [UE report](../examples/ue-report.json). A tracked `.uproject` anywhere in the candidate tree requires this format. Use the Git root for `pin` and `verify`, even for a nested project.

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
