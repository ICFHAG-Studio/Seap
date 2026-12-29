# Develop SEAP with SEAP

Coordinate in direct chats. Record scope, readiness, evidence and the next owner in the existing [handoff](handoff.md). Do not create a separate Kanban board or use another project's board. The project override sets `task_management = "seap"`; task management remains manual. Native Hermes delegation requires explicit `--harness hermes` on a supporting toolkit and authority to dispatch. It does not change task management. The bootstrap controller at `b09c8de` does not read `providers.toml` or support that option.

## Coordinate from a separate controller

Use a separate, read-only checkout pinned to an approved previous SEAP revision. Run coordination and gate commands there with `--project` pointing to the assigned Git root. The candidate must not control its own gate. Follow the [group preflight](workflow.md#before-starting-a-group), then use the [task compass](task-compass.md) to select the domain, exact paths and required reading.

Use [`claim`, `audit` and `release`](workflow.md#one-map-two-tasks) from the controller. Keep the owner, original root, base and run ID in the handoff. Audit before editing, before committing and after hooks; stop on unexpected paths or changes you cannot account for. At a group handoff, stop writing and leave release to the designated owner after the final audit. Release is not approval.

For a compatible group, the coordinator feeds `batch` actual readiness events and elapsed time since the first ready event. Do not invent readiness to get `FREEZE`. Follow the [group workflow](workflow.md#review-and-verification) and carry one frozen commit/tree pair through review and required QA. For a small standalone task, use a scoped handoff and focused checks, not an artificial group. Documentation-only work normally requires link and example checks and independent documentation review, not a build artifact. Use the highest applicable gate when documentation is part of a higher-risk group.

## Review and test the exact candidate

1. Once writers stop, record the clean candidate's full commit and tree and the agreed base. An independent reviewer checks the complete diff from that base, each task and their interactions. Pin the approved plan from the controller and record the `pin` result outside the report writer's control. Follow the [evidence workflow](workflow.md#check-the-evidence). Authors do not approve their own work; a replacement pair needs fresh review and evidence.
2. For the Python gate, package an archive of the approved Git blobs rather than copying the working directory. Record the target, Python version, archive SHA-256 and a manifest of paths, modes and Git blob IDs tied to the approved tree. Tracked project settings belong to that tree; local overrides, claim receipts and caches do not.
3. QA obtains the approved pair and build digest independently of the author, regenerates the manifest from the approved tree and checks the archive against both. Check entry paths and types before extraction, then compare the extracted bytes to the approved blobs. Stop on missing, extra or changed entries. Run the planned tests from the extracted root in a fresh directory with no checkout on the Python import path. Record the observed runtime and archive digest, per-task and interaction results, and failures or omissions. A listing, digest match or checkout test is not archive QA.
4. Run a separate `verify` from the controller against the original frozen checkout, with the independently recorded pin and the report from review, packaging and QA. In the report, `build.binary` and `qa.binary` identify the archive by its observed SHA-256. Verification checks evidence consistency, not who performed the checks. Hand off the verified pair and report to the one authorized Landing owner.

### Python archive example

From the candidate Git root in a POSIX shell, set `COMMIT` to the approved full commit and `SCRATCH` to an absolute, empty disposable directory outside all checkouts. This example requires Git, `sha256sum`, `tar` and Python 3.11+. Check the printed tree against the approved pair before packaging.

```sh
git rev-parse "$COMMIT^{tree}"
```

```sh
git -c core.autocrlf=false -c core.eol=lf archive --format=tar --output="$SCRATCH/seap.tar" "$COMMIT" &&
  git ls-tree -r --full-tree "$COMMIT" > "$SCRATCH/seap.manifest" &&
  sha256sum "$SCRATCH/seap.tar"
```

Expect a tar archive, Git tree manifest and SHA-256 digest. After QA checks the digest, manifest and entry paths and types, extract into a fresh directory:

```sh
mkdir "$SCRATCH/extracted" && tar -xf - -C "$SCRATCH/extracted" < "$SCRATCH/seap.tar"
```

Stop on an extraction error or a mismatch between the extracted bytes and the approved blobs. After checking the bytes, run the smoke tests from the extracted root. Keep Git on `PATH` for the temporary test fixtures.

```sh
(
  set -e
  cd "$SCRATCH/extracted"
  unset PYTHONPATH
  python -B -m unittest discover -s tests -p test_self_hosting.py
)
```

Expect the self-hosting smoke tests to pass. Run any additional checks required by the approved plan there as well. Report a mismatch, failure or missing check instead of substituting results from a live checkout.

## Landing

Follow the [Landing workflow](workflow.md#landing): one authorized owner previews and applies the same independently approved `land` request from a separate read-only controller. The bootstrap controller at `b09c8de` does not have `land`. Arrange approval, `pin` and `verify` on an approved controller revision that supports the command; do not switch to the candidate or reuse a pin from a different distribution. If no approved controller is available, stop and leave the target and source intact.

The owner keeps the exclusive reservation through the final readback and records one outcome in the existing handoff. `LANDED` includes the verified fast-forward, target checks, evidence preservation and source worktree retirement, with the source branch retained. For `BLOCKED`, record the observed progress and retain evidence for recovery; do not complete retirement separately. Put disposable probes in approved scratch and retained records in approved private evidence locations, never in loose siblings beside the worktrees.

## Preserve what generalizes

Keep this repository's settings in `.seap/`, not in consumer defaults under `pipeline/defaults`. Preserve verified, anonymized lessons in tests, docs or handoffs using the [reusable lesson procedure](workflow.md#preserve-a-reusable-lesson). Keep receipts, raw logs and project data local; get separate approval before sharing.
