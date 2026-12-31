---
name: seap-workspace
description: "Choose a workspace and reserve change surfaces; Worktree preservation -> `references/preservation.md`"
---

# Choose a workspace and reserve change surfaces

Inspect registered worktrees, actual root, branch, live owners and the latest candidate first. Give each independent board writer its own worktree; read-only work needs no new tree. Reuse the same chain's assigned tree on correction only when the writer is inactive and the revision matches. Scratch is for probes, never durable edits. Do not touch unrelated changes in the primary checkout. It is not a writing workspace.

Keep one owner for `land`, from preview through confirmation of the result. Do not ask for approval again if the authorized request is unchanged. Add a check only if the contract requires it or a newly observed risk could change the decision. Stop if approval is refused or the request changes.

Before claims or group formation, check `.seap/seap.toml` and `.seap/features.toml` against project-approved settings in every participating Git root, including the candidate root. Git does not carry ignored, untracked files into linked worktrees; `init` defaults are not policy. With approval and writers paused, create only missing TOML files without overwriting anything. Never copy receipts or state. Stop on drift and use the preflight in `docs/workflow.md` in the trusted SEAP checkout.

Check destination space including LFS, intermediates, binaries, concurrent reservations and the free-space floor. Unknown cost means wait before allocation. In LFS projects provision the assigned tree and verify real asset bytes before testing. Name one authorized Landing owner. Separate actual prerequisites from write overlap: on isolated branches, resolve file conflicts before approving Landing, not with writer-confirmation cards. Keep scope explicit; never share a writable checkout. Honor mandatory reservations and serialize shared build, editor and runtime use across trees.

Before handing off, compare the intended paths with the commit and tree after hooks. Follow `docs/workflow.md#fast-forward-a-verified-change-and-remove-its-worktree` in the trusted SEAP checkout and [worktree preservation](references/preservation.md). From a separate approved controller, the owner holds the reservation, previews the independently approved request, then applies that same request if still authorized. Confirm and record one `land` result for the fast-forward and worktree removal together. If the command refuses or the result is uncertain, preserve the source and evidence where possible and ask the owner to handle recovery. Never force removal, delete the source branch, reset, switch branches, auto-stash or push.

Claims are cooperative. Standard claims check cross-tree path and tag overlap; `claim --isolated` can allow overlap only between isolated writers on distinct named linked trees and still reserves shared slots. Require independent verification of the chain, branch, candidate and live ownership; a disk estimate cannot authorize reuse. Reserve shared resources by their canonical project names across branches.

Track each build, editor, runtime or desktop-input slot by canonical resource, live owner/run and bound checkout or instance. Reserve before starting, and keep unrelated instances and non-agent users in the contention check. An idle process list, finished card, scheduled wait or expired timer is not a release. Handoff requires explicit release or an authorized transfer, confirmation of no conflicting processes, and readback of the receiving owner before use. Never kill processes, reclaim or release another owner's slot on inference. Record who stops owned processes, preserves outputs and releases each reservation. If ownership or authority is missing, hold and route to the designated owner; use `docs/workflow.md` for supported operations.

Use approved disposable scratch for probes and approved private evidence locations for retained outputs. Do not leave loose siblings beside worktrees or treat unrecognized paths as disposable.

Before authorized cleanup, follow [worktree preservation](references/preservation.md). If the procedure is unavailable, leave uncertain worktrees and evidence intact and refer cleanup to the owner.
