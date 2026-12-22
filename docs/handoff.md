# A handoff a reviewer can repeat

Use this when someone else needs to verify a change. A short comment in the existing issue or pull request is enough. For a documentation edit, a rendered preview and a link check may be all you need.

## Before implementation

```text
Outcome: What can the user do after this change?
Boundary: What must stay unchanged?
Check: What setup and action would demonstrate the outcome?
Expected: What should an observer see, including a failure case?
```

## After implementation

```text
Revision: Commit or an explicit description of the uncommitted snapshot.
Environment: Relevant tool, engine, target and build versions.
Checks: One result per claim, with the command or scenario and observation.
Evidence: A reproducible example or a sanitized report reference.
Remaining work: Missing evidence, risks, and who can resolve them.
```

Do not copy a result to a different build just because the branch name matches.

## Example: a player joins a running match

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

## Reading a test report

Suppose a change requires two tests, `Join` and `Reconnect`. These cases are illustrative, not results from an actual game. The verdict describes the required check, not the entire project.

- **PASS:** Both named tests ran on the intended build and passed.
- **FAIL:** `Join` ran and produced a second pawn instead of reusing the first. Record the observation even if other tests did not run.
- **BLOCKED:** The required server build was unavailable, or the run could not be tied to the requested revision. Name the missing prerequisite.
- **NOT RUN:** No test matched the filter, or a required case was skipped. An exit code of zero does not change this result.

If only `Join` passed, report `Join: PASS` and `Reconnect: NOT RUN`. Do not report a passing suite. A crash is a failure of the run, not evidence that a specific assertion failed.

[Back to SEAP](../README.md)
